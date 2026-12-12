"""Deterministic bodies for marked citation notes.

The canonical ``'cite`` workflow writes one singular **Citation Index** child
note per selected ``'lib`` reference.  Its source-labelled evidence comes from
Google Scholar, Web of Science through UW--Madison Libraries, and Inciteful.
The legacy **Citation Counts** formatter remains below for compatibility with
previously generated notes and the retired ``cite_counts_notes`` runner.

Composing and re-reading note bodies is provider-neutral and deterministic, so
it lives here.  Fetching evidence belongs to the ``'gs``, ``'wisc``/``'wos``,
and Inciteful clients; attaching a note belongs to ``'zot``.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

#: Canonical marker for the singular, three-source ``'cite`` note.
CITATION_INDEX_MARKER = "<!-- moade-citation-index:v2 -->"
CITATION_INDEX_TITLE = "Citation Index"

#: Older first-party and one-time migration markers which remain owned by the
#: workflow.  Keeping these explicit permits a guarded in-place revision
#: without claiming a similarly titled user-authored note.
LEGACY_CITATION_INDEX_MARKERS = (
    "<!-- moade-citation-indexes:v1 -->",
    "<!-- moade-citation-indexes-wos-gs:v1 -->",
    "<!-- moade-cite-counts:v1 -->",
)
CITATION_INDEX_MARKERS = (CITATION_INDEX_MARKER, *LEGACY_CITATION_INDEX_MARKERS)

#: Identifies a note this system owns, so it is revised rather than duplicated.
CITE_COUNTS_MARKER = "<!-- moade-cite-counts:v1 -->"

_MISSING = "—"
_BLANK_TOKENS = frozenset({"—", "–", "-", "n/a", "N/A", "none", "None"})

_COUNT_LI_RE = re.compile(
    r"(?is)<li>\s*Google Scholar:\s*([^<]*?)\s*</li>.*?"
    r"<li>\s*Web of Science:\s*([^<]*?)\s*</li>"
)
_GS_STATUS_RE = re.compile(r"(?i)GS status:\s*([^<\n]+)")
_WOS_STATUS_RE = re.compile(r"(?i)WoS status:\s*([^<\n]+)")
_WOS_UT_RE = re.compile(r"(?i)WoS UT:\s*([^<\n]+)")
_SCHOLAR_URL_RE = re.compile(r"(?i)Scholar:\s*(https?://[^<\s]+)")
_LEGACY_HEADING_RE = re.compile(r"<b>\s*Citation Counts\s*</b>", re.IGNORECASE)
_CITATION_INDEX_COUNT_RE = re.compile(
    r"(?i)(Google Scholar|Web of Science|Inciteful) cited by:\s*([\d,]+|—)"
)
_CITATION_INDEX_RANK_RE = re.compile(
    r"(?i)Google Scholar citation rank:\s*(\d+)\s+of\s+(\d+)"
    r"(?:;\s*([\d.]+)th percentile)?"
)
_CITATION_INDEX_ESTIMATE_RE = re.compile(
    r"(?i)Relative-importance estimate:\s*([^\n]+)"
)
_HTTP_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def _integer(value: Any) -> int | None:
    """Return a non-negative integer without accepting booleans as counts."""
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _cell(value: Any) -> str:
    if value is None or value == "":
        return _MISSING
    if isinstance(value, int):
        return f"{value:,}"
    return html.escape(str(value))


def _link(url: Any, label: str) -> str:
    value = _text(url)
    if not value or not _HTTP_URL_RE.match(value):
        return _MISSING
    escaped = html.escape(value, quote=True)
    return f'<a href="{escaped}">{html.escape(label)}</a>'


def _rank_text(rank: Any, count: Any, percentile: Any) -> str:
    rank_i = _integer(rank)
    count_i = _integer(count)
    if rank_i is None or count_i is None:
        return _MISSING
    suffix = f"; {float(percentile):.1f}th percentile" if percentile is not None else ""
    return f"{rank_i:,} of {count_i:,}{suffix}"


def _plain_note_text(body: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", body or ""))


def is_citation_index_note_body(body: str | None) -> bool:
    """Return whether *body* carries a marker owned by Citation Index."""
    return bool(body) and any(marker in body for marker in CITATION_INDEX_MARKERS)


def format_citation_index_note(
    record: Mapping[str, Any],
    *,
    retrieved: str | None = None,
    scope_label: str = "selected library",
) -> str:
    """Render the singular, explicit, source-labelled Citation Index note.

    Counts remain separate by source: their corpora and update schedules
    differ, so this note deliberately never totals them into one number.
    """
    gs = record.get("gs") if isinstance(record.get("gs"), Mapping) else {}
    wos = record.get("wos") if isinstance(record.get("wos"), Mapping) else {}
    incite = record.get("inciteful") if isinstance(record.get("inciteful"), Mapping) else {}
    local = (
        record.get("local_importance")
        if isinstance(record.get("local_importance"), Mapping)
        else {}
    )
    stamp = retrieved or datetime.now().strftime("%Y-%m-%d %H:%M %Z")
    scope = _integer(local.get("library_total"))
    gs_scored = _integer(local.get("gs_scored_count"))
    rate_scored = _integer(local.get("age_adjusted_scored_count"))
    safe_scope_label = html.escape(_text(scope_label) or "selected library")
    lines = [
        CITATION_INDEX_MARKER,
        f"<p><b>{CITATION_INDEX_TITLE}</b></p>",
        f"<p><b>Scope.</b> Local ranks include only verified {safe_scope_label} "
        f"reference(s) ({_cell(scope)} total); external papers are never assigned "
        "a local score or included in a local-rank denominator.</p>",
        "<p><b>Google Scholar work-level measures</b></p>",
        "<ul>",
        f"<li>Google Scholar status: {_cell(gs.get('status') or 'not_attempted')}</li>",
        f"<li>Google Scholar detail: {_cell(gs.get('detail'))}</li>",
        f"<li>Google Scholar match: {_cell(gs.get('match'))}</li>",
        f"<li>Google Scholar identity: {_cell(gs.get('identity'))}</li>",
        f"<li>Google Scholar match score: {_cell(gs.get('match_score'))}</li>",
        f"<li>Google Scholar matched title: {_cell(gs.get('matched_title'))}</li>",
        f"<li>Google Scholar source DOI: {_cell(gs.get('doi'))}</li>",
        f"<li>Google Scholar retrieval transport: {_cell(gs.get('transport'))}</li>",
        f"<li>Google Scholar retrieved at: {_cell(gs.get('retrieved_at'))}</li>",
        f"<li>Google Scholar cited by: {_cell(_integer(gs.get('cited_by_count')))}</li>",
        f"<li>Google Scholar versions: {_cell(_integer(gs.get('versions_count')))}</li>",
        f"<li>Google Scholar cluster ID: {_cell(gs.get('cluster_id'))}</li>",
        f"<li>Scholar record: {_link(gs.get('scholar_url'), 'Open Scholar record')}</li>",
        f"<li>Scholar citing results: {_link(gs.get('cited_by_url'), 'Open citing results')}</li>",
        f"<li>Scholar related articles: {_link(gs.get('related_articles_url'), 'Open related articles')}</li>",
        f"<li>Scholar versions results: {_link(gs.get('versions_url'), 'Open versions')}</li>",
        "<li>Author h-index / i10-index: — (not name-matched; a verified Scholar profile ID is required)</li>",
        "</ul>",
        "<p><b>Web of Science through UW–Madison Libraries</b></p>",
        "<ul>",
        f"<li>Web of Science status: {_cell(wos.get('status') or 'not_attempted')}</li>",
        f"<li>Web of Science detail: {_cell(wos.get('detail'))}</li>",
        f"<li>Web of Science match: {_cell(wos.get('match'))}</li>",
        f"<li>Web of Science identity: {_cell(wos.get('identity'))}</li>",
        f"<li>Web of Science match score: {_cell(wos.get('match_score'))}</li>",
        f"<li>Web of Science matched title: {_cell(wos.get('matched_title'))}</li>",
        f"<li>Web of Science source DOI: {_cell(wos.get('doi'))}</li>",
        f"<li>Web of Science cited by: {_cell(_integer(wos.get('times_cited')))}</li>",
        f"<li>Web of Science UT: {_cell(wos.get('wos_ut'))}</li>",
        f"<li>Web of Science record: {_link(wos.get('wos_url'), 'Open Web of Science record')}</li>",
        "</ul>",
        f"<p><b>{safe_scope_label} relative importance estimate</b></p>",
        "<ul>",
        "<li>Google Scholar citation rank: "
        + _rank_text(
            local.get("citation_rank"), gs_scored, local.get("citation_percentile")
        )
        + " (among this note's selected scope with a verified Scholar count)</li>",
        "<li>Age-adjusted citation-rate rank: "
        + _rank_text(
            local.get("age_adjusted_rank"),
            rate_scored,
            local.get("age_adjusted_percentile"),
        )
        + " (among eligible references in this note's selected scope; publication-year adjusted)</li>",
        f"<li>Relative-importance estimate: {_cell(local.get('estimate'))}</li>",
        "</ul>",
        "<p><b>Field/topic context.</b> "
        + html.escape(_text(record.get("field_topic_context")) or _MISSING)
        + "</p>",
        "<p><b>Inciteful work-level measures</b></p>",
        "<ul>",
        f"<li>Inciteful status: {_cell(incite.get('status') or 'not_attempted')}</li>",
        f"<li>Inciteful detail: {_cell(incite.get('detail'))}</li>",
        f"<li>Inciteful match: {_cell(incite.get('match'))}</li>",
        f"<li>Inciteful identity: {_cell(incite.get('identity'))}</li>",
        f"<li>Inciteful match score: {_cell(incite.get('match_score'))}</li>",
        f"<li>Inciteful paper ID: {_cell(incite.get('paper_id'))}</li>",
        f"<li>Inciteful matched title: {_cell(incite.get('matched_title'))}</li>",
        f"<li>Inciteful source DOI: {_cell(incite.get('doi'))}</li>",
        f"<li>Inciteful published year: {_cell(_integer(incite.get('published_year')))}</li>",
        f"<li>Inciteful cited by: {_cell(_integer(incite.get('num_cited_by')))}</li>",
        f"<li>Inciteful citing: {_cell(_integer(incite.get('num_citing')))}</li>",
        "</ul>",
        "<p><i>Counts are source-specific contextual evidence and are not summed: "
        "Google Scholar, Web of Science, and Inciteful cover different corpora. "
        "The local estimate is a transparent citation signal, not a claim about "
        "quality or topic relevance.</i></p>",
        f"<p>Retrieved: {html.escape(stamp)}</p>",
    ]
    return "\n".join(lines)


def parse_citation_index_note(body: str | None) -> dict[str, Any]:
    """Parse reusable Citation Index numeric fields from an owned note."""
    parsed: dict[str, Any] = {
        "gs_cited_by": None,
        "gs_versions": None,
        "wos_cited_by": None,
        "inciteful_cited_by": None,
        "citation_rank": None,
        "citation_percentile": None,
        "estimate": None,
    }
    if not is_citation_index_note_body(body):
        return parsed
    text = _plain_note_text(body or "")
    source_keys = {
        "Google Scholar": "gs_cited_by",
        "Web of Science": "wos_cited_by",
        "Inciteful": "inciteful_cited_by",
    }
    for source, raw_count in _CITATION_INDEX_COUNT_RE.findall(text):
        key = source_keys.get(source)
        if key:
            parsed[key] = _integer(raw_count.replace(",", ""))
    versions = re.search(r"(?i)Google Scholar versions:\s*([\d,]+|—)", text)
    if versions:
        parsed["gs_versions"] = _integer(versions.group(1).replace(",", ""))
    rank = _CITATION_INDEX_RANK_RE.search(text)
    if rank:
        parsed["citation_rank"] = _integer(rank.group(1))
        parsed["citation_percentile"] = float(rank.group(3)) if rank.group(3) else None
    estimate = _CITATION_INDEX_ESTIMATE_RE.search(text)
    if estimate:
        parsed["estimate"] = estimate.group(1).strip()
    return parsed


def find_citation_index_notes(
    notes: Iterable[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Return every workflow-owned Citation Index note in marker priority.

    The plural form intentionally exposes an ownership conflict rather than
    silently choosing one sibling. A current singular note appears before a
    recognized legacy note, which keeps the historical preference used by the
    singular compatibility helper below. A malformed item carrying two known
    markers is returned only once.
    """
    materialized = list(notes)
    found: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for marker in CITATION_INDEX_MARKERS:
        for note in materialized:
            if marker not in note_body(note):
                continue
            raw_data = note.get("data") if isinstance(note.get("data"), Mapping) else note
            key = _text(raw_data.get("key")) if isinstance(raw_data, Mapping) else ""
            identity = f"key:{key}" if key else f"object:{id(note)}"
            if identity not in seen:
                found.append(note)
                seen.add(identity)
    return found


def find_citation_index_note(
    notes: Iterable[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Find one workflow-owned Citation Index note without claiming user notes.

    This compatibility helper preserves current-marker-first behavior. Callers
    enforcing the singular-note contract should use
    :func:`find_citation_index_notes` and reject more than one result.
    """
    found = find_citation_index_notes(notes)
    return found[0] if found else None


def parse_count_token(raw: str | None) -> int | None:
    """Return a count parsed from a note cell, or ``None`` when unrecorded."""
    token = html.unescape((raw or "").strip())
    if not token or token in _BLANK_TOKENS:
        return None
    token = token.replace(",", "")
    return int(token) if re.fullmatch(r"\d+", token) else None


def format_cite_counts_note(
    *,
    google_scholar: int | None,
    web_of_science: int | None,
    stamp: str | None = None,
    gs_detail: str | None = None,
    wos_detail: str | None = None,
    wos_ut: str | None = None,
    scholar_url: str | None = None,
) -> str:
    """Build the Citation Counts note body, ending with a date-time stamp."""
    when = stamp or datetime.now().strftime("%Y-%m-%d %H:%M")

    def cell(value: int | None) -> str:
        return _MISSING if value is None else html.escape(str(value))

    lines = [
        CITE_COUNTS_MARKER,
        "<p><b>Citation Counts</b></p>",
        "<ul>",
        f"<li>Google Scholar: {cell(google_scholar)}</li>",
        f"<li>Web of Science: {cell(web_of_science)}</li>",
        "</ul>",
    ]
    extras = [
        label
        for label in (
            f"GS status: {html.escape(gs_detail)}" if gs_detail else "",
            f"WoS status: {html.escape(wos_detail)}" if wos_detail else "",
            f"WoS UT: {html.escape(wos_ut)}" if wos_ut else "",
            f"Scholar: {html.escape(scholar_url)}" if scholar_url else "",
        )
        if label
    ]
    if extras:
        lines.append("<p>" + "<br/>".join(extras) + "</p>")
    lines.append(f"<p>Retrieved: {html.escape(when)}</p>")
    return "\n".join(lines)


def parse_cite_counts_note(body: str | None) -> dict[str, Any]:
    """Recover the counts and status fields previously written to a note."""
    parsed: dict[str, Any] = {
        "gs": None,
        "wos": None,
        "gs_status": None,
        "wos_status": None,
        "wos_ut": None,
        "scholar_url": None,
    }
    if not body:
        return parsed

    counts = _COUNT_LI_RE.search(body)
    if counts:
        parsed["gs"] = parse_count_token(counts.group(1))
        parsed["wos"] = parse_count_token(counts.group(2))

    for key, pattern in (
        ("gs_status", _GS_STATUS_RE),
        ("wos_status", _WOS_STATUS_RE),
        ("wos_ut", _WOS_UT_RE),
        ("scholar_url", _SCHOLAR_URL_RE),
    ):
        found = pattern.search(body)
        if found:
            parsed[key] = found.group(1).strip()

    # A recorded count with no explicit status was a successful read.
    if parsed["gs"] is not None and not parsed["gs_status"]:
        parsed["gs_status"] = "ok"
    if parsed["wos"] is not None and not parsed["wos_status"]:
        parsed["wos_status"] = "ok"
    return parsed


def note_body(note: Mapping[str, Any]) -> str:
    """Return a note's HTML body from either a wrapped or bare record."""
    inner = note.get("data") if isinstance(note.get("data"), Mapping) else note
    return str(inner.get("note") or "")


def find_cite_counts_note(
    notes: Iterable[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Find this system's Citation Counts note, including unmarked older ones."""
    for note in notes:
        body = note_body(note)
        if CITE_COUNTS_MARKER in body:
            return note
        head = body[:400]
        if _LEGACY_HEADING_RE.search(head) or (
            "Citation Counts" in head and "Google Scholar" in head
        ):
            return note
    return None
