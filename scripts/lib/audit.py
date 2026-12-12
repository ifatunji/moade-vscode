"""Read-only metadata quality audit for registered Zotero project collections."""

from __future__ import annotations

from lib._bootstrap import ensure_meta_paths

ensure_meta_paths()

import re
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from zotero.api import ZoteroAPIClient
from zotero.projects import ProjectSpec
from zotero.util import extract_item_data

from lib.collection_scope import CollectionScope, resolve_collection_scope, scope_metadata
from lib.export_refs import fetch_top_level_items
from lib.identifiers import to_bare_doi

_YEAR_RE = re.compile(r"(?<!\d)(15|16|17|18|19|20)\d{2}(?!\d)")
_BARE_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.I)
_DOI_PREFIX_RE = re.compile(
    r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)",
    re.I,
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ENDNOTE_FUSED_RE = re.compile(r"AU\s+-", re.I)


def _creator_text(creator: Mapping[str, Any]) -> str:
    parts = [
        creator.get("firstName") or "",
        creator.get("lastName") or "",
        creator.get("name") or "",
    ]
    return " ".join(p for p in parts if p).strip()


def _malformed_creator_kinds(creator: Mapping[str, Any]) -> list[str]:
    text = _creator_text(creator)
    kinds: list[str] = []
    if not text:
        return kinds
    if _CONTROL_CHAR_RE.search(text):
        kinds.append("malformed_creator_control_char")
    if "\u2028" in text:
        kinds.append("malformed_creator_u2028")
    if _ENDNOTE_FUSED_RE.search(text):
        kinds.append("malformed_creator_endnote_fused")
    return kinds


def _has_year(date: str | None) -> bool:
    return bool(_YEAR_RE.search(date or ""))


def _doi_value(data: Mapping[str, Any]) -> str:
    return str(data.get("DOI") or "").strip()


def _url_value(data: Mapping[str, Any]) -> str:
    return str(data.get("url") or "").strip()


def audit_item(data: Mapping[str, Any]) -> list[str]:
    """Return finding kind strings for one parent item's metadata."""
    kinds: list[str] = []
    for creator in data.get("creators") or []:
        if isinstance(creator, dict):
            kinds.extend(_malformed_creator_kinds(creator))
    if not _has_year(str(data.get("date") or "")):
        kinds.append("missing_year")
    doi = _doi_value(data)
    url = _url_value(data)
    combined = f"{doi} {url}".lower()
    if "ezproxy" in combined:
        kinds.append("ezproxy_leak")
    if doi:
        bare = to_bare_doi(doi)
        # Non-bare = resolver/prefix form, invalid shape, or fused junk after a
        # valid DOI head (e.g. ``10.7326/m23-1588 %m 38145569``).
        if (
            _DOI_PREFIX_RE.match(doi)
            or not bare
            or not _BARE_DOI_RE.match(bare)
            or bare != doi
        ):
            kinds.append("non_bare_doi")
    if "https://doi.org/https://" in url.lower():
        kinds.append("doubled_doi_url")
    return kinds


def should_fail_audit(
    report: Mapping[str, Any],
    fail_on: list[str] | tuple[str, ...] | None,
) -> bool:
    """Return True when *report* should fail a ``--fail-on`` guard.

    ``fail_on`` entries are finding kind names. The special value ``any``
    (case-insensitive) fails when any finding is present.
    """
    if not fail_on:
        return False
    counts = report.get("counts_by_kind") or {}
    wanted = {str(k).strip() for k in fail_on if str(k).strip()}
    if not wanted:
        return False
    if any(k.casefold() == "any" for k in wanted):
        return int(report.get("with_findings") or 0) > 0 or bool(counts)
    return any(counts.get(k, 0) > 0 for k in wanted)


def audit_collection(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    exclude_types: Optional[set[str]] = None,
    arm: str | None = None,
    scope: CollectionScope | None = None,
    items: Optional[Iterable[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Audit parent items in a resolved project/arm scope for metadata issues.

    Returns:
        Dict with ``total``, ``with_findings``, ``counts_by_kind``, and ``findings``.
    """
    resolved_scope = scope or resolve_collection_scope(client, spec, arm=arm)
    item_list = (
        list(items)
        if items is not None
        else fetch_top_level_items(
            client,
            spec,
            exclude_types=exclude_types,
            arm=arm,
            scope=resolved_scope,
        )
    )
    findings: list[dict[str, Any]] = []
    counts: dict[str, int] = {}

    for item in item_list:
        data = extract_item_data(item)
        if not isinstance(data, dict):
            continue
        key = data.get("key") or ""
        title = str(data.get("title") or "")
        kinds = audit_item(data)
        if not kinds:
            continue
        for kind in kinds:
            counts[kind] = counts.get(kind, 0) + 1
        findings.append(
            {
                "key": key,
                "title": title,
                "kinds": kinds,
                "detail": "; ".join(kinds),
            }
        )

    return {
        "project": spec.name,
        "label": spec.label,
        "collection_scope": scope_metadata(resolved_scope),
        "total": len(item_list),
        "with_findings": len(findings),
        "counts_by_kind": counts,
        "findings": findings,
    }


def audit_to_markdown(report: Mapping[str, Any]) -> str:
    """Render a short human-readable summary of an audit report."""
    lines = [
        f"# Zotero lib audit: {report.get('label', report.get('project', ''))}",
        "",
        f"- Items scanned: {report.get('total', 0)}",
        f"- Items with findings: {report.get('with_findings', 0)}",
        "",
    ]
    scope = report.get("collection_scope") or {}
    if scope.get("is_split_library"):
        arms = ", ".join(
            str(row.get("name"))
            for row in scope.get("arms") or []
            if isinstance(row, Mapping) and row.get("name")
        )
        if arms:
            lines.insert(2, f"- Scope: `{scope.get('selector', 'both')}` ({arms})")
    counts = report.get("counts_by_kind") or {}
    if counts:
        lines.append("## Counts by kind")
        lines.append("")
        for kind in sorted(counts):
            lines.append(f"- {kind}: {counts[kind]}")
        lines.append("")
    findings = report.get("findings") or []
    if findings:
        lines.append("## Sample findings (first 20)")
        lines.append("")
        for row in findings[:20]:
            key = row.get("key", "")
            title = (row.get("title") or "")[:80]
            kinds = ", ".join(row.get("kinds") or [])
            lines.append(f"- `{key}` {title!r} — {kinds}")
        lines.append("")
    return "\n".join(lines)
