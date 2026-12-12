"""The `'fields` checklist — required bibliographic metadata for a reference.

`'fields` names the metadata a complete reference must carry: author names;
year of publication; publication title; the **full** journal name or press name
(never an abbreviation); volume; issue; pages; DOI and/or ISBN; and, for journal
articles, an abstract.

This module is the single definition of that checklist. Missing pieces are
reported as gaps rather than invented, and abbreviations are never accepted as
substitutes for a full name.

The record shape is a flat mapping of Zotero-style field names, which is what
every caller already has in hand. Deciding *which* records to audit, and how to
repair them, stays with the caller.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .casing import is_shouting, normalize_author_name
from .dates import has_year
from .journals import looks_abbreviated, needs_case_fix

#: The full `'fields` checklist, in the order the user states it.
REQUIRED_FIELDS: tuple[str, ...] = (
    "authors",
    "year",
    "title",
    "journal or press (full name)",
    "volume",
    "issue",
    "pages",
    "DOI and/or ISBN",
    "abstract",
)

#: Checklist entries :func:`field_gaps` deliberately does not report. Issue is
#: part of `'fields` when the work has one, but continuous-publication journals
#: genuinely have none, so a blank issue is not treated as a gap.
UNENFORCED_FIELDS: frozenset[str] = frozenset({"issue"})

#: What :func:`field_gaps` actually checks.
ENFORCED_FIELDS: tuple[str, ...] = tuple(
    name for name in REQUIRED_FIELDS if name not in UNENFORCED_FIELDS
)

#: Item types that legitimately carry no author list.
AUTHORLESS_TYPES = frozenset({"webpage", "note", "report"})

# Zotero represents the principal creator of some non-textual works with a
# type-specific role rather than ``author``.  Those roles satisfy the universal
# creator requirement for their item type; otherwise a correctly described
# film or conference presentation is reported as incomplete forever.
PRINCIPAL_CREATOR_TYPES: dict[str, frozenset[str]] = {
    # Edited volumes legitimately carry editors and no author list.
    "book": frozenset({"editor"}),
    "audioRecording": frozenset({"performer", "composer", "wordsBy"}),
    "film": frozenset({"director"}),
    "presentation": frozenset({"presenter"}),
    "podcast": frozenset({"podcaster", "guest"}),
    "radioBroadcast": frozenset({"director", "castMember", "guest"}),
    "tvBroadcast": frozenset({"director", "castMember", "guest"}),
    "videoRecording": frozenset({"director", "performer", "scriptwriter"}),
}


def _text(record: Mapping[str, Any], key: str) -> str:
    return str(record.get(key) or "").strip()


def authors(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return the creator entries that are authors."""
    return [
        creator
        for creator in (record.get("creators") or [])
        if isinstance(creator, Mapping)
        and (creator.get("creatorType") or "author") == "author"
    ]


def principal_creators(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return authors or the item type's equivalent principal creators."""
    author_rows = authors(record)
    if author_rows:
        return author_rows
    allowed = PRINCIPAL_CREATOR_TYPES.get(_text(record, "itemType"), frozenset())
    if not allowed:
        return []
    return [
        creator
        for creator in (record.get("creators") or [])
        if isinstance(creator, Mapping)
        and str(creator.get("creatorType") or "") in allowed
        and bool(
            str(creator.get("lastName") or "").strip()
            or str(creator.get("name") or "").strip()
        )
    ]


def has_identifier(record: Mapping[str, Any]) -> bool:
    """Return whether the record carries a DOI or an ISBN."""
    return bool(_text(record, "DOI") or _text(record, "ISBN"))


_MARKUP_TAG_RE = re.compile(
    r"</?(?:jats:[a-zA-Z][\w-]*|[a-zA-Z]{1,12})"
    r"(?:\s+[a-zA-Z_:][\w:.-]*\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+))*"
    r"\s*/?>"
)


def has_markup_tags(text: str) -> bool:
    """Return whether *text* contains residual HTML or JATS XML tags.

    Unlike a naive ``'<' in text and '>' in text`` test, this ignores
    mathematical inequalities common in scientific abstracts (such as
    ``p < 0.05 and age > 18``).
    """
    return bool(text and _MARKUP_TAG_RE.search(text))


def field_gaps(
    record: Mapping[str, Any],
    *,
    flag_title_markup: bool = True,
    flag_abstract_markup: bool = True,
) -> list[str]:
    """Return the `'fields` gaps for a record.

    ``flag_title_markup`` adds a ``title_html`` gap when the stored title still
    contains markup, and ``flag_abstract_markup`` adds an ``abstract_html`` gap
    when ``abstractNote`` still contains raw HTML/JATS tags (e.g.
    ``<jats:p>``). Callers that repair casing or missing fields without
    stripping markup can opt out via those flags.
    """
    item_type = _text(record, "itemType")
    gaps: list[str] = []

    if not principal_creators(record) and item_type not in AUTHORLESS_TYPES:
        gaps.append("authors")
    if not has_year(record.get("date")):
        gaps.append("year")

    title = str(record.get("title") or "")
    if not title.strip():
        gaps.append("title")
    if flag_title_markup and "<" in title and ">" in title:
        gaps.append("title_html")

    abstract_text = _text(record, "abstractNote")
    if item_type == "journalArticle":
        journal = _text(record, "publicationTitle")
        if not journal:
            gaps.append("journal")
        elif looks_abbreviated(journal):
            gaps.append("journal_abbrev")
        if not _text(record, "volume"):
            gaps.append("volume")
        # Issue belongs to `'fields` when the work has one, but continuous-
        # publication journals genuinely have none — a blank issue is not a gap.
        if not _text(record, "pages"):
            gaps.append("pages")
        if not has_identifier(record):
            gaps.append("doi_or_isbn")
        if not abstract_text:
            gaps.append("abstract")
        elif flag_abstract_markup and has_markup_tags(abstract_text):
            gaps.append("abstract_html")
    elif item_type == "bookSection":
        if not (_text(record, "bookTitle") or _text(record, "publisher")):
            gaps.append("press")
        if not has_identifier(record):
            gaps.append("doi_or_isbn")
        if not _text(record, "pages"):
            gaps.append("pages")
        if abstract_text and flag_abstract_markup and has_markup_tags(abstract_text):
            gaps.append("abstract_html")
    elif abstract_text and flag_abstract_markup and has_markup_tags(abstract_text):
        gaps.append("abstract_html")
    return gaps


def casing_issues(record: Mapping[str, Any]) -> list[str]:
    """Return capitalization problems in a record's title, journal, and authors."""
    issues: list[str] = []
    if is_shouting(str(record.get("title") or "")):
        issues.append("title_shouting")
    # A terminal asterisk or isolated one-digit marker commonly
    # arrives from a bibliography footnote.  It is deliberately a *review*
    # finding, rather than an instruction to delete the marker: a provider or
    # source scan must establish that it is not part of the published title.
    if re.search(r"(?:\*+|\s+\d)$", str(record.get("title") or "").strip()):
        issues.append("title_terminal_marker_review")

    journal = str(record.get("publicationTitle") or "")
    if needs_case_fix(journal):
        issues.append("journal_shouting" if is_shouting(journal) else "journal_case")

    for creator in authors(record):
        last = creator.get("lastName") or ""
        first = creator.get("firstName") or ""
        if normalize_author_name(last, first) != (last, first):
            issues.append("author_case")
            break
    return issues
