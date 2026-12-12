"""Local Zotero database access used when the Web API fails.

The desktop app keeps a synced ``zotero.sqlite`` (and ``storage/``) that is
often writable even when the API key is group-read-only. Read helpers and
attachment inserts here let ``zot.py`` fall back automatically after a Web
permission/network failure; the desktop client then syncs ``synced=0`` rows
upstream with its own credentials.
"""

from __future__ import annotations

import random
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .db import ZoteroDB, find_zotero_db

# Zotero linkMode constants (see chrome/content/zotero/xpcom/data/item.js).
LINK_MODE_IMPORTED_FILE = 0
LINK_MODE_LINKED_FILE = 2

# Zotero.Utilities.Internal.keyCharset. 0, 1, O, and I are excluded; a key
# outside this set raises "'…' is not a valid item key" in the desktop app.
_KEY_ALPHABET = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"


def is_web_access_failure(exc: BaseException) -> bool:
    """Return True when *exc* is a Web API auth/permission/connectivity miss."""
    if isinstance(exc, PermissionError):
        return True
    name = type(exc).__name__
    msg = str(exc).lower()
    if name == "HTTPError":
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        if status in {401, 403, 404}:
            return True
        if "403" in msg or "401" in msg or "write access denied" in msg:
            return True
    if isinstance(exc, RuntimeError) and any(
        token in msg
        for token in (
            "write access denied",
            "401",
            "403",
            "failed after",
            "connection",
            "timeout",
            "api key",
        )
    ):
        return True
    return False


def probe_local_access(
    db_path: Optional[Path] = None,
    *,
    group_id: Optional[int] = None,
) -> dict[str, Any]:
    """Probe whether the local ``zotero.sqlite`` is reachable and useful.

    Returns a JSON-serializable report used by ``doctor`` and fallback paths.
    """
    report: dict[str, Any] = {
        "ok": False,
        "readable": False,
        "writable": False,
        "db_path": None,
        "storage_dir": None,
        "error": None,
        "libraries": [],
        "group_library_id": None,
        "files_editable": None,
    }
    try:
        resolved = find_zotero_db(db_path)
    except (FileNotFoundError, RuntimeError) as exc:
        report["error"] = str(exc)
        return report

    report["db_path"] = str(resolved)
    report["storage_dir"] = str(resolved.parent / "storage")

    try:
        with ZoteroDB(resolved) as zdb:
            libs = zdb.list_libraries()
            report["libraries"] = libs
            report["readable"] = True
            if group_id is not None:
                local_lib = _local_library_id_for_group(zdb.conn, int(group_id))
                report["group_library_id"] = local_lib
                if local_lib is not None:
                    meta = zdb.get_library(local_lib)
                    report["files_editable"] = bool(meta.get("filesEditable", meta.get("files_editable")))
    except Exception as exc:  # noqa: BLE001
        report["error"] = f"readable probe failed: {exc}"
        return report

    # Separate short write probe (CREATE TEMP) so a lock only marks writable=False.
    try:
        con = sqlite3.connect(str(resolved), timeout=2.0)
        try:
            con.execute("CREATE TEMP TABLE moade_zot_write_probe (x INTEGER)")
            con.execute("DROP TABLE moade_zot_write_probe")
            con.commit()
            report["writable"] = True
        finally:
            con.close()
    except sqlite3.Error as exc:
        report["writable"] = False
        if report["error"]:
            report["error"] = f"{report['error']}; write probe: {exc}"
        else:
            report["error"] = f"write probe: {exc}"

    report["ok"] = bool(report["readable"])
    return report


def attach_file_local(
    *,
    parent_key: str,
    file_path: Path,
    title: Optional[str] = None,
    content_type: str = "application/pdf",
    library_type: str = "user",
    library_id: Optional[int] = None,
    db_path: Optional[Path] = None,
    link_mode: str = "imported_file",
) -> dict[str, Any]:
    """Attach *file_path* to *parent_key* via the local Zotero database.

    ``imported_file`` (default) copies into ``storage/<key>/`` so the desktop
    client can sync bytes to group storage. ``linked_file`` stores an absolute
    path only (machine-local; other group members will not get the file).

    Raises:
        FileNotFoundError: missing PDF / missing parent / missing DB.
        PermissionError: local library not files-editable or DB locked.
        RuntimeError: schema / insert failures.
    """
    path = file_path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    resolved_db = find_zotero_db(db_path)
    storage_root = resolved_db.parent / "storage"
    mode = (link_mode or "imported_file").strip().lower()
    if mode not in {"imported_file", "linked_file"}:
        raise ValueError("link_mode must be 'imported_file' or 'linked_file'")

    # Short busy wait: if Zotero Desktop holds the lock, fail fast with guidance.
    con = sqlite3.connect(str(resolved_db), timeout=3.0)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout = 3000")
        local_library_id = _resolve_local_library_id(
            con, library_type=library_type, library_id=library_id
        )
        lib_row = con.execute(
            "SELECT editable, filesEditable FROM libraries WHERE libraryID = ?",
            (local_library_id,),
        ).fetchone()
        if lib_row is None:
            raise FileNotFoundError(f"Local libraryID {local_library_id} not found")
        if not int(lib_row["filesEditable"] or 0):
            raise PermissionError(
                f"Local library {local_library_id} has filesEditable=0; "
                "cannot attach via the desktop database."
            )

        parent = con.execute(
            "SELECT itemID, key, libraryID FROM items WHERE key = ? AND libraryID = ?",
            (parent_key, local_library_id),
        ).fetchone()
        if parent is None:
            # Key collision across libraries is rare; try key-only then verify.
            parent = con.execute(
                "SELECT itemID, key, libraryID FROM items WHERE key = ?",
                (parent_key,),
            ).fetchone()
            if parent is None:
                raise FileNotFoundError(
                    f"Parent item {parent_key!r} not found in local Zotero DB"
                )
            if int(parent["libraryID"]) != local_library_id:
                raise FileNotFoundError(
                    f"Parent item {parent_key!r} is in local libraryID "
                    f"{parent['libraryID']}, expected {local_library_id}"
                )

        parent_item_id = int(parent["itemID"])
        abs_path = str(path)
        existing = con.execute(
            """
            SELECT i.key AS attachmentKey, ia.path, ia.linkMode
            FROM itemAttachments ia
            JOIN items i ON i.itemID = ia.itemID
            WHERE ia.parentItemID = ?
              AND (ia.path = ? OR ia.path = ?)
            """,
            (parent_item_id, abs_path, f"storage:{path.name}"),
        ).fetchone()
        if existing is not None:
            return {
                "key": existing["attachmentKey"],
                "status": "exists-local",
                "fallback": "local-db",
                "linkMode": int(existing["linkMode"]),
                "path": existing["path"],
                "parent": parent_key,
            }

        att_key = _new_item_key(con)
        now = _zotero_now()
        item_type_id = _attachment_item_type_id(con)
        title_value = title or path.name

        if mode == "imported_file":
            dest_dir = storage_root / att_key
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_file = dest_dir / path.name
            shutil.copy2(path, dest_file)
            stored_path = f"storage:{path.name}"
            link_mode_int = LINK_MODE_IMPORTED_FILE
            mtime_ms = int(dest_file.stat().st_mtime * 1000)
        else:
            stored_path = abs_path
            link_mode_int = LINK_MODE_LINKED_FILE
            mtime_ms = None

        cur = con.cursor()
        cur.execute(
            """
            INSERT INTO items (
                itemTypeID, dateAdded, dateModified, clientDateModified,
                libraryID, key, version, synced
            ) VALUES (?, ?, ?, ?, ?, ?, 0, 0)
            """,
            (item_type_id, now, now, now, local_library_id, att_key),
        )
        att_item_id = int(cur.lastrowid)
        cur.execute(
            """
            INSERT INTO itemAttachments (
                itemID, parentItemID, linkMode, contentType, charsetID, path,
                syncState, storageModTime, storageHash,
                lastProcessedModificationTime
            ) VALUES (?, ?, ?, ?, NULL, ?, 0, ?, NULL, NULL)
            """,
            (
                att_item_id,
                parent_item_id,
                link_mode_int,
                content_type,
                stored_path,
                mtime_ms,
            ),
        )
        _set_item_field(cur, att_item_id, "title", title_value)
        # Mark parent touched so the desktop UI refreshes children.
        cur.execute(
            "UPDATE items SET dateModified = ?, clientDateModified = ?, synced = 0 WHERE itemID = ?",
            (now, now, parent_item_id),
        )
        con.commit()
        return {
            "key": att_key,
            "status": "attached-local",
            "fallback": "local-db",
            "linkMode": link_mode_int,
            "path": stored_path,
            "parent": parent_key,
            "title": title_value,
            "localLibraryID": local_library_id,
            "note": (
                "Attachment written to the local Zotero database (synced=0). "
                "Leave Zotero Desktop open/syncing so it uploads to the group."
            ),
        }
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            raise PermissionError(
                "Local zotero.sqlite is locked (Zotero Desktop is using it). "
                "Quit Zotero briefly and retry, or enable group write on the "
                "API key at https://www.zotero.org/settings/keys."
            ) from exc
        raise RuntimeError(f"Local attachment insert failed: {exc}") from exc
    finally:
        con.close()


def search_local_items(
    query: str,
    *,
    limit: int = 25,
    db_path: Optional[Path] = None,
    library_type: str = "user",
    library_id: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Run ``search_local`` and reshape hits toward Web API item dicts."""
    resolved = find_zotero_db(db_path)
    with ZoteroDB(resolved) as zdb:
        hits = zdb.search_local(query, limit=limit, include_notes=True)
        local_library_id: Optional[int] = None
        if library_type == "group" and library_id is not None:
            local_library_id = _local_library_id_for_group(zdb.conn, int(library_id))
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for hit in hits:
            key = hit.get("key") or hit.get("itemKey")
            if not key or key in seen:
                continue
            try:
                item = zdb.get_item(str(key))
            except Exception:  # noqa: BLE001
                continue
            if local_library_id is not None and int(item.get("libraryID") or -1) != local_library_id:
                continue
            seen.add(str(key))
            out.append(_local_item_to_web_shape(item))
            if len(out) >= limit:
                break
        return out


def get_local_item(
    key: str,
    *,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Fetch one item from the local DB in a Web-API-like shape."""
    resolved = find_zotero_db(db_path)
    with ZoteroDB(resolved) as zdb:
        return _local_item_to_web_shape(zdb.get_item(key))


def _local_item_to_web_shape(item: dict[str, Any]) -> dict[str, Any]:
    fields = dict(item.get("fields") or {})
    data = {
        "key": item.get("key"),
        "itemType": item.get("itemType"),
        "creators": item.get("creators") or [],
        "tags": [{"tag": t} if isinstance(t, str) else t for t in (item.get("tags") or [])],
        "collections": [
            c.get("key") if isinstance(c, dict) else c for c in (item.get("collections") or [])
        ],
        "relations": {},
    }
    data.update(fields)
    return {
        "key": item.get("key"),
        "version": item.get("version"),
        "library": {"id": item.get("libraryID"), "type": "user"},
        "data": data,
        "meta": {"numChildren": len(item.get("attachments") or [])},
    }


def _resolve_local_library_id(
    conn: sqlite3.Connection,
    *,
    library_type: str,
    library_id: Optional[int],
) -> int:
    if library_type == "group":
        if library_id is None:
            raise ValueError("library_id (group id) is required for group attaches")
        local = _local_library_id_for_group(conn, int(library_id))
        if local is None:
            raise FileNotFoundError(
                f"Group {library_id} is not present in the local Zotero DB "
                "(sync the group in Zotero Desktop first)."
            )
        return int(local)
    row = conn.execute(
        "SELECT libraryID FROM libraries WHERE type = 'user' ORDER BY libraryID LIMIT 1"
    ).fetchone()
    if row is None:
        raise FileNotFoundError("No user library in local Zotero DB")
    return int(row["libraryID"] if isinstance(row, sqlite3.Row) else row[0])


def _local_library_id_for_group(conn: sqlite3.Connection, group_id: int) -> Optional[int]:
    row = conn.execute(
        "SELECT libraryID FROM groups WHERE groupID = ?",
        (int(group_id),),
    ).fetchone()
    if row is None:
        return None
    return int(row["libraryID"] if isinstance(row, sqlite3.Row) else row[0])


def _attachment_item_type_id(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT itemTypeID FROM itemTypes WHERE typeName = 'attachment'"
    ).fetchone()
    if row is None:
        raise RuntimeError("itemTypes has no 'attachment' row")
    return int(row["itemTypeID"] if isinstance(row, sqlite3.Row) else row[0])


def _new_item_key(conn: sqlite3.Connection) -> str:
    for _ in range(64):
        key = "".join(random.choice(_KEY_ALPHABET) for _ in range(8))
        exists = conn.execute("SELECT 1 FROM items WHERE key = ? LIMIT 1", (key,)).fetchone()
        if exists is None:
            return key
    raise RuntimeError("Could not allocate a unique Zotero item key")


def _zotero_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _set_item_field(cur: sqlite3.Cursor, item_id: int, field_name: str, value: str) -> None:
    field = cur.execute(
        "SELECT fieldID FROM fields WHERE fieldName = ?",
        (field_name,),
    ).fetchone()
    if field is None:
        raise RuntimeError(f"Unknown field {field_name!r} in local Zotero schema")
    field_id = int(field["fieldID"] if isinstance(field, sqlite3.Row) else field[0])
    existing = cur.execute(
        "SELECT valueID FROM itemDataValues WHERE value = ?",
        (value,),
    ).fetchone()
    if existing is not None:
        value_id = int(
            existing["valueID"] if isinstance(existing, sqlite3.Row) else existing[0]
        )
    else:
        cur.execute("INSERT INTO itemDataValues(value) VALUES (?)", (value,))
        value_id = int(cur.lastrowid)
    cur.execute(
        "INSERT OR REPLACE INTO itemData(itemID, fieldID, valueID) VALUES (?, ?, ?)",
        (item_id, field_id, value_id),
    )


def web_failure_summary(exc: BaseException) -> str:
    """Short string for fallback result payloads / stderr."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is not None:
        return f"HTTP {status}: {exc}"
    return str(exc)
