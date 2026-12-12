"""Read-only access to the local `zotero.sqlite` database.

Faster than the Web API and works offline, but only sees what the Zotero
desktop app has synced. Zotero holds a write lock while it runs, so this
module falls back to a temporary snapshot copy when the live file is
locked -- see `_ResilientSQLiteConnection`.

Also holds the `Safe*Clause` builders, which exist so that user-supplied
sort and filter values can never be concatenated into SQL."""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import shutil
import sqlite3
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .models import safe_int_coerce, safe_str_coerce

# ---------- Zotero DB access (read-only) ----------
class _ResilientSQLiteConnection:
    """Proxy SQLite connection that can reopen from a snapshot on lock errors."""

    def __init__(self, owner: "_ZoteroDBBase", raw_conn: sqlite3.Connection):
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_raw_conn", raw_conn)

    def replace_raw(self, raw_conn: sqlite3.Connection) -> None:
        """Swap in a new underlying connection after a fallback to a snapshot.

        Args:
            raw_conn: The replacement sqlite3 connection.
        """
        object.__setattr__(self, "_raw_conn", raw_conn)

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor:
        """Run a statement, retrying against a snapshot if the database is locked.

        Zotero holds a write lock while the desktop app is open. Rather than fail,
        the owner copies the database to a temporary file and retries there.

        Args:
            sql: SQL statement.
            parameters: Bound parameters.

        Returns:
            The sqlite3 cursor.
        """
        try:
            return self._raw_conn.execute(sql, parameters)
        except sqlite3.OperationalError as exc:
            if not self._owner._is_lock_error(exc):
                raise
            self._owner._switch_to_snapshot(trigger=str(exc))
            return self._raw_conn.execute(sql, parameters)

    def close(self) -> None:
        """Close the underlying connection."""
        self._raw_conn.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw_conn, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in {"_owner", "_raw_conn"}:
            object.__setattr__(self, name, value)
            return
        setattr(self._raw_conn, name, value)


class _ZoteroDBBase:
    """Read-only interface to local Zotero SQLite database.

    Provides methods to query items, attachments, notes, tags, and collections
    directly from the local database without API calls.
    """

    def __init__(self, db_path: pathlib.Path):
        self.db_path = db_path
        self.data_dir = db_path.parent
        self.storage_dir = self.data_dir / "storage"
        self._snapshot_dir: Optional[pathlib.Path] = None
        self.read_mode = "ro"
        raw_conn = self._connect_readonly(db_path)
        self._configure_connection(raw_conn)
        self.conn = _ResilientSQLiteConnection(self, raw_conn)

    def _configure_connection(self, conn: sqlite3.Connection) -> None:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = 1")

    @staticmethod
    def _is_lock_error(exc: BaseException) -> bool:
        return "locked" in str(exc).lower()

    def _connect_uri(self, db_path: pathlib.Path, *, immutable: bool = False) -> sqlite3.Connection:
        uri = f"file:{db_path}?mode=ro"
        if immutable:
            uri += "&immutable=1"
        return sqlite3.connect(uri, uri=True)

    def _probe_connection(self, conn: sqlite3.Connection) -> None:
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()

    def _copy_snapshot_files(self, db_path: pathlib.Path) -> pathlib.Path:
        snapshot_dir = pathlib.Path(tempfile.mkdtemp(prefix="zotero-db-snapshot-"))
        snapshot_db = snapshot_dir / db_path.name
        shutil.copy2(db_path, snapshot_db)
        for suffix in ("-wal", "-shm"):
            sidecar = db_path.parent / f"{db_path.name}{suffix}"
            if sidecar.exists():
                shutil.copy2(sidecar, snapshot_dir / sidecar.name)
        if self._snapshot_dir is not None and self._snapshot_dir != snapshot_dir:
            shutil.rmtree(self._snapshot_dir, ignore_errors=True)
        self._snapshot_dir = snapshot_dir
        return snapshot_db

    def _connect_snapshot(self, db_path: pathlib.Path) -> sqlite3.Connection:
        snapshot_db = self._copy_snapshot_files(db_path)
        conn = self._connect_uri(snapshot_db)
        self.read_mode = "snapshot"
        return conn

    def _connect_readonly(self, db_path: pathlib.Path) -> sqlite3.Connection:
        try:
            conn = self._connect_uri(db_path)
            try:
                self._probe_connection(conn)
            except sqlite3.OperationalError as exc:
                conn.close()
                if not self._is_lock_error(exc):
                    raise
                conn = self._connect_uri(db_path, immutable=True)
                self.read_mode = "immutable"
                try:
                    self._probe_connection(conn)
                except sqlite3.OperationalError as immutable_exc:
                    conn.close()
                    if not self._is_lock_error(immutable_exc):
                        raise
                    conn = self._connect_snapshot(db_path)
            return conn
        except sqlite3.OperationalError as exc:
            if not self._is_lock_error(exc):
                raise
            try:
                conn = self._connect_uri(db_path, immutable=True)
                self.read_mode = "immutable"
                try:
                    self._probe_connection(conn)
                except sqlite3.OperationalError as immutable_exc:
                    conn.close()
                    if not self._is_lock_error(immutable_exc):
                        raise
                    conn = self._connect_snapshot(db_path)
                return conn
            except sqlite3.OperationalError as immutable_exc:
                if not self._is_lock_error(immutable_exc):
                    raise
                return self._connect_snapshot(db_path)

    def _switch_to_snapshot(self, *, trigger: str = "") -> None:
        if self.read_mode == "snapshot":
            return
        current = getattr(self.conn, "_raw_conn", None)
        snapshot_conn = self._connect_snapshot(self.db_path)
        self._configure_connection(snapshot_conn)
        if current is not None:
            with contextlib.suppress(Exception):
                current.close()
        self.conn.replace_raw(snapshot_conn)

    def close(self) -> None:
        """Close the database connection and remove any snapshot copy."""
        with contextlib.suppress(Exception):
            self.conn.close()
        if self._snapshot_dir is not None:
            shutil.rmtree(self._snapshot_dir, ignore_errors=True)
            self._snapshot_dir = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def list_tables(self) -> List[str]:
        """List the table names in the Zotero database.

        Returns:
            Table names, sorted by sqlite's own order.
        """
        rows = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        return [r["name"] for r in rows]

    def list_libraries(self) -> List[Dict[str, Any]]:
        """List the libraries stored locally, personal and group.

        Returns:
            One record per library, with its id, type, and display name.
        """
        sql = """
            SELECT
                l.libraryID,
                l.type,
                l.editable,
                l.filesEditable,
                l.version,
                g.groupID,
                g.name AS groupName,
                g.description AS groupDescription
            FROM libraries l
            LEFT JOIN groups g ON g.libraryID = l.libraryID
            ORDER BY l.libraryID
        """
        rows = self.conn.execute(sql).fetchall()
        libraries: List[Dict[str, Any]] = []
        for row in rows:
            rec = dict(row)
            if rec.get("type") == "user":
                rec["displayName"] = "My Library"
            else:
                rec["displayName"] = rec.get("groupName") or f"Group {rec.get('groupID')}"
            libraries.append(rec)
        return libraries

    def get_library(self, library_id: int) -> Dict[str, Any]:
        """Look up one library by its local id.

        Args:
            library_id: Local library id (1 is the personal library).

        Returns:
            The library record.

        Raises:
            RuntimeError: if no library has that id.
        """
        sql = """
            SELECT
                l.libraryID,
                l.type,
                l.editable,
                l.filesEditable,
                l.version,
                g.groupID,
                g.name AS groupName,
                g.description AS groupDescription
            FROM libraries l
            LEFT JOIN groups g ON g.libraryID = l.libraryID
            WHERE l.libraryID = ?
        """
        row = self.conn.execute(sql, (library_id,)).fetchone()
        if row is None:
            raise ValueError(f"No Zotero library with libraryID={library_id}")
        rec = dict(row)
        if rec.get("type") == "user":
            rec["displayName"] = "My Library"
        else:
            rec["displayName"] = rec.get("groupName") or f"Group {rec.get('groupID')}"
        return rec

    def _resolve_collection_child(
        self,
        *,
        library_id: int,
        name: str,
        parent_collection_id: Optional[int],
    ) -> Dict[str, Any]:
        if parent_collection_id is None:
            sql = """
                SELECT collectionID, libraryID, key, collectionName, parentCollectionID
                FROM collections
                WHERE libraryID = ? AND parentCollectionID IS NULL AND collectionName = ? COLLATE NOCASE
                ORDER BY collectionID
            """
            params: Tuple[Any, ...] = (library_id, name)
        else:
            sql = """
                SELECT collectionID, libraryID, key, collectionName, parentCollectionID
                FROM collections
                WHERE libraryID = ? AND parentCollectionID = ? AND collectionName = ? COLLATE NOCASE
                ORDER BY collectionID
            """
            params = (library_id, parent_collection_id, name)
        rows = self.conn.execute(sql, params).fetchall()
        if not rows:
            parent_label = "library root" if parent_collection_id is None else f"collectionID={parent_collection_id}"
            raise ValueError(f"Collection segment {name!r} not found under {parent_label} in libraryID={library_id}.")
        if len(rows) > 1:
            raise ValueError(
                f"Collection segment {name!r} is ambiguous under "
                f"{'library root' if parent_collection_id is None else f'collectionID={parent_collection_id}'} "
                f"in libraryID={library_id}."
            )
        return dict(rows[0])

    def _collection_lineage(self, collection_id: int) -> List[Dict[str, Any]]:
        sql = """
            WITH RECURSIVE lineage(
                collectionID,
                libraryID,
                key,
                collectionName,
                parentCollectionID,
                depth
            ) AS (
                SELECT collectionID, libraryID, key, collectionName, parentCollectionID, 0
                FROM collections
                WHERE collectionID = ?
                UNION ALL
                SELECT c.collectionID, c.libraryID, c.key, c.collectionName, c.parentCollectionID, lineage.depth + 1
                FROM collections c
                JOIN lineage ON lineage.parentCollectionID = c.collectionID
            )
            SELECT collectionID, libraryID, key, collectionName, parentCollectionID, depth
            FROM lineage
            ORDER BY depth DESC
        """
        rows = self.conn.execute(sql, (collection_id,)).fetchall()
        return [dict(row) for row in rows]

    def resolve_library_path(self, library_path: str) -> Dict[str, Any]:
        """Resolve a human path like `/My Library/Research/Papers` to a collection.

        Lets callers name a collection the way it appears in the Zotero sidebar
        instead of having to know its key.

        Args:
            library_path: Slash-separated path starting at a library name.

        Returns:
            The resolved library and collection, with the ids needed to query.

        Raises:
            RuntimeError: if any path segment does not match.
        """
        parts = [part.strip() for part in library_path.strip().split("/") if part.strip()]
        if not parts:
            raise ValueError("Library path is empty.")

        root = parts[0].casefold()
        collection_segments: List[str]
        if root == "my library":
            library = self.get_library(1)
            collection_segments = parts[1:]
            path_prefix = ["My Library"]
        elif root == "group libraries":
            if len(parts) < 2:
                raise ValueError("Group library paths must look like /Group Libraries/<group name>/...")
            group_name = parts[1]
            sql = """
                SELECT
                    l.libraryID,
                    l.type,
                    l.editable,
                    l.filesEditable,
                    l.version,
                    g.groupID,
                    g.name AS groupName,
                    g.description AS groupDescription
                FROM groups g
                JOIN libraries l ON l.libraryID = g.libraryID
                WHERE g.name = ? COLLATE NOCASE
                ORDER BY g.groupID
            """
            rows = self.conn.execute(sql, (group_name,)).fetchall()
            if not rows:
                raise ValueError(f"Group library {group_name!r} was not found in the local Zotero DB.")
            if len(rows) > 1:
                raise ValueError(f"Group library name {group_name!r} is ambiguous in the local Zotero DB.")
            library = dict(rows[0])
            library["displayName"] = library.get("groupName") or group_name
            collection_segments = parts[2:]
            path_prefix = ["Group Libraries", library["displayName"]]
        else:
            raise ValueError(
                "Library path must start with /My Library/ or /Group Libraries/<group name>/."
            )

        collection: Optional[Dict[str, Any]] = None
        parent_collection_id: Optional[int] = None
        resolved_segments: List[str] = []
        for segment in collection_segments:
            collection = self._resolve_collection_child(
                library_id=int(library["libraryID"]),
                name=segment,
                parent_collection_id=parent_collection_id,
            )
            parent_collection_id = int(collection["collectionID"])
            resolved_segments.append(str(collection["collectionName"]))

        resolved_path_parts = path_prefix + resolved_segments
        if collection is not None:
            lineage = self._collection_lineage(int(collection["collectionID"]))
            collection["path"] = "/" + "/".join(path_prefix + [str(node["collectionName"]) for node in lineage]) + "/"
        return {
            "inputPath": library_path,
            "library": library,
            "collection": collection,
            "collectionSegments": collection_segments,
            "resolvedPath": "/" + "/".join(resolved_path_parts) + "/",
        }

    def descendant_collection_ids(self, collection_id: int) -> List[int]:
        """Return a collection's id together with every id beneath it.

        Args:
            collection_id: Local collection id to start from.

        Returns:
            The starting id followed by all descendants.
        """
        sql = """
            WITH RECURSIVE tree(collectionID) AS (
                SELECT collectionID FROM collections WHERE collectionID = ?
                UNION ALL
                SELECT c.collectionID
                FROM collections c
                JOIN tree ON c.parentCollectionID = tree.collectionID
            )
            SELECT collectionID FROM tree ORDER BY collectionID
        """
        rows = self.conn.execute(sql, (collection_id,)).fetchall()
        return [int(row["collectionID"]) for row in rows]

    def dump_table(
        self,
        table: str,
        limit: int = 50,
        where: Optional[str] = None,
        order: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Dump rows from a Zotero DB table.

        WARNING: The where and order parameters are concatenated into SQL.
        This database is opened read-only, limiting damage, but callers should
        only pass trusted input to these parameters.

        Args:
            table: Table name (validated against existing tables)
            limit: Maximum rows to return (0 for unlimited)
            where: SQL WHERE clause without 'WHERE' keyword (use with caution)
            order: SQL ORDER BY clause without 'ORDER BY' keyword (use with caution)

        Returns:
            List of row dictionaries
        """
        if table not in self.list_tables():
            raise ValueError(f"Unknown table: {table}")

        # Basic validation to prevent obvious SQL injection attempts
        if where and any(dangerous in where.lower() for dangerous in [';', '--', '/*', '*/', 'drop ', 'delete ', 'insert ', 'update ']):
            raise ValueError("WHERE clause contains potentially dangerous SQL keywords")
        if order and any(dangerous in order.lower() for dangerous in [';', '--', '/*', '*/']):
            raise ValueError("ORDER clause contains potentially dangerous SQL keywords")

        sql = f"SELECT * FROM {table}"
        if where:
            sql += f" WHERE {where}"
        if order:
            sql += f" ORDER BY {order}"
        if limit > 0:
            sql += f" LIMIT {limit}"
        rows = self.conn.execute(sql).fetchall()
        return [dict(row) for row in rows]

    def get_settings(self) -> Dict[str, Any]:
        """Read Zotero's local settings table.

        Returns:
            Settings as a nested mapping keyed by setting name.
        """
        if "settings" not in self.list_tables():
            return {}
        rows = self.conn.execute("SELECT key, value FROM settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def _item_id_from_key(self, key: str) -> Optional[int]:
        row = self.conn.execute("SELECT itemID FROM items WHERE key = ?", (key,)).fetchone()
        return row["itemID"] if row else None

    def _item_type(self, item_type_id: int) -> str:
        row = self.conn.execute("SELECT typeName FROM itemTypes WHERE itemTypeID = ?", (item_type_id,)).fetchone()
        return row["typeName"] if row else f"itemTypeID:{item_type_id}"

    def _item_fields(self, item_id: int) -> Dict[str, Any]:
        sql = """
            SELECT f.fieldName AS field, v.value AS value
            FROM itemData d
            JOIN fields f ON f.fieldID = d.fieldID
            JOIN itemDataValues v ON v.valueID = d.valueID
            WHERE d.itemID = ?
        """
        rows = self.conn.execute(sql, (item_id,)).fetchall()
        return {row["field"]: row["value"] for row in rows}

    def _item_creators(self, item_id: int) -> List[Dict[str, Any]]:
        sql = """
            SELECT
                ic.orderIndex,
                ct.creatorType,
                c.firstName,
                c.lastName,
                c.fieldMode
            FROM itemCreators ic
            JOIN creators c ON c.creatorID = ic.creatorID
            JOIN creatorTypes ct ON ct.creatorTypeID = ic.creatorTypeID
            WHERE ic.itemID = ?
            ORDER BY ic.orderIndex
        """
        rows = self.conn.execute(sql, (item_id,)).fetchall()
        creators: List[Dict[str, Any]] = []
        for row in rows:
            rec = dict(row)
            first = safe_str_coerce(rec.get("firstName"), default="", source_field="firstName") or ""
            last = safe_str_coerce(rec.get("lastName"), default="", source_field="lastName") or ""
            if safe_int_coerce(rec.get("fieldMode"), default=0, source_field="fieldMode") == 1:
                rec["name"] = last or first
            else:
                rec["name"] = f"{first} {last}".strip()
            creators.append(rec)
        return creators

    def _item_tags(self, item_id: int) -> List[str]:
        sql = """
            SELECT t.name AS tag
            FROM tags t
            JOIN itemTags it ON it.tagID = t.tagID
            WHERE it.itemID = ?
        """
        return [row["tag"] for row in self.conn.execute(sql, (item_id,)).fetchall()]

    def _item_collections(self, item_id: int) -> List[Dict[str, Any]]:
        sql = """
            SELECT c.collectionID, c.key, c.collectionName
            FROM collectionItems ci
            JOIN collections c ON c.collectionID = ci.collectionID
            WHERE ci.itemID = ?
        """
        rows = self.conn.execute(sql, (item_id,)).fetchall()
        return [dict(row) for row in rows]

    def _item_notes(self, item_id: int) -> List[Dict[str, Any]]:
        sql = """
            SELECT n.itemID, n.parentItemID, n.note, i.key
            FROM itemNotes n
            JOIN items i ON i.itemID = n.itemID
            WHERE n.parentItemID = ?
        """
        rows = self.conn.execute(sql, (item_id,)).fetchall()
        return [dict(row) for row in rows]

    def _attachments(self, parent_item_id: int) -> List[Dict[str, Any]]:
        sql = """
            SELECT
                ia.itemID AS attachmentItemID,
                ia.parentItemID,
                ia.path,
                ia.linkMode,
                ia.contentType,
                ia.storageModTime,
                ia.storageHash,
                i.key AS attachmentKey
            FROM itemAttachments ia
            JOIN items i ON i.itemID = ia.itemID
            WHERE ia.parentItemID = ?
        """
        rows = self.conn.execute(sql, (parent_item_id,)).fetchall()
        attachments: List[Dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["resolvedPath"] = self._resolve_attachment_path(data.get("path") or "", data.get("attachmentKey"))
            att_fields = self._item_fields(data["attachmentItemID"])
            data["fields"] = att_fields
            data["title"] = att_fields.get("title") or att_fields.get("fileTitle")
            resolved_path = data.get("resolvedPath")
            if isinstance(resolved_path, str) and resolved_path:
                p = pathlib.Path(resolved_path).expanduser()
                data["filename"] = p.name
                exists = p.exists()
                data["exists"] = exists
                if exists:
                    try:
                        stat = p.stat()
                        data["filesize"] = stat.st_size
                        data["mtime"] = stat.st_mtime
                    except (OSError, PermissionError):
                        # File exists but can't be stat'd (permissions, etc.)
                        data["filesize"] = None
                        data["mtime"] = None
            else:
                data["filename"] = None
                data["exists"] = False
                data["filesize"] = None
                data["mtime"] = None
            attachments.append(data)
        return attachments

    def _resolve_attachment_path(self, path: str, attachment_key: Optional[str]) -> Optional[str]:
        if not path:
            return None
        if path.startswith("storage:"):
            rel = path.split("storage:", 1)[1]
            if attachment_key:
                return str(self.storage_dir / attachment_key / rel)
            return str(self.storage_dir / rel)
        p = pathlib.Path(path)
        if not p.is_absolute():
            if attachment_key:
                return str(self.storage_dir / attachment_key / path)
            return str(self.storage_dir / path)
        return str(p)

    def get_item(self, key: str) -> Dict[str, Any]:
        """Retrieve complete item data including fields, tags, notes, and attachments.

        Args:
            key: The Zotero item key

        Returns:
            Dictionary with item metadata, fields, tags, collections, notes, and attachments

        Raises:
            ValueError: If no item exists with the given key
        """
        item_id = self._item_id_from_key(key)
        if item_id is None:
            raise ValueError(f"No item with key: {key}")
        meta_row = self.conn.execute(
            """
            SELECT
                itemID,
                key,
                libraryID,
                itemTypeID,
                dateAdded,
                dateModified,
                clientDateModified,
                version,
                synced
            FROM items
            WHERE itemID = ?
            """,
            (item_id,),
        ).fetchone()
        item: Dict[str, Any] = dict(meta_row)
        item["itemType"] = self._item_type(meta_row["itemTypeID"])
        item["fields"] = self._item_fields(item_id)
        item["creators"] = self._item_creators(item_id)
        item["tags"] = self._item_tags(item_id)
        item["collections"] = self._item_collections(item_id)
        item["notes"] = self._item_notes(item_id)
        item["attachments"] = self._attachments(item_id)
        return item

    def list_parent_items(
        self,
        *,
        library_id: int,
        collection_id: Optional[int] = None,
        recursive: bool = False,
    ) -> List[Dict[str, Any]]:
        """List top-level items from the local database.

        Args:
            library_id: Restrict to one library.
            collection_ids: Restrict to these collections.
            limit: Maximum rows to return.
            offset: Rows to skip.
            include_trashed: Include items sitting in the trash.

        Returns:
            Item records assembled from the local tables.
        """
        collection_ids: List[int] = []
        if collection_id is not None:
            collection_ids = self.descendant_collection_ids(collection_id) if recursive else [collection_id]

        sql = """
            SELECT DISTINCT
                i.itemID,
                i.key,
                i.libraryID,
                i.dateAdded,
                i.dateModified,
                i.version,
                it.typeName AS itemType
            FROM items i
            JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
        """
        params: List[Any] = []
        if collection_ids:
            placeholders = ",".join("?" for _ in collection_ids)
            sql += f"""
                JOIN collectionItems ci
                  ON ci.itemID = i.itemID
                 AND ci.collectionID IN ({placeholders})
            """
            params.extend(collection_ids)
        sql += """
            LEFT JOIN itemNotes n ON n.itemID = i.itemID
            LEFT JOIN itemAttachments ia ON ia.itemID = i.itemID
            LEFT JOIN itemAnnotations an ON an.itemID = i.itemID
            LEFT JOIN deletedItems d ON d.itemID = i.itemID
            WHERE i.libraryID = ?
              AND n.itemID IS NULL
              AND ia.itemID IS NULL
              AND an.itemID IS NULL
              AND d.itemID IS NULL
            ORDER BY i.dateModified DESC, i.itemID DESC
        """
        params.append(library_id)
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def search_local(
        self,
        query: str,
        limit: int = 50,
        fields: Optional[List[str]] = None,
        include_notes: bool = False,
        keys_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """Search the local database by text.

        Faster than the Web API and works offline, but only sees what the desktop
        app has synced.

        Args:
            query: Text to look for.
            limit: Maximum rows to return.
            fields: Restrict matching to these Zotero field names.
            include_notes: Also search note bodies.
            library_id: Restrict to one library.

        Returns:
            Matching item records.
        """
        if limit <= 0:
            return []
        field_list = fields or ["title", "abstractNote", "publicationTitle"]
        placeholders = ",".join("?" for _ in field_list)
        like = f"%{query}%"

        sql_fields = f"""
            SELECT i.key, it.typeName AS itemType, f.fieldName AS field, v.value AS value
            FROM items i
            JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
            JOIN itemData d ON d.itemID = i.itemID
            JOIN fields f ON f.fieldID = d.fieldID
            JOIN itemDataValues v ON v.valueID = d.valueID
            WHERE f.fieldName IN ({placeholders}) AND v.value LIKE ?
            LIMIT ?
        """
        params: List[Any] = list(field_list) + [like, limit]
        rows = self.conn.execute(sql_fields, params).fetchall()
        results = [dict(row) for row in rows]

        if include_notes and len(results) < limit:
            remaining = limit - len(results)
            sql_notes = """
                SELECT i.key, it.typeName AS itemType, 'note' AS field, n.note AS value
                FROM itemNotes n
                JOIN items i ON i.itemID = n.parentItemID
                JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
                WHERE n.note LIKE ?
                LIMIT ?
            """
            note_rows = self.conn.execute(sql_notes, (like, remaining)).fetchall()
            results.extend(dict(row) for row in note_rows)

        if keys_only:
            seen = set()
            keys = []
            for row in results:
                key = row.get("key")
                if key and key not in seen:
                    seen.add(key)
                    keys.append(key)
            return [{"key": k} for k in keys]

        return results


def find_zotero_db(cli_path: Optional[pathlib.Path]) -> pathlib.Path:
    """Locate the local `zotero.sqlite` file.

    Checks, in order: the explicit path, `ZOTERO_DB_PATH`, then the standard
    macOS location under `~/Zotero`.

    Args:
        cli_path: Explicit path from `--db-path`, if given.

    Returns:
        Path to the database file.

    Raises:
        RuntimeError: if no database can be found.
    """
    if cli_path:
        p = cli_path.expanduser()
        if not p.exists():
            raise FileNotFoundError(f"DB path not found: {p}")
        return p
    env_path = os.environ.get("ZOTERO_DB_PATH")
    if env_path:
        p = pathlib.Path(env_path).expanduser()
        if p.exists():
            return p
        raise FileNotFoundError(f"ZOTERO_DB_PATH not found: {p}")
    candidates: List[pathlib.Path] = []
    candidates.append(pathlib.Path.home() / "Zotero" / "zotero.sqlite")
    profiles_dir = pathlib.Path.home() / "Library" / "Application Support" / "Zotero" / "Profiles"
    if profiles_dir.exists():
        for profile in profiles_dir.iterdir():
            if profile.is_dir():
                candidates.append(profile / "zotero.sqlite")
    existing = [c for c in candidates if c.exists()]
    if not existing:
        searched = "\n  - ".join(str(c) for c in candidates)
        raise FileNotFoundError(
            "Could not locate zotero.sqlite. Set --db-path or ZOTERO_DB_PATH. "
            f"Searched:\n  - {searched}"
        )
    existing.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return existing[0]


class SafeWhereClause:
    """Build parameterized WHERE clauses safely."""

    _IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
    _VALID_OPERATORS = {"=", "!=", "<", "<=", ">", ">=", "LIKE", "IN", "BETWEEN"}

    def __init__(self) -> None:
        self.conditions: List[Tuple[str, str, Any]] = []

    def add_condition(self, column: str, operator: str, value: Any) -> None:
        """Add one `column op value` condition.

        The column name is validated against an allowlist and the value is always
        bound as a parameter, so caller input cannot become SQL.

        Args:
            column: Column name.
            operator: Comparison operator.
            value: Value to bind.

        Raises:
            ValueError: if the column or operator is not allowed.
        """
        if not self._IDENTIFIER_RE.match(column):
            raise ValueError(f"Invalid column name: {column}")
        op = operator.upper().strip()
        if op not in self._VALID_OPERATORS:
            raise ValueError(f"Invalid operator: {operator}")
        if op == "IN":
            if not isinstance(value, (list, tuple)) or not value:
                raise ValueError("IN operator requires a non-empty list/tuple")
        if op == "BETWEEN":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise ValueError("BETWEEN operator requires exactly two values")
        self.conditions.append((column, op, value))

    def build(self) -> Tuple[str, List[Any]]:
        """Render the accumulated conditions.

        Returns:
            The WHERE fragment and its bound parameters, in order.
        """
        if not self.conditions:
            return "", []
        sql_parts: List[str] = []
        params: List[Any] = []
        for column, operator, value in self.conditions:
            if operator == "IN":
                placeholders = ",".join("?" for _ in value)
                sql_parts.append(f"{column} IN ({placeholders})")
                params.extend(value)
            elif operator == "BETWEEN":
                sql_parts.append(f"{column} BETWEEN ? AND ?")
                params.extend(value)
            else:
                sql_parts.append(f"{column} {operator} ?")
                params.append(value)
        return " AND ".join(sql_parts), params


class SafeOrderClause:
    """Build validated ORDER BY clauses safely."""

    _IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

    def __init__(self) -> None:
        self.columns: List[Tuple[str, str]] = []

    def add_column(self, column: str, direction: str = "ASC") -> None:
        """Add one ORDER BY column.

        Args:
            column: Column name, validated against an allowlist.
            direction: `ASC` or `DESC`.

        Raises:
            ValueError: if the column or direction is not allowed.
        """
        if not self._IDENTIFIER_RE.match(column):
            raise ValueError(f"Invalid column name: {column}")
        dir_upper = direction.upper().strip()
        if dir_upper not in {"ASC", "DESC"}:
            raise ValueError(f"Invalid sort direction: {direction}")
        self.columns.append((column, dir_upper))

    def build(self) -> str:
        """Render the ORDER BY fragment.

        Returns:
            The fragment, or an empty string when no columns were added.
        """
        return ", ".join(f"{column} {direction}" for column, direction in self.columns)


class ZoteroDB(_ZoteroDBBase):
    _IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

    def _validate_table_name(self, table: str) -> str:
        if not self._IDENTIFIER_RE.match(table):
            raise ValueError(f"Invalid table name: {table}")
        if table not in self.list_tables():
            raise ValueError(f"Unknown table: {table}")
        return table

    def get_table_columns(self, table: str) -> List[str]:
        """List the column names of a table.

        Args:
            table: Table name.

        Returns:
            Column names in declaration order.
        """
        table_name = self._validate_table_name(table)
        rows = self.conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return [str(row[1]) for row in rows]

    def _validate_sql_fragment(self, fragment: str, fragment_name: str) -> None:
        lower = fragment.lower()
        blocked = [";", "--", "/*", "*/", " union ", " drop ", " delete ", " insert ", " update "]
        for token in blocked:
            if token in lower:
                raise ValueError(
                    f"SQL injection detected in {fragment_name} clause: {token.strip()} are not allowed"
                )

    def dump_table(
        self,
        table: str,
        limit: int = 50,
        where: Optional[str] = None,
        order: Optional[str] = None,
        where_safe: Optional[SafeWhereClause] = None,
        order_safe: Optional[SafeOrderClause] = None,
    ) -> List[Dict[str, Any]]:
        """Read rows from one table.

        Args:
            table: Table name, validated against the database's own table list.
            limit: Maximum rows to return.
            offset: Rows to skip.
            order_by: Column to sort by.
            direction: `ASC` or `DESC`.

        Returns:
            Rows as dictionaries keyed by column name.
        """
        table_name = self._validate_table_name(table)
        sql = f"SELECT * FROM {table_name}"
        params: List[Any] = []

        if where_safe is not None:
            where_sql, where_params = where_safe.build()
            if where_sql:
                sql += f" WHERE {where_sql}"
                params.extend(where_params)
        elif where:
            self._validate_sql_fragment(where, "WHERE")
            sql += f" WHERE {where}"

        if order_safe is not None:
            order_sql = order_safe.build()
            if order_sql:
                sql += f" ORDER BY {order_sql}"
        elif order:
            self._validate_sql_fragment(order, "ORDER")
            sql += f" ORDER BY {order}"

        if limit > 0:
            sql += " LIMIT ?"
            params.append(limit)

        rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def list_notes_for_item(self, key: str) -> List[Dict[str, Any]]:
        """List the notes attached to one item.

        Args:
            key: Item key.

        Returns:
            Note records with their HTML bodies.
        """
        item_id = self._item_id_from_key(key)
        if item_id is None:
            raise ValueError(f"No item with key: {key}")
        sql = """
            SELECT
                i.key AS noteKey,
                n.note AS noteHtml,
                n.parentItemID AS parentItemID
            FROM itemNotes n
            JOIN items i ON i.itemID = n.itemID
            WHERE n.parentItemID = ?
            ORDER BY n.itemID
        """
        rows = self.conn.execute(sql, (item_id,)).fetchall()
        return [dict(row) for row in rows]

    def list_attachment_records(self, parent_key: Optional[str] = None) -> List[Dict[str, Any]]:
        """List an item's attachments, including resolved local file paths.

        Args:
            key: Parent item key.

        Returns:
            Attachment records; `path` is None when the file is not stored locally.
        """
        sql = """
            SELECT
                ia.itemID AS attachmentItemID,
                i.key AS attachmentKey,
                ia.parentItemID AS parentItemID,
                p.key AS parentKey,
                ia.path AS path,
                ia.contentType AS contentType,
                ia.storageModTime AS storageModTime
            FROM itemAttachments ia
            JOIN items i ON i.itemID = ia.itemID
            LEFT JOIN items p ON p.itemID = ia.parentItemID
        """
        params: List[Any] = []
        if parent_key:
            sql += " WHERE p.key = ?"
            params.append(parent_key)
        sql += " ORDER BY ia.itemID"
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        records: List[Dict[str, Any]] = []
        for row in rows:
            rec = dict(row)
            rec["resolvedPath"] = self._resolve_attachment_path(
                safe_str_coerce(rec.get("path"), default="", source_field="path") or "",
                safe_str_coerce(rec.get("attachmentKey"), default=None, source_field="attachmentKey"),
            )
            records.append(rec)
        return records
