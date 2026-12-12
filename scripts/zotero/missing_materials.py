"""Guarded missing-material bibliography export for a registered Zotero project.

This is intentionally separate from ``refs-export``.  A missing-material
bibliography contains only bibliographic parents that lack an abstract and/or
an associated PDF, plus a machine-readable reason for each entry.  It is a
diagnostic snapshot, not the project's ordinary writing bibliography.

The command is read-only with respect to Zotero.  ``--apply`` only replaces
the local diagnostic file, after checking its ownership, its original hash,
and a caller-supplied Zotero library version before and after every read phase.

Example::

    PYTHONPATH=clients python -m zotero.missing_materials \
      --project carr --expected-library-version 1761 --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from lib.citekeys import make_wc_citekey
from lib.collection_scope import resolve_collection_scope
from lib.export_refs import export_raw_bibtex
from lib.status import _fetch_collection_items, _is_pdf_attachment

from .api import ZoteroAPIClient
from .env import load_env_files
from .projects import ProjectSpec, get_project
from .util import extract_item_data

DIAGNOSTIC_MARKER = "% miss.bib"
_SKIP_TYPES = frozenset({"attachment", "note", "annotation"})


class LibraryVersionChanged(RuntimeError):
    """The Zotero library did not retain the caller-approved version."""


class DiagnosticOwnershipError(RuntimeError):
    """The target is not an owned missing-material diagnostic."""


class DiagnosticFileChanged(RuntimeError):
    """The target changed on disk during generation."""


@dataclass(frozen=True)
class MissingMaterial:
    """One bibliographic parent and the material it currently lacks."""

    key: str
    data: Mapping[str, Any]
    reasons: tuple[str, ...]


def _item_key(item: Mapping[str, Any], data: Mapping[str, Any]) -> str:
    return str(item.get("key") or data.get("key") or "")


def classify_missing_materials(
    items: Sequence[Mapping[str, Any]],
) -> list[MissingMaterial]:
    """Return bibliographic parents missing an abstract and/or attached PDF."""
    pdf_parents: set[str] = set()
    parents: list[tuple[str, Mapping[str, Any]]] = []
    seen_parents: set[str] = set()

    for item in items:
        data = extract_item_data(item)
        if not isinstance(data, Mapping):
            continue
        item_type = str(data.get("itemType") or "")
        key = _item_key(item, data)
        if item_type == "attachment":
            parent = str(data.get("parentItem") or "")
            filename = str(data.get("filename") or data.get("title") or "")
            if parent and _is_pdf_attachment(str(data.get("contentType") or ""), filename):
                pdf_parents.add(parent)
            continue
        if item_type in _SKIP_TYPES or not key or key in seen_parents:
            continue
        seen_parents.add(key)
        parents.append((key, data))

    missing: list[MissingMaterial] = []
    for key, data in parents:
        reasons: list[str] = []
        if not str(data.get("abstractNote") or "").strip():
            reasons.append("missing_abstract")
        if key not in pdf_parents:
            reasons.append("missing_pdf")
        if reasons:
            missing.append(MissingMaterial(key=key, data=data, reasons=tuple(reasons)))
    return missing


def _bib_entries(text: str) -> list[str]:
    starts = list(re.finditer(r"(?m)^@\w+\{", text))
    return [
        text[start.start() : (starts[i + 1].start() if i + 1 < len(starts) else len(text))].strip()
        for i, start in enumerate(starts)
    ]


def _entry_header(entry: str) -> tuple[str, str]:
    match = re.match(r"^@(\w+)\{([^,\n]+),", entry)
    if not match:
        raise ValueError("Could not parse BibTeX entry header.")
    return match.group(1), match.group(2).strip()


def _brace_field(entry: str, name: str) -> str:
    """Extract a brace-delimited BibTeX field while preserving nested braces."""
    match = re.search(rf"(?m)^[ \t]+{re.escape(name)}\s*=\s*\{{", entry)
    if not match:
        return ""
    start = match.end()
    depth = 1
    escaped = False
    for index in range(start, len(entry)):
        char = entry[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return entry[start:index]
    raise ValueError(f"Unterminated BibTeX field {name!r}.")


def _existing_citekeys(text: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    seen_citekeys: set[str] = set()
    for entry in _bib_entries(text):
        _entry_type, citekey = _entry_header(entry)
        zkey = _brace_field(entry, "zotero_key").strip().upper()
        if not zkey:
            continue
        if zkey in mapping:
            raise ValueError(f"Duplicate zotero_key in diagnostic: {zkey}")
        if citekey in seen_citekeys:
            raise ValueError(f"Duplicate citekey in diagnostic: {citekey}")
        mapping[zkey] = citekey
        seen_citekeys.add(citekey)
    return mapping


def diagnostic_key_set(text: str) -> set[str]:
    """Return the Zotero parent keys encoded in a diagnostic bibliography."""
    return set(_existing_citekeys(text))


def _raw_entries_by_zkey(raw: str) -> dict[str, tuple[str, str]]:
    entries: dict[str, tuple[str, str]] = {}
    for entry in _bib_entries(raw):
        entry_type, _citekey = _entry_header(entry)
        zkey = _brace_field(entry, "zkey").strip().upper()
        if not zkey:
            continue
        if zkey in entries:
            raise ValueError(f"Zotero export returned duplicate item key {zkey}.")
        entries[zkey] = (entry_type, entry)
    return entries


def _new_diagnostic_citekey(entry: str, zkey: str, used: set[str]) -> str:
    author = _brace_field(entry, "in-text_author1_last") or "anon"
    year = _brace_field(entry, "in-text_year") or "nd"
    title = _brace_field(entry, "title") or "untitled"
    base = make_wc_citekey(author, year, title)
    candidate = f"miss_{base}_{zkey.lower()}"
    suffix = 2
    unique = candidate
    while unique in used:
        unique = f"{candidate}_{suffix}"
        suffix += 1
    used.add(unique)
    return unique


def _render_entry(
    *,
    entry_type: str,
    raw_entry: str,
    zkey: str,
    citekey: str,
    reasons: Sequence[str],
) -> str:
    fields: list[tuple[str, str]] = [("zotero_key", zkey)]
    for name in ("title", "author", "year", "doi", "isbn", "url"):
        value = _brace_field(raw_entry, name)
        if value:
            fields.append((name, value))
    fields.append(("note", "; ".join(reasons)))

    lines = [f"@{entry_type}{{{citekey},"]
    for index, (name, value) in enumerate(fields):
        comma = "," if index + 1 < len(fields) else ""
        lines.append(f"  {name} = {{{value}}}{comma}")
    lines.append("}")
    return "\n".join(lines)


def render_missing_materials_bib(
    missing: Sequence[MissingMaterial],
    raw_bib: str,
    *,
    spec: ProjectSpec,
    library_version: int,
    generated_date: str,
    existing_text: str = "",
) -> tuple[str, dict[str, Any]]:
    """Render a deterministic diagnostic BibTeX snapshot."""
    existing = _existing_citekeys(existing_text)
    raw_entries = _raw_entries_by_zkey(raw_bib)
    expected_keys = {row.key for row in missing}
    absent = sorted(expected_keys - set(raw_entries))
    if absent:
        raise RuntimeError(
            "Zotero BibTeX export omitted selected parent key(s): " + ", ".join(absent)
        )

    used = {citekey for key, citekey in existing.items() if key in expected_keys}
    rendered: list[tuple[int, str, str]] = []
    counts = {"missing_abstract_only": 0, "missing_pdf_only": 0, "missing_both": 0}
    for row in missing:
        entry_type, raw_entry = raw_entries[row.key]
        citekey = existing.get(row.key)
        if citekey is None:
            citekey = _new_diagnostic_citekey(raw_entry, row.key, used)
        if row.reasons == ("missing_abstract",):
            counts["missing_abstract_only"] += 1
        elif row.reasons == ("missing_pdf",):
            counts["missing_pdf_only"] += 1
        else:
            counts["missing_both"] += 1
        group = 0 if "missing_abstract" in row.reasons else 1
        rendered.append(
            (
                group,
                citekey.casefold(),
                _render_entry(
                    entry_type=entry_type,
                    raw_entry=raw_entry,
                    zkey=row.key,
                    citekey=citekey,
                    reasons=row.reasons,
                ),
            )
        )

    rendered.sort(key=lambda item: (item[0], item[1]))
    total = len(missing)
    header = [
        DIAGNOSTIC_MARKER,
        (
            f"% Entries in Zotero group {spec.library_id} ({spec.label}) missing "
            "abstract and/or associated PDF attachment"
        ),
        (
            f"% Read-only snapshot of Zotero library version {library_version} on "
            f"{generated_date}; {total} entries "
            f"({counts['missing_abstract_only']} abstract only, "
            f"{counts['missing_pdf_only']} PDF only, {counts['missing_both']} both)"
        ),
    ]
    text = "\n".join(header) + "\n\n"
    if rendered:
        text += "\n\n".join(item[2] for item in rendered) + "\n"

    result = {"entries": total, **counts}
    if diagnostic_key_set(text) != expected_keys:
        raise RuntimeError("Rendered diagnostic key set does not match selected parents.")
    return text, result


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_target_ownership(text: str, spec: ProjectSpec) -> None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return
    if lines[0] != DIAGNOSTIC_MARKER:
        raise DiagnosticOwnershipError(
            f"Refusing to replace non-diagnostic file: first line is {lines[0]!r}."
        )
    identity = lines[1] if len(lines) > 1 else ""
    if f"group {spec.library_id}" not in identity or f"({spec.label})" not in identity:
        raise DiagnosticOwnershipError(
            "Refusing to replace diagnostic whose group identity does not match "
            f"{spec.library_id} ({spec.label})."
        )


def _backup_path(target: Path, *, version: int, stamp: str) -> Path:
    base = target.with_name(f"{target.name}.pre-refresh-v{version}-{stamp}.bak")
    if not base.exists():
        return base
    counter = 2
    while True:
        candidate = target.with_name(f"{target.name}.pre-refresh-v{version}-{stamp}-{counter}.bak")
        if not candidate.exists():
            return candidate
        counter += 1


def _atomic_replace_with_backup(
    target: Path,
    text: str,
    *,
    original: bytes | None,
    version: int,
    stamp: str,
) -> Path | None:
    if not target.parent.is_dir():
        raise FileNotFoundError(f"Diagnostic parent directory not found: {target.parent}")
    current = target.read_bytes() if target.exists() else None
    if current != original:
        raise DiagnosticFileChanged(f"{target} changed during diagnostic generation.")

    backup: Path | None = None
    if current is not None:
        backup = _backup_path(target, version=version, stamp=stamp)
        shutil.copy2(target, backup)

    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            temp_name = handle.name
        os.replace(temp_name, target)
        temp_name = None
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)
    return backup


def regenerate_missing_materials(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    expected_library_version: int | None,
    apply: bool,
    target: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch, render, and optionally replace one diagnostic bibliography."""
    if apply and expected_library_version is None:
        raise ValueError("--apply requires --expected-library-version.")
    output = target or spec.bib_path
    if output is None:
        raise ValueError(f"Project {spec.name!r} has no diagnostic output path.")

    original = output.read_bytes() if output.exists() else None
    existing_text = original.decode("utf-8") if original is not None else ""
    _check_target_ownership(existing_text, spec)

    start_version = int(client.get_library_version())
    if expected_library_version is not None and start_version != expected_library_version:
        raise LibraryVersionChanged(
            f"Expected Zotero library version {expected_library_version}, found {start_version}."
        )

    scope = resolve_collection_scope(client, spec)
    items, _item_arms = _fetch_collection_items(client, scope)
    missing = classify_missing_materials(items)
    selected_keys = sorted(row.key for row in missing)
    raw_bib = export_raw_bibtex(client, selected_keys)

    end_version = int(client.get_library_version())
    if end_version != start_version:
        raise LibraryVersionChanged(
            f"Zotero library changed during export: {start_version} -> {end_version}."
        )

    clock = now or datetime.now().astimezone()
    rendered, counts = render_missing_materials_bib(
        missing,
        raw_bib,
        spec=spec,
        library_version=start_version,
        generated_date=clock.date().isoformat(),
        existing_text=existing_text,
    )
    rendered_bytes = rendered.encode("utf-8")
    old_keys = diagnostic_key_set(existing_text)
    new_keys = diagnostic_key_set(rendered)

    backup: Path | None = None
    if apply:
        write_version = int(client.get_library_version())
        if write_version != start_version:
            raise LibraryVersionChanged(
                f"Zotero library changed before local write: {start_version} -> {write_version}."
            )
        backup = _atomic_replace_with_backup(
            output,
            rendered,
            original=original,
            version=start_version,
            stamp=clock.strftime("%Y%m%dT%H%M%S%z"),
        )
        written = output.read_bytes()
        if _sha256(written) != _sha256(rendered_bytes):
            raise RuntimeError("Written diagnostic hash does not match rendered candidate.")
        if diagnostic_key_set(written.decode("utf-8")) != new_keys:
            raise RuntimeError("Written diagnostic key set does not match selected parents.")

    return {
        "project": spec.name,
        "label": spec.label,
        "library_type": spec.library_type,
        "library_id": spec.library_id,
        "library_version": start_version,
        "target": str(output),
        "written": apply,
        "backup": str(backup) if backup else None,
        "sha256": _sha256(rendered_bytes),
        "key_set_sha256": _sha256("\n".join(sorted(new_keys)).encode("ascii")),
        "key_set_verified": diagnostic_key_set(rendered) == set(selected_keys),
        "old_entries": len(old_keys),
        "old_now_resolved": len(old_keys - new_keys),
        "newly_missing": len(new_keys - old_keys),
        **counts,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create a version-guarded missing-abstract/PDF diagnostic bibliography."
    )
    parser.add_argument("--project", required=True)
    parser.add_argument("--expected-library-version", type=int)
    parser.add_argument(
        "--apply", action="store_true", help="Replace only the local diagnostic file."
    )
    parser.add_argument("--target", type=Path, help="Override the registered diagnostic path.")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--timeout-connect", type=float)
    parser.add_argument("--timeout-read", type=float)
    parser.add_argument("--max-retries", type=int, default=1)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    load_env_files()
    spec = get_project(args.project)
    client = ZoteroAPIClient(
        library_type=spec.library_type,
        library_id=spec.library_id,
        timeout=args.timeout,
        timeout_connect=args.timeout_connect,
        timeout_read=args.timeout_read,
        max_retries=args.max_retries,
        show_progress=False,
    )
    result = regenerate_missing_materials(
        client,
        spec,
        expected_library_version=args.expected_library_version,
        apply=args.apply,
        target=args.target,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
