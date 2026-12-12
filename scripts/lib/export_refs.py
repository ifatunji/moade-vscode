"""Parameterized refs.bib export for registered research projects."""

from __future__ import annotations

from lib._bootstrap import ensure_meta_paths

ensure_meta_paths()

import hashlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from zotero.api import ZoteroAPIClient, paginate_all, unwrap_response_data
from zotero.bibexport import (
    augment_bib_text_with_custom_fields,
    build_bib_custom_field_map,
    collect_item_data_by_keys,
    export_via_zotero_api,
)
from zotero.projects import ProjectSpec
from zotero.util import extract_item_data

from lib.citekeys import make_citekey
from lib.collection_scope import CollectionScope, resolve_collection_scope, scope_metadata
from lib.identifiers import select_export_isbn, split_isbn_values
from lib.text import strip_markup

DEFAULT_EXCLUDE_TYPES = frozenset({"attachment", "note", "annotation"})
# The Zotero API accepts up to 100 ``itemKey`` values per request.  Keep this
# deliberately below that ceiling: direct BibTeX rendering can be materially
# slower than JSON reads, while one request per record turns a normal Life
# export into an unbounded thousand-request operation.  Custom fields are
# injected after the API export, so batching does not discard them.
DEFAULT_BIB_EXPORT_BATCH_SIZE = 50


def first_contentful_line(text: str) -> str:
    """Return the first non-empty line in *text*."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def header_allows_write(spec: ProjectSpec, first_line: str) -> bool:
    """Report whether an existing bib's first line permits overwrite for *spec*."""
    if not first_line:
        return True
    canonical = spec.header.strip()
    if first_line.strip() == canonical:
        return True
    if spec.name == "distinct":
        if first_line.startswith("% Annotated bibliography exported from Zotero"):
            return True
        if "FXFZ3KDA" in first_line:
            return True
    return False


def check_bib_ownership(spec: ProjectSpec, *, force: bool = False) -> None:
    """Raise SystemExit when the target bib belongs to another project.

    Args:
        spec: Project whose bib path is being written.
        force: When True, skip the ownership check.
    """
    path = spec.bib_path
    if path is None:
        raise SystemExit(
            f"Project {spec.name!r} has no 'refs path. "
            "Lock one before exporting a bibliography."
        )
    if force:
        return
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    first = first_contentful_line(text)
    if header_allows_write(spec, first):
        return
    raise SystemExit(
        f"Refusing to overwrite {path}: first contentful line {first!r} "
        f"does not match {spec.label} header ({spec.header.strip()!r}). "
        f"Use --force to override."
    )


def _item_type(item: Mapping[str, Any]) -> str:
    data = extract_item_data(item)
    if isinstance(data, dict):
        return str(data.get("itemType") or "").lower()
    return ""


def _item_key(item: Mapping[str, Any]) -> str:
    data = extract_item_data(item)
    if isinstance(data, dict):
        key = data.get("key")
        if isinstance(key, str):
            return key
    if isinstance(item.get("key"), str):
        return item["key"]
    return ""


def collection_scope_keys(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    arm: str | None = None,
) -> list[str | None]:
    """Return the live recursive key set for a registered project/arm scope."""
    return list(resolve_collection_scope(client, spec, arm=arm).collection_keys)


def fetch_top_level_items(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    exclude_types: Optional[set[str]] = None,
    arm: str | None = None,
    scope: CollectionScope | None = None,
) -> list[dict[str, Any]]:
    """List de-duplicated parent items for a resolved project/arm scope."""
    excluded = set(exclude_types or DEFAULT_EXCLUDE_TYPES)
    resolved_scope = scope or resolve_collection_scope(client, spec, arm=arm)

    raw: list[Any] = []
    for collection_key in resolved_scope.collection_keys:
        def fetch_page(limit: int, start: int, *, _key: str | None = collection_key) -> Any:
            page = client.list_top_items(limit=limit, start=start, collection=_key)
            return unwrap_response_data(page)

        page_items = paginate_all(fetch_page, limit=100, start=0)
        if not isinstance(page_items, list):
            raise RuntimeError("Expected a list of Zotero items from list_top_items.")
        raw.extend(page_items)

    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        if _item_type(item) in excluded:
            continue
        key = _item_key(item)
        if key and key in seen_keys:
            continue
        seen_keys.add(key)
        items.append(item)
    return items


def _require_export_arm(spec: ProjectSpec, arm: str | None) -> None:
    """Keep a research bibliography from inheriting a read-only union scope."""
    if not spec.has_collection_arms:
        return
    if (arm or "both").strip().lower() != "r":
        raise SystemExit(
            f"Project {spec.name!r} has split library arms; bibliography export "
            "requires --arm r. The course arm and the r+c union are not a "
            "locked 'refs source."
        )


def _entry_field(entry: str, name: str) -> str:
    m = re.search(
        rf"^\t{re.escape(name)}\s*=\s*\{{(.*?)(?=\n\t|\n\}})",
        entry,
        re.M | re.S,
    )
    if not m:
        return ""
    return m.group(1).rstrip().rstrip("},").rstrip()


def _entry_zkey(entry: str) -> str:
    m = re.search(r"^\tzkey\s*=\s*\{([^}]+)\}", entry, re.M)
    return m.group(1) if m else ""


def _set_or_replace_field(entry: str, name: str, value: str) -> str:
    line = f"\t{name} = {{{value}}},"
    pat = re.compile(
        rf"^\t{re.escape(name)}\s*=\s*\{{.*?\}}\,?\s*$",
        re.M | re.S,
    )
    if pat.search(entry):
        return pat.sub(line, entry, count=1)
    if re.search(r"^\tzkey\s*=", entry, re.M):
        return re.sub(r"(^\tzkey\s*=)", line + "\n" + r"\1", entry, count=1, flags=re.M)
    return re.sub(r"\n\}\s*$", ",\n" + line + "\n}", entry, count=1)


def _normalize_export_note(note: str) -> str:
    """Flatten Zotero Extra lines into one unambiguous BibTeX note value.

    Zotero's translator preserves line breaks from Extra.  A line that begins
    with a bare number can then look like an unterminated BibTeX value to
    Biber.  Semicolon-delimited lines retain every source token while avoiding
    that parser ambiguity; this changes only the export, never Zotero.
    """
    lines: list[str] = []
    for raw_line in re.split(r"[\r\n]+", note):
        line = re.sub(r"[ \t]+", " ", raw_line).strip().rstrip(";").strip()
        if line:
            lines.append(line)
    return "; ".join(lines)


def postprocess_bib(
    raw: str,
    item_by_zkey: Mapping[str, Mapping[str, Any]],
    spec: ProjectSpec,
) -> str:
    """Rewrite citekeys, inject tex.ids, strip library banner, prepend project header."""
    raw = re.sub(r"^% User .*$\n?", "", raw, flags=re.M)
    raw = re.sub(r"^%.*library_id=.*$\n?", "", raw, flags=re.M)
    parts = re.split(r"(?=@\w+\{)", raw)
    entries: list[str] = []
    for part in parts:
        if part.startswith("@"):
            entries.append(part)

    # Translator/API ordering is not a stable bibliography contract.  Sort by
    # Zotero key before allocating citekey collisions so identical source data
    # always produces byte-identical output.
    entries.sort(key=lambda entry: (_entry_zkey(entry) or "\uffff", entry))

    used: set[str] = set()
    new_entries: list[str] = []
    for entry in entries:
        # Zotero's export occasionally preserves a malformed citation key from
        # imported metadata.  The key is being replaced below, so parse the
        # entry delimiter rather than requiring the source key itself to be a
        # valid BibTeX token.  The delimiter is the comma immediately before
        # the indented field block, not an arbitrary comma in malformed text.
        m = re.match(r"@(\w+)\{(.*?)(?=,\s*\n\t)", entry, re.S)
        if not m:
            new_entries.append(entry)
            continue
        _old_key = m.group(2)
        zkey = _entry_zkey(entry)
        data = item_by_zkey.get(zkey) or {}
        creators = data.get("creators") or []
        author_last = ""
        if creators:
            author_last = (
                creators[0].get("lastName") or creators[0].get("name") or ""
            ).strip()
        if not author_last:
            author_last = _entry_field(entry, "in-text_author1_last") or "anon"
        year = _entry_field(entry, "in-text_year") or (str(data.get("date") or ""))[:4]
        title = strip_markup(data.get("title") or _entry_field(entry, "title"))
        new_key = make_citekey(
            spec.citekey_style,
            author_last,
            year,
            title,
            zkey=zkey,
            used=used,
        )
        entry2 = entry[: m.start(2)] + new_key + entry[m.end(2) :]

        # Zotero permits multiple space-delimited ISBNs, while Biber's ISBN
        # field is scalar.  Normalize only multi-value exports to minimize
        # churn in existing one-ISBN records.  Malformed-only fields remain in
        # the output so project QA can fail closed and identify the source item.
        source_isbn = data.get("ISBN")
        if len(split_isbn_values(source_isbn)) > 1:
            selected_isbn = select_export_isbn(source_isbn)
            if selected_isbn:
                entry2 = _set_or_replace_field(entry2, "isbn", selected_isbn)

        note = _entry_field(entry2, "note")
        tex_line = f"tex.ids= {new_key}"
        if "tex.ids=" in note:
            note2 = re.sub(r"tex\.ids=\s*\S+", tex_line, note, count=1)
        elif note.strip():
            note2 = note.rstrip().rstrip(",") + f"; {tex_line}"
        else:
            note2 = tex_line
        note2 = _normalize_export_note(note2)
        entry2 = _set_or_replace_field(entry2, "note", note2)
        new_entries.append(entry2 if entry2.endswith("\n") else entry2 + "\n")

    body = "\n".join(e.rstrip() + "\n" for e in new_entries)
    text = spec.header + "\n" + body.lstrip("\n")
    if not text.endswith("\n"):
        text += "\n"
    return text


def _bib_entries(text: str) -> list[str]:
    """Return BibTeX entry blocks without the project header/banner."""
    return [
        part.rstrip()
        for part in re.split(r"(?=@\w+\{)", text)
        if part.startswith("@")
    ]


def compare_bib_text(current: str | None, expected: str) -> dict[str, Any]:
    """Describe whether an on-disk bibliography matches a fresh export.

    The exact byte comparison remains authoritative, while Zotero-key deltas
    make a failed check actionable without writing either version.
    """
    expected_entries = _bib_entries(expected)
    expected_keys = [_entry_zkey(entry) for entry in expected_entries]
    expected_counts = Counter(key for key in expected_keys if key)
    expected_by_key = {
        key: entry
        for key, entry in zip(expected_keys, expected_entries, strict=True)
        if key and expected_counts[key] == 1
    }
    expected_sha = hashlib.sha256(expected.encode("utf-8")).hexdigest()

    if current is None:
        return {
            "state": "missing",
            "current_sha256": None,
            "expected_sha256": expected_sha,
            "current_entries": 0,
            "expected_entries": len(expected_entries),
            "added_zkeys": sorted(expected_by_key),
            "removed_zkeys": [],
            "changed_zkeys": [],
            "order_changed": False,
            "header_changed": True,
            "current_duplicate_zkeys": [],
            "expected_duplicate_zkeys": sorted(
                key for key, count in expected_counts.items() if count > 1
            ),
            "current_unkeyed_entries": 0,
            "expected_unkeyed_entries": sum(not key for key in expected_keys),
        }

    current_entries = _bib_entries(current)
    current_keys = [_entry_zkey(entry) for entry in current_entries]
    current_counts = Counter(key for key in current_keys if key)
    current_by_key = {
        key: entry
        for key, entry in zip(current_keys, current_entries, strict=True)
        if key and current_counts[key] == 1
    }
    current_key_set = set(current_by_key)
    expected_key_set = set(expected_by_key)
    added = sorted(expected_key_set - current_key_set)
    removed = sorted(current_key_set - expected_key_set)
    changed = sorted(
        key
        for key in current_key_set & expected_key_set
        if current_by_key[key] != expected_by_key[key]
    )
    byte_identical = current == expected
    return {
        "state": "match" if byte_identical else "stale",
        "current_sha256": hashlib.sha256(current.encode("utf-8")).hexdigest(),
        "expected_sha256": expected_sha,
        "current_entries": len(current_entries),
        "expected_entries": len(expected_entries),
        "added_zkeys": added,
        "removed_zkeys": removed,
        "changed_zkeys": changed,
        "order_changed": (
            not added
            and not removed
            and [key for key in current_keys if key]
            != [key for key in expected_keys if key]
        ),
        "header_changed": first_contentful_line(current)
        != first_contentful_line(expected),
        "current_duplicate_zkeys": sorted(
            key for key, count in current_counts.items() if count > 1
        ),
        "expected_duplicate_zkeys": sorted(
            key for key, count in expected_counts.items() if count > 1
        ),
        "current_unkeyed_entries": sum(not key for key in current_keys),
        "expected_unkeyed_entries": sum(not key for key in expected_keys),
    }


def export_raw_bibtex(
    client: ZoteroAPIClient,
    keys: Sequence[str],
    *,
    batch_size: int = DEFAULT_BIB_EXPORT_BATCH_SIZE,
) -> str:
    """Export BibTeX for *keys* with zkey and in-text helper fields.

    The custom fields are added to the returned text below, not requested
    from Zotero one item at a time.  A bounded batch therefore retains the
    same record-level provenance while avoiding an export whose duration grows
    with one network round trip per parent item.
    """
    if not 1 <= batch_size <= 100:
        raise ValueError("batch_size must be between 1 and 100")
    export_format = "bibtex"
    item_data_by_key = collect_item_data_by_keys(client, list(keys))
    ordered_keys, custom_fields = build_bib_custom_field_map(keys, item_data_by_key)
    raw = export_via_zotero_api(
        client,
        keys=ordered_keys,
        export_format=export_format,
        batch_size=batch_size,
    )
    if not isinstance(raw, str):
        raise RuntimeError("Expected BibTeX text from export_via_zotero_api.")
    return augment_bib_text_with_custom_fields(
        raw,
        ordered_keys=ordered_keys,
        fields_by_key=custom_fields,
    )


def export_refs(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    apply: bool = False,
    check: bool = False,
    force: bool = False,
    exclude_types: Optional[set[str]] = None,
    arm: str | None = None,
    export_batch_size: int = DEFAULT_BIB_EXPORT_BATCH_SIZE,
) -> dict[str, Any]:
    """Export and post-process the project's refs bib.

    Args:
        client: Authenticated client (library_type/id must match *spec*).
        spec: Project configuration.
        apply: When True, write ``spec.bib_path`` after ownership check.
        check: When True, compare the fresh export with disk without writing.
        force: Bypass ownership guard.
        exclude_types: Item types to skip (default attachment/note/annotation).
        arm: Named library arm. Split projects must use their research arm.
        export_batch_size: Zotero keys per rendered-BibTeX request (1--100).

    Returns:
        Stats dict with ``entries``, ``with_abstract``, ``path``, ``written``.
    """
    if apply and check:
        raise ValueError("apply and check modes are mutually exclusive")
    if spec.bib_path is None:
        raise SystemExit(
            f"Project {spec.name!r} has no 'refs path. "
            "Lock one before exporting a bibliography."
        )

    _require_export_arm(spec, arm)
    scope = resolve_collection_scope(client, spec, arm=arm)
    items = fetch_top_level_items(
        client,
        spec,
        exclude_types=exclude_types,
        arm=arm,
        scope=scope,
    )
    item_by_zkey: dict[str, dict[str, Any]] = {}
    for item in items:
        data = extract_item_data(item)
        if not isinstance(data, dict):
            continue
        key = data.get("key")
        if not isinstance(key, str) or not key:
            continue
        item_by_zkey[key] = data
    keys = sorted(item_by_zkey)

    raw = export_raw_bibtex(client, keys, batch_size=export_batch_size)
    final = postprocess_bib(raw, item_by_zkey, spec)

    n_entries = len(re.findall(r"^@\w+\{", final, flags=re.M))
    n_abs = len(re.findall(r"^\tabstract\s*=", final, flags=re.M))
    current = (
        spec.bib_path.read_text(encoding="utf-8", errors="replace")
        if spec.bib_path.is_file()
        else None
    )
    comparison_before_write = compare_bib_text(current, final)
    comparison = comparison_before_write
    written = False
    if apply:
        check_bib_ownership(spec, force=force)
        # Refuse to mkdir the lit folder: a renamed docs root must fail loudly
        # (same lesson as the 2026-08-04 'life path drift).
        if not spec.bib_path.parent.is_dir():
            raise SystemExit(
                f"Literature folder not found at {spec.bib_path.parent}. "
                f"Update the '{spec.name}' entry in zotero/projects.py."
            )
        spec.bib_path.write_text(final, encoding="utf-8")
        comparison = compare_bib_text(
            spec.bib_path.read_text(encoding="utf-8", errors="strict"),
            final,
        )
        written = True

    result = {
        "entries": n_entries,
        "with_abstract": n_abs,
        "path": str(spec.bib_path),
        "written": written,
        "checked": check,
        "comparison": comparison,
        "collection_scope": scope_metadata(scope),
    }
    if apply:
        result["comparison_before_write"] = comparison_before_write
    return result
