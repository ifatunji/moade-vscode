"""Read-only status roll-up for a registered project's `'lib` collection.

Surfaces bibliographic counts, PDF coverage, abstracts, DOI shape, and
item-type mix — the same report produced for `'life 'lib` in session and
invoked by the agent shortcut **`'status`** after the user confirms which
`'rp` `'lib` to target.
"""

from __future__ import annotations

from lib._bootstrap import ensure_meta_paths

ensure_meta_paths()

from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any, Optional

from zotero.api import ZoteroAPIClient
from zotero.attachments import (
    PDF_ATTACHMENT_DETAIL_CATEGORIES,
    attachment_data,
    classify_pdf_attachment_detail,
)
from zotero.projects import ProjectSpec

from lib.audit import audit_collection
from lib.collection_scope import CollectionScope, resolve_collection_scope, scope_metadata


def _is_bare_doi(doi: str) -> bool:
    low = doi.strip().lower()
    if not low.startswith("10."):
        return False
    return "http" not in low and "doi.org" not in low


def _pct_int(n: int, denom: int) -> Optional[int]:
    """Integer percent of *n* / *denom*, or None when *denom* is zero."""
    if denom <= 0:
        return None
    return int(round(100.0 * n / denom))


def _pct_label(n: int, denom: int) -> str:
    """Render ``82%`` or ``—`` when the denominator is unavailable."""
    pct = _pct_int(n, denom)
    return f"{pct}%" if pct is not None else "—"


def _count_plain(n: int, *, bold: bool = True) -> str:
    """Render a count with no percentage."""
    return f"**{n}**" if bold else str(n)


def _count_with_pct(n: int, denom: int, *, bold: bool = True) -> str:
    """Render ``**213** (82%)`` (or plain count when bold is False)."""
    body = _count_plain(n, bold=bold)
    return f"{body} ({_pct_label(n, denom)})"


_PDF_PRIMARY_CATEGORY_ORDER = (
    "stored",
    "linked_file",
    "broken_linked_file",
    "unresolved_linked_file",
    "linked_url",
    "metadata_only_or_other",
    "none",
)
_STORED_PDF_CATEGORIES = frozenset({"stored_imported_file", "stored_imported_url"})


def _item_data(item: Mapping[str, Any]) -> Mapping[str, Any]:
    data = item.get("data")
    return data if isinstance(data, Mapping) else item


def _item_key(item: Mapping[str, Any]) -> str:
    data = _item_data(item)
    return str(data.get("key") or item.get("key") or "")


def _primary_pdf_category(categories: set[str]) -> str:
    """Collapse overlapping child categories to one parent-level audit label."""
    if categories & _STORED_PDF_CATEGORIES:
        return "stored"
    for category in _PDF_PRIMARY_CATEGORY_ORDER[1:-1]:
        if category in categories:
            return category
    return "none"


def _is_pdf_attachment(content_type: str, filename: str) -> bool:
    """Compatibility helper for callers that only have MIME/name metadata."""
    ct = (content_type or "").lower()
    fn = (filename or "").lower()
    return "pdf" in ct or fn.endswith(".pdf")


def _fetch_collection_items(
    client: ZoteroAPIClient,
    scope: CollectionScope,
    *,
    page_size: int = 100,
) -> tuple[list[dict[str, Any]], dict[str, tuple[str, ...]]]:
    """Page through a scope while retaining each item's selected-arm provenance."""
    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    arms_by_item: dict[str, set[str]] = {}
    for collection in scope.collection_keys:
        start = 0
        collection_arms = scope.arms_for_collection(collection)
        while True:
            batch = client.list_items(
                limit=page_size,
                start=start,
                collection=collection,
            )
            if not isinstance(batch, list):
                batch = []
            if not batch:
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                data = item.get("data") if isinstance(item.get("data"), dict) else {}
                key = str(item.get("key") or data.get("key") or "")
                if key:
                    arms_by_item.setdefault(key, set()).update(collection_arms)
                if key and key in seen_keys:
                    continue
                if key:
                    seen_keys.add(key)
                items.append(item)
            if len(batch) < page_size:
                break
            start += len(batch)
    return items, {
        key: tuple(sorted(arms)) for key, arms in arms_by_item.items()
    }


def _local_mirror_status(
    spec: ProjectSpec,
    *,
    live_bibliographic_keys: set[str],
    live_library_version: int | None,
) -> dict[str, Any]:
    """Compare a whole-library project's local parent keys to the live scope.

    A matching Zotero library version does not prove that every item has made it
    into the desktop database.  For a whole-library project, compare the actual
    parent-item key sets before relying on local coverage data or attempting a
    guarded repair.  Collection-scoped projects are deliberately reported as
    not checked: their local collection key must be resolved separately rather
    than guessed from a remote collection identifier.
    """
    if spec.has_collection_arms or spec.collection_key:
        return {
            "state": "not_checked",
            "reason": "collection-scoped local key comparison is not configured",
        }

    try:
        from zotero.db import ZoteroDB, find_zotero_db

        with ZoteroDB(find_zotero_db(None)) as zdb:
            libraries = zdb.list_libraries()
            if spec.library_type == "group":
                matches = [
                    row
                    for row in libraries
                    if int(row.get("groupID") or -1) == spec.library_id
                ]
            else:
                matches = [row for row in libraries if row.get("type") == "user"]
            if len(matches) != 1:
                return {
                    "state": "unavailable",
                    "reason": f"expected one local {spec.library_type} library match; found {len(matches)}",
                }
            library = matches[0]
            local_rows = zdb.list_parent_items(library_id=int(library["libraryID"]))
    except Exception as exc:  # noqa: BLE001 - status must remain read-only/reporting
        return {
            "state": "unavailable",
            "reason": f"local Zotero mirror could not be read: {type(exc).__name__}: {exc}",
        }

    local_keys = {str(row.get("key")) for row in local_rows if row.get("key")}
    live_only = sorted(live_bibliographic_keys - local_keys)
    local_only = sorted(local_keys - live_bibliographic_keys)
    local_version = int(library.get("version") or 0)
    versions_match = (
        live_library_version is not None and local_version == live_library_version
    )
    return {
        "state": "match" if not live_only and not local_only and versions_match else "mismatch",
        "local_library_id": int(library["libraryID"]),
        "local_version": local_version,
        "live_version": live_library_version,
        "versions_match": versions_match,
        "local_bibliographic": len(local_keys),
        "live_bibliographic": len(live_bibliographic_keys),
        "live_only_count": len(live_only),
        "local_only_count": len(local_only),
        # Keys rather than titles keep the diagnostic minimally disclosive and
        # make the discrepancy directly actionable in Zotero.
        "live_only_keys": live_only,
        "local_only_keys": local_only,
    }


def collect_status(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    include_audit: bool = True,
    arm: str | None = None,
) -> dict[str, Any]:
    """Build a structured `'lib` status report for *spec*.

    Args:
        client: Authenticated Zotero API client (library type/id must match *spec*).
        spec: Registered project spec (`life`, `white`, `distinct`, …).
        include_audit: When True, nest ``lib-audit`` summary counts.
        arm: Selected named arm, or ``both`` for an explicit union.

    Returns:
        JSON-serializable status dict.
    """
    scope = resolve_collection_scope(client, spec, arm=arm)
    items, item_arms = _fetch_collection_items(client, scope)
    skip = {"attachment", "note", "annotation"}
    bib: list[dict[str, Any]] = []
    atts: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    for it in items:
        data = it.get("data") or {}
        item_type = data.get("itemType")
        if item_type == "attachment":
            atts.append(it)
        elif item_type == "note":
            notes.append(it)
        elif item_type not in skip:
            bib.append(it)

    attachment_counts_by_category: Counter[str] = Counter()
    parent_keys_by_category: dict[str, set[str]] = {
        category: set() for category in PDF_ATTACHMENT_DETAIL_CATEGORIES
    }
    attachment_keys_by_parent: dict[str, dict[str, list[str]]] = defaultdict(
        lambda: defaultdict(list)
    )
    legacy_pdf_parent_keys: set[str] = set()
    for it in atts:
        data = attachment_data(it)
        parent = str(data.get("parentItem") or "")
        legacy_filename = str(data.get("filename") or data.get("title") or "")
        if parent and _is_pdf_attachment(
            str(data.get("contentType") or ""), legacy_filename
        ):
            legacy_pdf_parent_keys.add(parent)
        category = classify_pdf_attachment_detail(it)
        if category == "non_pdf":
            continue
        attachment_counts_by_category[category] += 1
        if not parent:
            continue
        parent_keys_by_category[category].add(parent)
        attachment_key = _item_key(it)
        if attachment_key:
            attachment_keys_by_parent[parent][category].append(attachment_key)

    bib_keys = {_item_key(it) for it in bib}
    bib_keys.discard("")
    active_atts: list[dict[str, Any]] = []
    standalone_atts: list[dict[str, Any]] = []
    non_bib_parent_atts: list[dict[str, Any]] = []
    for it in atts:
        parent = str((_item_data(it).get("parentItem")) or "")
        if not parent:
            standalone_atts.append(it)
        elif parent in bib_keys:
            active_atts.append(it)
        else:
            non_bib_parent_atts.append(it)

    active_notes: list[dict[str, Any]] = []
    standalone_notes: list[dict[str, Any]] = []
    non_bib_parent_notes: list[dict[str, Any]] = []
    for it in notes:
        parent = str((_item_data(it).get("parentItem")) or "")
        if not parent:
            standalone_notes.append(it)
        elif parent in bib_keys:
            active_notes.append(it)
        else:
            non_bib_parent_notes.append(it)

    any_pdf_parents = set().union(*parent_keys_by_category.values())
    stored_pdf_parents = set().union(
        *(parent_keys_by_category[category] for category in _STORED_PDF_CATEGORIES)
    )
    # Preserve the historical top-level algorithm exactly: ``with_pdf`` uses
    # MIME plus filename/title evidence. The richer taxonomy may also recognize
    # path-only PDF evidence, but it does not silently redefine old consumers.
    with_pdf = bib_keys & legacy_pdf_parent_keys
    missing_pdf_keys = bib_keys - legacy_pdf_parent_keys
    taxonomy_pdf_parents = bib_keys & any_pdf_parents
    taxonomy_missing_pdf_keys = bib_keys - any_pdf_parents

    selected_collection_keys = {
        str(key) for key in scope.collection_keys if isinstance(key, str) and key
    }
    selected_root_keys = {
        str(key)
        for key in scope.root_collection_keys
        if isinstance(key, str) and key
    }
    parent_category_keys = {
        category: sorted(keys & bib_keys)
        for category, keys in parent_keys_by_category.items()
    }
    all_linked_file_parents = set().union(
        parent_keys_by_category["linked_file"],
        parent_keys_by_category["broken_linked_file"],
        parent_keys_by_category["unresolved_linked_file"],
    )
    parent_category_keys["stored"] = sorted(stored_pdf_parents & bib_keys)
    parent_category_keys["linked_file_all"] = sorted(
        all_linked_file_parents & bib_keys
    )
    parent_category_keys["any_pdf_typed"] = sorted(taxonomy_pdf_parents)
    parent_category_keys["no_pdf_typed_child"] = sorted(
        taxonomy_missing_pdf_keys
    )
    parent_category_keys["legacy_with_pdf"] = sorted(with_pdf)
    parent_category_keys["legacy_missing_pdf"] = sorted(missing_pdf_keys)

    primary_parent_keys: dict[str, list[str]] = {
        category: [] for category in _PDF_PRIMARY_CATEGORY_ORDER
    }
    bibliographic_details: list[dict[str, Any]] = []
    for it in sorted(bib, key=_item_key):
        key = _item_key(it)
        if not key:
            continue
        data = _item_data(it)
        categories = [
            category
            for category in PDF_ATTACHMENT_DETAIL_CATEGORIES
            if key in parent_keys_by_category[category]
        ]
        primary_category = _primary_pdf_category(set(categories))
        primary_parent_keys[primary_category].append(key)
        collection_keys = sorted(
            {
                str(collection_key)
                for collection_key in (data.get("collections") or [])
                if collection_key
            }
        )
        per_category_attachment_keys = {
            category: sorted(attachment_keys_by_parent[key].get(category, []))
            for category in categories
        }
        bibliographic_details.append(
            {
                "key": key,
                "item_type": str(data.get("itemType") or ""),
                "title": str(data.get("title") or ""),
                "collection_keys": collection_keys,
                "scope_collection_keys": sorted(
                    selected_collection_keys.intersection(collection_keys)
                ),
                "root_collection_keys": sorted(
                    selected_root_keys.intersection(collection_keys)
                ),
                "arms": list(item_arms.get(key, ())),
                "pdf": {
                    "primary_category": primary_category,
                    "categories": categories,
                    "attachment_keys_by_category": per_category_attachment_keys,
                },
            }
        )

    pdf_coverage = {
        "schema_version": 1,
        "legacy_with_pdf_semantics": (
            "any PDF-typed child by MIME or filename/title evidence"
        ),
        "stored_pdf_semantics": (
            "linkMode imported_file/imported_url; does not establish byte "
            "accessibility, parseability, or content validity"
        ),
        "linked_file_device_state_semantics": (
            "available/broken only for concrete absolute local paths; "
            "relative or Zotero-base-relative paths are unresolved"
        ),
        "category_counts_may_overlap_by_parent": True,
        "attachment_counts_by_category": {
            category: int(attachment_counts_by_category.get(category, 0))
            for category in PDF_ATTACHMENT_DETAIL_CATEGORIES
        },
        "parent_counts_by_category": {
            category: len(keys) for category, keys in parent_category_keys.items()
        },
        "parent_keys_by_category": parent_category_keys,
        "primary_parent_counts": {
            category: len(keys) for category, keys in primary_parent_keys.items()
        },
        "primary_parent_keys": primary_parent_keys,
    }

    n_abs = n_empty = n_doi = n_bare = n_nonbare = 0
    nonbare_samples: list[dict[str, str]] = []
    missing_pdf_samples: list[dict[str, str]] = []
    for it in bib:
        data = _item_data(it)
        key = _item_key(it)
        title = (data.get("title") or "")[:70]
        if (data.get("abstractNote") or "").strip():
            n_abs += 1
        else:
            n_empty += 1
        doi = (data.get("DOI") or "").strip()
        if doi:
            n_doi += 1
            if _is_bare_doi(doi):
                n_bare += 1
            else:
                n_nonbare += 1
                if len(nonbare_samples) < 8:
                    nonbare_samples.append(
                        {"key": key, "doi": doi[:90], "title": title}
                    )
        if key in missing_pdf_keys and len(missing_pdf_samples) < 10:
            missing_pdf_samples.append({"key": key, "title": title})

    types = Counter((it.get("data") or {}).get("itemType") for it in bib)

    root_keys = [key for key in scope.root_collection_keys if key]
    collection_key = root_keys[0] if len(root_keys) == 1 else None
    collection_name: Optional[str] = None
    if collection_key:
        try:
            meta = client.get_collection(collection_key)
            if isinstance(meta, dict):
                collection_name = (meta.get("data") or meta).get("name")
        except Exception:
            collection_name = None

    arm_membership: dict[str, int] = {}
    overlap_bibliographic = 0
    if spec.has_collection_arms:
        arm_membership = {item.name: 0 for item in scope.arms}
        for item in bib:
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            key = str(item.get("key") or data.get("key") or "")
            memberships = item_arms.get(key, ())
            if len(memberships) > 1:
                overlap_bibliographic += 1
            for name in memberships:
                if name in arm_membership:
                    arm_membership[name] += 1

    n_bib = len(bib)
    n_atts = len(active_atts)
    n_notes = len(active_notes)
    n_raw = len(items)
    n_with_pdf = len(with_pdf)
    n_missing_pdf = len(missing_pdf_keys)

    report: dict[str, Any] = {
        "project": spec.name,
        "label": spec.label,
        "library_type": spec.library_type,
        "library_id": spec.library_id,
        "collection_key": collection_key,
        "collection_name": collection_name,
        "collection_scope": scope_metadata(scope),
        "raw_items_fetched": n_raw,
        "bibliographic": n_bib,
        "child_attachments": n_atts,
        "child_notes": n_notes,
        "raw_attachments_fetched": len(atts),
        "raw_notes_fetched": len(notes),
        "standalone_attachments": len(standalone_atts),
        "standalone_notes": len(standalone_notes),
        "non_bib_parent_attachments": len(non_bib_parent_atts),
        "non_bib_parent_notes": len(non_bib_parent_notes),
        "with_pdf": n_with_pdf,
        "missing_pdf": n_missing_pdf,
        "with_pdf_typed_child": n_with_pdf,
        "without_pdf_typed_child": n_missing_pdf,
        "with_stored_pdf": len(stored_pdf_parents & bib_keys),
        "with_linked_file_pdf": len(all_linked_file_parents & bib_keys),
        "with_available_linked_file_pdf": len(
            parent_keys_by_category["linked_file"] & bib_keys
        ),
        "with_broken_linked_file_pdf": len(
            parent_keys_by_category["broken_linked_file"] & bib_keys
        ),
        "with_unresolved_linked_file_pdf": len(
            parent_keys_by_category["unresolved_linked_file"] & bib_keys
        ),
        "with_linked_url_pdf": len(
            parent_keys_by_category["linked_url"] & bib_keys
        ),
        "with_metadata_only_or_other_pdf": len(
            parent_keys_by_category["metadata_only_or_other"] & bib_keys
        ),
        "with_abstract": n_abs,
        "empty_abstract": n_empty,
        "with_doi": n_doi,
        "bare_doi": n_bare,
        "non_bare_doi": n_nonbare,
        # Integer percents only for *completion* metrics (None when denom
        # is 0). No pct for bibliographic total, gaps, types, listing
        # children, or audit findings — those stay count-only.
        "pct": {
            "with_pdf": _pct_int(n_with_pdf, n_bib),
            "with_abstract": _pct_int(n_abs, n_bib),
            "with_doi": _pct_int(n_doi, n_bib),
            "bare_doi": _pct_int(n_bare, n_doi),
        },
        "item_types": dict(types.most_common()),
        "bibliographic_keys": sorted(bib_keys),
        "bibliographic_details": bibliographic_details,
        "pdf_coverage": pdf_coverage,
        "non_bare_doi_samples": nonbare_samples,
        "missing_pdf_samples": missing_pdf_samples,
    }
    if spec.has_collection_arms:
        report["arm_membership"] = {
            "bibliographic_by_arm": arm_membership,
            "overlap_bibliographic": overlap_bibliographic,
        }

    try:
        live_library_version: int | None = client.get_library_version()
    except Exception:  # A coverage report can still be useful if this fails.
        live_library_version = None
    report["local_mirror"] = _local_mirror_status(
        spec,
        live_bibliographic_keys=bib_keys,
        live_library_version=live_library_version,
    )

    if include_audit:
        audit = audit_collection(client, spec, arm=arm, scope=scope, items=bib)
        kinds = audit.get("counts_by_kind") or {}
        report["lib_audit"] = {
            "total": audit.get("total"),
            "with_findings": audit.get("with_findings"),
            "counts_by_kind": kinds,
        }

    return report


def status_to_markdown(report: dict[str, Any]) -> str:
    """Render *report* as a concise markdown status table + follow-ups.

    Percentages appear only on completion rows: with PDF / abstract /
    DOI (vs bibliographic) and bare DOI (vs items-with-DOI). The
    bibliographic total and gap / mix / audit rows are count-only.

    The agent ``'status`` procedure appends an ``'rr`` workflow table
    after this markdown; the CLI itself does not emit workflows.
    """
    project = report.get("project")
    label = report.get("label")
    scope = report.get("collection_scope") or {}
    coll = report.get("collection_key")
    if not coll:
        coll = "(multiple collections)" if scope.get("is_split_library") else "(whole library)"
    coll_name = report.get("collection_name")
    selector = scope.get("selector")
    lib_alias = f"'lib.{selector}" if selector in {"r", "c"} else "'lib"
    header = f"**`'{project} {lib_alias}` status**"
    if coll_name:
        header += f" (`{coll}` — {coll_name})"
    else:
        header += f" (`{coll}`)"
    if label:
        header += f" · {label}"

    bib = int(report.get("bibliographic") or 0)
    with_doi = int(report.get("with_doi") or 0)

    lines = [
        header,
        "",
        "| Metric | Count |",
        "|---|---|",
        f"| Bibliographic items | {_count_plain(bib)} |",
        f"| With PDF-typed child | {_count_with_pct(int(report.get('with_pdf') or 0), bib)} |",
        f"| Without PDF-typed child | {_count_plain(int(report.get('missing_pdf') or 0))} |",
        f"| With abstract | {_count_with_pct(int(report.get('with_abstract') or 0), bib)} |",
        f"| Empty abstract | {_count_plain(int(report.get('empty_abstract') or 0))} |",
        f"| With DOI | {_count_with_pct(with_doi, bib)} |",
        f"| Bare DOI (`10.…`) | {_count_with_pct(int(report.get('bare_doi') or 0), with_doi)} |",
        f"| Non-bare DOI | {_count_plain(int(report.get('non_bare_doi') or 0))} |",
        "",
    ]

    selected_scope_arms = scope.get("arms") or []
    if selected_scope_arms and scope.get("is_split_library"):
        collection_count = len(scope.get("collection_keys") or [])
        arm_names = ", ".join(
            str(row.get("name"))
            for row in selected_scope_arms
            if isinstance(row, dict) and row.get("name")
        )
        if arm_names:
            lines.append(
                f"Scope: arm {selector or 'both'} ({arm_names}); "
                f"{collection_count} collection(s) after recursive resolution."
            )
            lines.append("")

    types = report.get("item_types") or {}
    if types:
        type_bits = " · ".join(f"{n} {t}" for t, n in types.items())
        lines.append(f"Types: {type_bits}.")
        lines.append(
            f"Also {report.get('child_attachments', 0)} child attachments and "
            f"{report.get('child_notes', 0)} notes in the collection listing."
        )
        s_att = int(report.get("standalone_attachments") or 0)
        s_note = int(report.get("standalone_notes") or 0)
        o_att = int(report.get("non_bib_parent_attachments") or 0)
        o_note = int(report.get("non_bib_parent_notes") or 0)
        if s_att or s_note or o_att or o_note:
            lines.append(
                f"Unattached/orphan listing items: {s_att} standalone attachment(s), "
                f"{s_note} standalone note(s), {o_att} attachment(s) and "
                f"{o_note} note(s) under trashed or non-bibliographic parents."
            )
        lines.append("")

    pdf_coverage = report.get("pdf_coverage") or {}
    parent_pdf_counts = pdf_coverage.get("parent_counts_by_category") or {}
    if parent_pdf_counts:
        stored = int(parent_pdf_counts.get("stored") or 0)
        stored_file = int(parent_pdf_counts.get("stored_imported_file") or 0)
        stored_url = int(parent_pdf_counts.get("stored_imported_url") or 0)
        linked_file = int(parent_pdf_counts.get("linked_file") or 0)
        broken_linked = int(parent_pdf_counts.get("broken_linked_file") or 0)
        unresolved_linked = int(
            parent_pdf_counts.get("unresolved_linked_file") or 0
        )
        linked_url = int(parent_pdf_counts.get("linked_url") or 0)
        other = int(parent_pdf_counts.get("metadata_only_or_other") or 0)
        lines.append(
            "PDF taxonomy (parent counts may overlap; legacy `with_pdf` retains "
            "MIME/filename/title PDF-typed-child semantics): "
            f"stored {stored} ({stored_file} `imported_file`, "
            f"{stored_url} `imported_url`) · linked file {linked_file} available, "
            f"{broken_linked} broken, {unresolved_linked} unresolved on this device · "
            f"linked URL {linked_url} · metadata-only/other {other}. "
            "Storage/link mode does not verify readable or correct bytes."
        )
        lines.append("")

    arm_membership = report.get("arm_membership") or {}
    by_arm = arm_membership.get("bibliographic_by_arm") or {}
    if by_arm:
        arm_bits = " · ".join(f"{name}: {count}" for name, count in by_arm.items())
        overlap = int(arm_membership.get("overlap_bibliographic") or 0)
        lines.append(f"Bibliographic membership by arm: {arm_bits}; overlap: {overlap}.")
        lines.append("")

    if "lib_audit" in report:
        audit = report.get("lib_audit") or {}
        kinds = audit.get("counts_by_kind") or {}
        audit_arm = f" --arm {selector}" if selector in {"r", "c"} else ""
        if kinds:
            kind_bits = ", ".join(f"`{k}` × {v}" for k, v in sorted(kinds.items()))
            lines.append(
                f"**`lib-audit --project {project}{audit_arm}`:** {kind_bits} "
                f"(items with findings: {audit.get('with_findings', 0)} / "
                f"{audit.get('total', '?')})."
            )
        else:
            lines.append(
                f"**`lib-audit --project {project}{audit_arm}`:** no findings "
                f"(total {audit.get('total', '?')})."
            )
        lines.append("")

    mirror = report.get("local_mirror") or {}
    mirror_state = mirror.get("state")
    if mirror_state == "match":
        lines.append(
            "**Local Zotero mirror:** exact item-set and version match "
            f"({mirror.get('local_bibliographic')} bibliographic items)."
        )
        lines.append("")
    elif mirror_state == "mismatch":
        live_only = int(mirror.get("live_only_count") or 0)
        local_only = int(mirror.get("local_only_count") or 0)
        versions_match = mirror.get("versions_match")
        if live_only == 0 and local_only == 0 and versions_match is False:
            count = mirror.get("local_bibliographic", mirror.get("live_bibliographic", "?"))
            lines.append(
                "**Local Zotero mirror:** item sets match "
                f"({count} bibliographic items), but library versions differ "
                f"(local {mirror.get('local_version')}, live {mirror.get('live_version')}). "
                "Do not use local coverage data for repairs until Zotero sync is reconciled."
            )
        else:
            lines.append(
                "**Local Zotero mirror:** mismatch — "
                f"{live_only} live-only and "
                f"{local_only} local-only bibliographic item(s); "
                "do not use local coverage data for repairs until Zotero sync is reconciled."
            )
        lines.append("")
    elif mirror_state:
        lines.append(
            f"**Local Zotero mirror:** {mirror_state.replace('_', ' ')} "
            f"({mirror.get('reason', 'no detail')})."
        )
        lines.append("")

    samples = report.get("non_bare_doi_samples") or []
    if samples:
        lines.append("Non-bare DOI samples:")
        for s in samples[:5]:
            lines.append(f"  `{s.get('key')}`: `{s.get('doi')}`")
        lines.append("")

    miss = report.get("missing_pdf_samples") or []
    if miss:
        lines.append("Missing PDF samples:")
        for s in miss[:5]:
            lines.append(f"  `{s.get('key')}`: {s.get('title')}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
