"""Verify PDF identity and attachment availability before Zotero uploads.

The filename is never evidence of a publication's identity.  A successful
storage classification is likewise not proof that the bytes can be retrieved.
"""
from __future__ import annotations

import hashlib
import pathlib
import re
import subprocess
import sys
import tempfile
import unicodedata
from urllib.parse import urlparse
from typing import Any, Mapping

# Canonical client: meta/clients/zotero; generated client: extension/scripts/zotero.
for _root in (pathlib.Path(__file__).resolve().parents[2], pathlib.Path(__file__).resolve().parents[1]):
    if (_root / "lib" / "__init__.py").is_file() and str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from lib.identifiers import normalize_doi
from lib.matching import title_tokens
from lib.text import normalize_title

from .attachments import classify_pdf_attachment_detail
from .pdf import hash_file_md5


class PdfVerificationError(RuntimeError):
    """PDF identity or the stored bytes could not be verified."""


class PdfIdentityConflict(PdfVerificationError):
    """Extracted identifying evidence conflicts with the parent record."""


_BODY_HEADING = re.compile(r"\b(abstract|introduction|background|references|bibliography|contents|prior work)\b")
_BODY_HEADING_LINE = re.compile(
    r"(?im)^[ \t]*(?:abstract|introduction|background|references|bibliography|contents|prior work)"
    r"[ \t]*(?::|\.|$)"
)
_THESIS_PUBLICATIONS = re.compile(
    r"^\s*list of (?:papers|publications)\b.{0,350}?\bthis (?:doctoral )?(?:thesis|dissertation)\b",
    re.IGNORECASE | re.DOTALL,
)
_SUPPLEMENT_HEADING = re.compile(
    r"(?im)^\s*(?:supplement(?:al|ary)? (?:information|materials?|appendix)|"
    r"supporting information|in the format provided by the\s+authors and unedited)"
    r"[ \t]*[*†‡]*[.:]?[ \t]*$"
)
_OUP_DOWNLOAD_LINE = re.compile(
    r"(?im)^[ \t]*Downloaded from (?:https?://)?academic\.oup\.com/\S+ by [^\r\n]+"
    r" on \d{1,2} [A-Za-z]+ \d{4}[ \t]*$"
)



def _omit_annual_reviews_theme_link(text: str) -> str:
    # A link to the collection of articles in a special theme is not the
    # DOI of the enclosed article. Only strip this explicit publisher note.
    text = re.sub(
        r"(?is)a spanish language version of this article is available\s+"
        r"online at\s+https?://doi\.org/10\.1146/[a-z0-9.-]+",
        "", text,
    )
    return re.sub(
        r"(?is)this article is part of a special theme on\s+"
        r"[^\n]{1,100}\.\s+for a list of other articles in this\s+"
        r"theme, see\s+https?://www\.annualreviews\.\s*org/doi/full/"
        r"10\.1146/annurev-[a-z0-9-]+",
        "", text,
    )


def _join_expected_wrapped_doi(text: str, doi: str) -> str:
    """Join a DOI split after a period only when a separate labeled DOI matches.

    The joined text must reproduce the complete parent DOI exactly. Other
    identifiers and unmatched fragments remain visible to the conflict guard.
    """
    if not doi:
        return text
    same_line = re.search(
        r"(?im)^\s*doi\s*:\s*(?:https?://(?:dx\.)?doi\.org/)?"
        + re.escape(doi) + r"\s*$", text,
    )
    # Some accepted-manuscript covers extract two text columns separately:
    # the "DOI:" label and its value are each on their own line.
    column_layout = (
        re.match(r"(?i)^\s*accepted manuscript\b", text)
        and re.search(r"(?im)^[ \t]*doi[ \t]*:[ \t]*$", text)
        and re.search(r"(?im)^[ \t]*(?:https?://(?:dx\.)?doi\.org/)?"
                      + re.escape(doi) + r"[ \t]*$", text)
    )
    if not (same_line or column_layout):
        return text
    for index, char in enumerate(doi):
        if char != "." or index < doi.find("/"):
            continue
        prefix, suffix = doi[: index + 1], doi[index + 1 :]
        if not suffix:
            continue
        pattern = (r"(?<![a-z0-9])" + re.escape(prefix) + r"[ \t]*\r?\n[ \t]*"
                   + re.escape(suffix) + r"(?![a-z0-9._/-])")
        text = re.sub(pattern, lambda _: doi, text, flags=re.I)
    return text


def _omit_sage_production_line(text: str, parent: Mapping[str, Any], doi: str) -> str:
    """Drop only a verified Sage production line that glues metadata to the DOI.

    The line must carry the expected numeric Sage DOI, exact journal and an
    author surname, and a separate explicitly labeled DOI must match. Other
    identifiers stay in the header and continue through conflict checks.
    """
    if parent.get("itemType") not in {"journalArticle", "webpage"} or not re.fullmatch(r"10\.1177/\d{15,17}", doi):
        return text
    journal = str(parent.get("publicationTitle") or parent.get("websiteTitle") or "")
    creators = parent.get("creators") or []
    names = [str(c.get("lastName") or "") for c in creators if isinstance(c, Mapping)]
    if not journal or not any(names):
        return text
    if not re.search(r"(?im)^\s*doi\s*:\s*" + re.escape(doi) + r"\s*$", text):
        return text
    def compact(value: str) -> str:
        value = unicodedata.normalize("NFKD", value.casefold())
        return "".join(c for c in value if c.isalnum() and not unicodedata.combining(c))
    expected_journal = compact(journal)
    allowed = {expected_journal + compact(n) + suffix for n in names if n for suffix in ("", "etal")}
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        m = re.fullmatch(r"\s*[a-z]{2,8}xxx" + re.escape(doi) + r"([^\r\n]+)\s*", line, re.I)
        if m and compact(m.group(1)) in allowed:
            lines[i] = "\n"
            continue
        # Older Sage headers can draw the first author initial after the DOI,
        # while extraction places the rest of the surname and journal before
        # the production line. Require that exact split, the full surname
        # elsewhere on the page, and one unambiguous parent author.
        authors = [compact(n) for n in names if n]
        if len(authors) == 1 and len(authors[0]) >= 4:
            name = authors[0]
            split = re.fullmatch(r"\s*[a-z]{2,8}\d{3}" + re.escape(doi) + re.escape(name[0]) + r"\s*", line, re.I)
            preceding = compact("".join(lines[:i]))
            following = compact("".join(lines[i + 1:]))
            if split and name[1:] + expected_journal in preceding and name in following:
                lines[i] = "\n"
    return "".join(lines)

class PdfNotFullText(PdfVerificationError):
    """The file identifies itself as an accompanying document or a preview."""


def _check_article_header(page: str, parent: Mapping[str, Any]) -> None:
    if re.search(r"(?im)^\s*(?:first[- ]page preview|article preview|preview of (?:the )?first page)\s*[.:]?\s*$", page[:800]):
        raise PdfNotFullText("The PDF is labeled as a preview")
    numbered_appendix = re.match(r"(?i)^\s*appendix\s+\d+\s*[.:]", page[:800])
    if (_SUPPLEMENT_HEADING.search(page[:1200]) or numbered_appendix) and not _SUPPLEMENT_HEADING.search(str(parent.get("title", ""))):
        raise PdfNotFullText("The PDF is labeled as supplementary material")
    # A preprint banner identifies the file even when it also lists the journal DOI.
    banner = re.search(r"(?im)^\s*(?:bioRxiv|medRxiv)\s+preprint\s+doi\s*:\s*"
                       r"(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[^\s;]+)", page[:1500])
    doi = normalize_doi(str(parent.get("DOI") or parent.get("doi") or ""))
    if doi and banner and normalize_doi(banner[1].rstrip(".,:)")) != doi:
        raise PdfIdentityConflict("PDF title-page DOI conflicts with the parent record")


def _check_article_extent(pages: list[str], parent: Mapping[str, Any]) -> None:
    if parent.get("itemType") != "journalArticle":
        return
    _check_article_header(pages[0], parent)
    span = re.fullmatch(r"\s*([A-Za-z]*)(\d+)\s*[-–—]\s*([A-Za-z]*)(\d+)\s*", str(parent.get("pages", "")))
    if len(pages) == 1 and span:
        start_prefix, start, end_prefix, end = span.groups()
        # Published ranges may elide repeated digits, e.g. 715–19 and S18–23.
        if (not end_prefix or end_prefix == start_prefix) and start != start[:max(0, len(start) - len(end))] + end:
            raise PdfNotFullText("Only one PDF page was returned for a multi-page journal article")


def _report_authors_page(pages: list[str], parent: Mapping[str, Any], title: str) -> bool:
    """Match a dated report cover to the complete byline on the facing Authors page."""
    if parent.get("itemType") != "report" or len(pages) < 3:
        return False
    year = re.search(r"\b(?:19|20)\d{2}\b", str(parent.get("date", "")))
    if not year or re.search(r"10\.\d{4,9}/", pages[0] + pages[1]):
        return False
    month = (r"january|february|march|april|may|june|july|august|"
             r"september|october|november|december")
    cover = re.escape(title) + r" (?:(?:" + month + r") )?" + year[0] + r"(?: 1)?"
    if not re.fullmatch(cover, normalize_title(pages[0])):
        return False
    authors = [a for a in parent.get("creators", []) if a.get("creatorType") == "author"]
    if not authors or not all(a.get("firstName") and a.get("lastName") for a in authors):
        return False
    lines = pages[1].strip().splitlines()
    if not lines or lines[0].strip().casefold() != "authors":
        return False
    byline = []
    for line in lines[1:]:
        if not line.strip():
            if byline:
                break
            continue
        byline.append(normalize_title(line.split(",", 1)[0]))
    return byline == [normalize_title(f"{a['firstName']} {a['lastName']}") for a in authors]


def _signed_report_cover(pages: list[str], parent: Mapping[str, Any], title: str) -> bool:
    """Require a short title cover and a matching chair's signed foreword."""
    if parent.get("itemType") != "report" or len(pages) < 3:
        return False
    creators = parent.get("creators") or []
    if not creators or not isinstance(creators[0], Mapping):
        return False
    author = creators[0]
    if not author.get("firstName") or not author.get("lastName"):
        return False
    cover = normalize_title(pages[0])
    if not re.fullmatch(re.escape(title) + r"(?: (?:report )?\d{4})?", cover):
        return False
    year = re.search(r"\b(?:19|20)\d{2}\b", str(parent.get("date", "")))
    if not year or not re.search(r"(?:copyright|©)[^\n]{0,70}\b" + year[0] + r"\b", pages[1], re.I):
        return False
    byline = normalize_title(f"{author['firstName']} {author['lastName']}")
    signature = re.compile(r"\b" + re.escape(byline + " chair " + title) + r"\b")
    for page in pages[1:]:
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        if lines and normalize_title(lines[0]) == "foreword":
            if signature.search(normalize_title(" ".join(lines[-12:]))):
                return True
    return False


def _book_half_title_and_title_page(path: pathlib.Path, parent: Mapping[str, Any]) -> bool:
    """Check a book's short half-title and facing title page in drawing order.

    Some publisher fonts omit the main title in ordinary extraction or insert
    spaces between its glyphs. Require the exact half-title, a blank verso, and
    the complete subtitle, author, publisher and year on the facing title page.
    """
    if parent.get("itemType") != "book":
        return False
    parts = re.split(r"\s*:\s*", str(parent.get("title") or ""), maxsplit=1)
    authors = [c for c in parent.get("creators") or [] if c.get("creatorType") == "author"]
    publisher = normalize_title(str(parent.get("publisher") or ""))
    year = re.search(r"\b(?:19|20)\d{2}\b", str(parent.get("date") or ""))
    if len(parts) != 2 or not all(normalize_title(p) for p in parts) or not authors or not publisher or not year:
        return False
    author = authors[0]
    if not author.get("firstName") or not author.get("lastName"):
        return False
    try:
        result = subprocess.run(["pdftotext", "-raw", "-f", "1", "-l", "3", str(path), "-"],
                                capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    pages = result.stdout.split("\f")
    if result.returncode or len(pages) < 3 or normalize_title(pages[0]) != normalize_title(parts[0]):
        return False
    if pages[1].strip() or len(normalize_title(pages[2])) > 600:
        return False
    page = normalize_title(pages[2])
    if _BODY_HEADING.search(page) or normalize_title(parts[1]) not in page:
        return False
    compact = lambda s: re.sub(r"[^a-z0-9]", "", normalize_title(s))
    full_author = compact(f"{author['firstName']} {author['lastName']}")
    if full_author not in compact(page) or publisher not in page or not re.search(r"\b" + year[0] + r"\b", page):
        return False
    doi = normalize_doi(str(parent.get("DOI") or parent.get("doi") or ""))
    found = {normalize_doi(v.rstrip(".,;:)")) for v in
             re.findall(r"10\.\d{4,9}/[^\s<>\"']+", "\n".join(pages[:3]).casefold())}
    if len(found) > 1:
        raise PdfIdentityConflict("Multiple title-page DOI identifiers require identity review")
    if doi and found and found != {doi}:
        raise PdfIdentityConflict("PDF title-page DOI conflicts with the parent record")
    return True


def _layout_confirms_article(path: pathlib.Path, title: str, doi: str, first_creator: str, first_page: int = 1) -> bool:
    """Use the physical first-page layout only with an exact DOI, title and author."""
    if not (doi and first_creator):
        return False
    try:
        result = subprocess.run(["pdftotext", "-layout", "-f", str(first_page), "-l", str(first_page), str(path), "-"],
                                capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode or not result.stdout.strip():
        return False
    page = unicodedata.normalize("NFKC", result.stdout.split("\f")[0][:16000])
    page = _OUP_DOWNLOAD_LINE.sub("", page)
    page = re.sub(r"(?im)^[ \t]*Contents lists available at ScienceDirect[ \t]*$", "", page)
    header = _BODY_HEADING.split(normalize_title(page), maxsplit=1)[0]
    # Poppler sometimes splits ligatures ("f lames") or joins a hyphenated title.
    # Keep all title characters in order and use word boundaries on the outside.
    words = title.split()
    if not words:
        return False
    word_patterns = [r"\s*".join(map(re.escape, word)) for word in words]
    title_pattern = r"\b" + r"\s+".join(word_patterns) + r"\b"
    surname = normalize_title(first_creator)
    creator_pattern = r"\b" + re.escape(surname) + r"(?=\b|\d|[a-z]\b)"
    if not re.search(title_pattern, header[:1800]) or not re.search(creator_pattern, header):
        return False
    # Apply the same narrowly scoped publisher-note handling used in the
    # ordinary and raw-order checks.  Otherwise a translation or themed-issue
    # link aborts verification here before the raw-order fallback can run.
    identity_text = _omit_annual_reviews_theme_link(page.casefold())
    identifiers = {normalize_doi(v.rstrip(".,;:)")) for v in
                   re.findall(r"10\.\d{4,9}/[^\s<>\"']+", identity_text)}
    if identifiers and identifiers != {doi}:
        raise PdfIdentityConflict("PDF title-page DOI conflicts with the parent record")
    return identifiers == {doi}



def _raw_confirms_article(path: pathlib.Path, parent: Mapping[str, Any],
                          title: str, doi: str, first_creator: str,
                          first_page: int = 1) -> bool:
    """Check raw drawing order when a publisher sidebar interrupts layout text."""
    if not (doi and first_creator):
        return False
    try:
        result = subprocess.run(
            ["pdftotext", "-raw", "-f", str(first_page), "-l", str(first_page), str(path), "-"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode or not result.stdout.strip():
        return False
    page = unicodedata.normalize("NFKC", result.stdout.split("\f")[0][:16000])
    if re.match(r"\s*Rapid\s*#\s*:", page, re.I):
        return False
    _check_article_header(page, parent)
    body = _BODY_HEADING_LINE.search(page)
    header = page[:body.start()] if body else page
    normalized = normalize_title(header)
    if title not in normalized[:1800] or not re.search(
            r"\b" + re.escape(normalize_title(first_creator)) + r"(?=\b|\d)",
            normalized):
        return False
    identifiers = {normalize_doi(v.rstrip(".,;:)")) for v in
                   re.findall(r"10\.\d{4,9}/[^\s<>\"']+", _omit_annual_reviews_theme_link(header).casefold())}
    if identifiers and identifiers != {doi}:
        raise PdfIdentityConflict("PDF title-page DOI conflicts with the parent record")
    return identifiers == {doi}

def _printed_article_excerpt(path: pathlib.Path, parent: Mapping[str, Any], page_count: int, first_page: int = 1) -> bool:
    """Match a short, DOI-less journal excerpt that begins below another article."""
    extent = re.fullmatch(r"(\d+)\s*[–-]\s*(\d+)", str(parent.get("pages") or ""))
    if not extent or not 2 <= page_count <= 5:
        return False
    first, last = map(int, extent.groups())
    if last - first + 1 != page_count:
        return False
    journal = normalize_title(str(parent.get("publicationTitle") or "").replace("&", " and "))
    year = re.search(r"\b(?:19|20)\d{2}\b", str(parent.get("date") or ""))
    authors = [a for a in parent.get("creators") or [] if a.get("creatorType") == "author"]
    if not journal or not year or len(authors) < 2 or not all(a.get("firstName") and a.get("lastName") for a in authors):
        return False
    try:
        layout = subprocess.run(["pdftotext", "-layout", "-f", str(first_page), "-l", str(first_page + page_count - 1), str(path), "-"],
                                capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    pages = layout.stdout.rstrip("\f\n").split("\f")
    if layout.returncode or len(pages) != page_count or re.search(r"10\.\d{4,9}/", layout.stdout):
        return False
    has_journal_header = False
    for number, page in enumerate(pages, first):
        lines = page.strip().splitlines()
        if not lines or not re.search(r"(?:^" + str(number) + r"\b|\b" + str(number) + r"$)", lines[0].strip()):
            return False
        if not re.search(r"(?i)copyright\s*©?\s*" + year[0] + r"\b", page):
            return False
        header = re.sub(r"^\d+\s+|\s+\d+$", "", lines[0].strip())
        has_journal_header |= normalize_title(header.replace("&", " and ")) == journal
    if not has_journal_header:
        return False
    title = normalize_title(str(parent.get("title") or ""))
    author_line = normalize_title(" ".join(f"{a['firstName']} {a['lastName']}" for a in authors))
    # Separate typeset heading, followed immediately by the complete ordered byline.
    for block in re.split(r"\n[ \t]*\n", pages[0]):
        lines = block.strip().splitlines()
        for i in range(1, min(7, len(lines))):
            if normalize_title(" ".join(lines[:i])) == title:
                if normalize_title(re.sub(r"\band\b|&", " ", lines[i], flags=re.I)) == author_line:
                    return True
    return False


def _chapter_with_book_front_matter(path: pathlib.Path, parent: Mapping[str, Any]) -> bool:
    """Recognize a complete numbered chapter preceded by its book's title and copyright pages."""
    if parent.get("itemType") != "bookSection" or parent.get("DOI") or parent.get("doi"):
        return False
    span = re.fullmatch(r"\s*(\d+)\s*[-–—]\s*(\d+)\s*", str(parent.get("pages") or ""))
    year = re.search(r"\b(?:18|19|20)\d{2}\b", str(parent.get("date") or ""))
    creators = parent.get("creators") or []
    author = next((str(c.get("lastName") or c.get("name") or "").strip()
                   for c in creators if isinstance(c, Mapping) and (c.get("lastName") or c.get("name"))), "")
    book = normalize_title(str(parent.get("bookTitle") or ""))
    title = normalize_title(str(parent.get("title") or ""))
    if not span or not year or not author or not book or not title:
        return False
    start, end = map(int, span.groups())
    if start < 1 or end < start or end - start > 100:
        return False
    try:
        result = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True,
                                text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode:
        return False
    pages = result.stdout.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if len(pages) != end - start + 3:
        return False
    front = normalize_title(pages[0][:2500])
    # A decorative vertical bar between title and subtitle may extract as I.
    front_without_bar = re.sub(r"\bi\b\s*", "", front) if "i" not in book.split() else front
    if (book not in front and book not in front_without_bar) or normalize_title(author) not in front:
        return False
    if not re.search(r"(?i)copyright\s*(?:©|\(c\))?\s*" + year.group(), pages[1]):
        return False
    opening = normalize_title(pages[2][:2500])
    position = opening.find(title)
    if position < 0 or position > 120:
        return False
    if re.search(r"10\.\d{4,9}/[^\s<>\"']+", "\n".join(pages[:3]), re.I):
        return False
    for number, page in enumerate(pages[2:], start):
        edge = page[:200] + "\n" + page[-200:]
        if not re.search(r"(?<!\d)" + str(number) + r"(?!\d)", edge):
            return False
    return True


def verify_pdf_identity(path: pathlib.Path, parent: Mapping[str, Any]) -> None:
    """Verify a title page in the first six PDF pages; reject conflicting DOI."""
    try:
        result = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "6", str(path), "-"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PdfVerificationError(f"Cannot extract the PDF opening pages: {exc}") from exc
    if result.returncode or not result.stdout.strip():
        raise PdfVerificationError("PDF opening pages are unreadable or contain no extractable text")
    data = parent.get("data", parent)
    if not isinstance(data, Mapping):
        raise PdfVerificationError("Parent metadata is unavailable")
    title = unicodedata.normalize("NFKC", str(data.get("title") or "").strip())
    tokens = title_tokens(title)
    if not title or not tokens:
        raise PdfVerificationError("Parent title is missing or too short to verify")
    doi = normalize_doi(str(data.get("DOI") or data.get("doi") or ""))
    creators = data.get("creators") or []
    names = [str(c.get("lastName") or c.get("name") or "").strip()
             for c in creators if isinstance(c, Mapping)]
    first = next((name for name in names if name), "")
    pages = result.stdout.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if not pages:
        raise PdfVerificationError("The PDF has no readable opening page")
    first_page = 1
    # RapidILL routing slips describe the requested article, including when a lender
    # supplied the wrong paper. Only the enclosed publication can establish identity.
    if _book_half_title_and_title_page(path, data):
        return
    if _chapter_with_book_front_matter(path, data):
        return
    if data.get("itemType") == "journalArticle":
        cover = pages[0].lstrip()
        if (re.match(r"Rapid\s*#\s*:", cover, re.I)
                and all(re.search(r"(?im)^\s*" + label + r"\s*:", cover)
                        for label in ("LENDER", "BORROWER", "ARTICLE TITLE"))):
            pages = pages[1:]
            first_page = 2
            if not pages or not any(page.strip() for page in pages):
                raise PdfNotFullText("The library delivery contains only a request cover sheet")
    _check_article_extent(pages, data)
    normalized_title = normalize_title(title)
    if not doi and (_signed_report_cover(pages, data, normalized_title)
                    or _report_authors_page(pages, data, normalized_title)):
        return
    title_seen = False
    for page_index, raw_page in enumerate(pages[:6]):
        opening = unicodedata.normalize("NFKC", raw_page[:16000])
        if data.get("itemType") == "journalArticle" and _THESIS_PUBLICATIONS.match(opening):
            raise PdfIdentityConflict("The PDF identifies its contents as a thesis publication list")
        normalized = normalize_title(opening)
        position = normalized.find(normalized_title)
        coverage = len(tokens & title_tokens(opening)) / len(tokens)
        if position >= 0 and position <= 1800 and coverage >= .85 and not _BODY_HEADING.search(normalized[:position]):
            if page_index and data.get("itemType") == "journalArticle":
                _check_article_header(opening, data)
            title_seen = True
            compact = re.sub(r"-\s*\n\s*", "", opening).casefold()
            # Annual Reviews manuscript templates include this literal prompt,
            # which is not an assigned DOI. Remove only the complete prompt;
            # arbitrary malformed or genuinely conflicting identifiers still
            # pass through to the conflict check below.
            compact = re.sub(r"10\.1146/\(\(please\s+add\s+article\s+doi\)\)", "", compact)
            compact = _omit_annual_reviews_theme_link(compact)
            compact = _omit_sage_production_line(compact, data, doi)
            compact = _join_expected_wrapped_doi(compact, doi)
            # DOI references in the abstract or body are not evidence about
            # the enclosing article's identity. Ambiguous multiple identifiers
            # in the header, however, must fail closed even if one matches.
            body_heading = _BODY_HEADING_LINE.search(compact)
            if body_heading:
                compact = compact[:body_heading.start()]
            found = {normalize_doi(match.rstrip(".,;:)")) for match in
                     re.findall(r"10\.\d{4,9}/[^\s<>\"']+", compact)}
            found.discard("")
            def alnum(value: str) -> str:
                return re.sub(r"[^a-z0-9]", "", (value or "").casefold())
            doi_match = bool(doi and (doi in found or any(alnum(doi) == alnum(v) for v in found)))
            if doi and len({alnum(value) for value in found}) > 1:
                raise PdfIdentityConflict("Multiple title-page DOI identifiers require identity review")
            if doi and found and not doi_match:
                raise PdfIdentityConflict("PDF title-page DOI conflicts with the parent record")
            if doi_match or (first and normalize_title(first) in normalized):
                return
        # Never interpret a citation on a later page after article body starts
        # as evidence that the cited work is the enclosing document.
        if _BODY_HEADING.search(normalized) or len(normalized) > 600:
            break
    if data.get("itemType") == "journalArticle":
        if (_layout_confirms_article(path, normalized_title, doi, first, first_page)
                or _raw_confirms_article(path, data, normalized_title, doi, first, first_page)
                or _printed_article_excerpt(path, data, len(pages), first_page)):
            return
    if title_seen:
        raise PdfVerificationError("PDF title page does not verify the parent DOI or first creator")
    raise PdfVerificationError("PDF opening-page title does not match the parent record")


def verify_reviewed_pdf_identity(client: Any, parent_key: str, path: pathlib.Path,
                                 parent: Mapping[str, Any], review: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a human visual-review attestation bound to bytes and target.

    This validates the record of review; it cannot independently see an image-only
    title page or prove that the reviewer assessed it correctly.
    """
    from pypdf import PdfReader

    data = parent.get("data", parent)
    if not isinstance(review, Mapping) or not isinstance(data, Mapping):
        raise PdfVerificationError("Visual review and parent metadata are required")
    expected = {
        "parent_key": parent_key,
        "library_type": getattr(client, "library_type", None),
        "library_id": getattr(client, "library_id", None),
        "title": str(data.get("title") or "").strip(),
    }
    if any(value in (None, "") or review.get(key) != value for key, value in expected.items()):
        raise PdfVerificationError("Visual review target library, item, or title does not match")
    creators = data.get("creators") or []
    identifiers = [str(data.get("DOI") or ""), str(data.get("ISBN") or "")]
    identifiers += [str(c.get("lastName") or c.get("name") or "")
                    for c in creators if isinstance(c, Mapping)]
    reviewed_identifier = normalize_title(str(review.get("creator_or_identifier") or ""))
    if not reviewed_identifier or reviewed_identifier not in {normalize_title(v) for v in identifiers if v}:
        raise PdfVerificationError("Visual review creator or identifier does not match parent")
    if review.get("complete_confirmed") is not True:
        raise PdfVerificationError("Visual review must confirm complete publication coverage")
    if not str(review.get("reviewer") or "").strip() or not str(review.get("evidence") or "").strip():
        raise PdfVerificationError("Visual reviewer and identity/edition evidence are required")
    url = urlparse(str(review.get("source_url") or ""))
    if url.scheme != "https" or not url.netloc or url.username or url.password:
        raise PdfVerificationError("An authoritative HTTPS source URL is required")
    digest = hashlib.sha256()
    with path.open("rb") as f:
        if f.read(5) != b"%PDF-":
            raise PdfVerificationError("Reviewed file is not a PDF")
        f.seek(0)
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    if str(review.get("pdf_sha256") or "").lower() != digest.hexdigest():
        raise PdfVerificationError("Visual review does not match PDF bytes")
    try:
        reader = PdfReader(path)
        count = len(reader.pages)
    except Exception as exc:
        raise PdfVerificationError("Reviewed PDF could not be parsed") from exc
    page = review.get("title_page")
    if reader.is_encrypted or isinstance(page, bool) or not isinstance(page, int) or page < 1 or page > count:
        raise PdfVerificationError("Invalid reviewed title page or encrypted PDF")
    if isinstance(review.get("page_count"), bool) or review.get("page_count") != count:
        raise PdfVerificationError("Visual review page count does not match PDF")
    try:
        if (reader.pages[page - 1].extract_text() or "").strip():
            raise PdfVerificationError("Visual review exception is limited to image-only title pages")
    except PdfVerificationError:
        raise
    except Exception as exc:
        raise PdfVerificationError("Cannot inspect reviewed title-page text") from exc
    return {"method": "visual-review", "library_type": expected["library_type"],
            "library_id": expected["library_id"], "parent_key": parent_key,
            "title": expected["title"], "creator_or_identifier": review["creator_or_identifier"],
            "source_url": url.geturl(), "title_page": page, "page_count": count,
            "pdf_sha256": digest.hexdigest(), "reviewer": review["reviewer"],
            "evidence": review["evidence"]}


def _pdf_pages(path: pathlib.Path):
    """Read PDF structure; failures mean extent is unknown, not complete."""
    from pypdf import PdfReader

    try:
        with path.open("rb") as source:
            if source.read(5) != b"%PDF-":
                raise PdfVerificationError("File is not a PDF")
        reader = PdfReader(path)
        if reader.is_encrypted or not reader.pages:
            raise PdfVerificationError("PDF is encrypted or has no pages")
        return reader
    except PdfVerificationError:
        raise
    except Exception as exc:
        raise PdfVerificationError("Cannot assess PDF page structure") from exc


def _printed_page_at_edge(text: str, number: str) -> bool:
    """Require a page number at the edge of a header or footer line."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines[:4] + lines[-4:]:
        # Do not treat a number embedded in a sentence, date, or DOI as a page.
        if re.match(r"^" + re.escape(number) + r"(?:\s|$)", line, re.I):
            return True
        if re.search(r"(?:^|\s)" + re.escape(number) + r"$", line, re.I):
            return True
    return False


def _published_page_range(parent: Mapping[str, Any]) -> list[str] | None:
    """Expand a simple, bounded numeric journal page range, preserving prefixes."""
    if parent.get("itemType") != "journalArticle":
        return None
    span = re.fullmatch(r"\s*([A-Za-z]*)(\d+)\s*[-–—]\s*([A-Za-z]*)(\d+)\s*",
                        str(parent.get("pages") or ""))
    if not span:
        return None
    left_prefix, start_s, right_prefix, end_s = span.groups()
    if right_prefix and right_prefix.casefold() != left_prefix.casefold():
        return None
    if len(end_s) < len(start_s):
        end_s = start_s[:len(start_s) - len(end_s)] + end_s
    start, end = int(start_s), int(end_s)
    if start < 1 or end < start or end - start > 999:
        return None
    return [f"{left_prefix}{n}" for n in range(start, end + 1)]


def verify_pdf_completeness(path: pathlib.Path, parent: Mapping[str, Any], *,
                            client: Any = None, parent_key: str | None = None,
                            completeness_review: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return bounded completeness evidence or require a byte-bound review.

    Identity is a separate check. Contiguous printed pages are evidence of
    extent, not a guarantee that every page is readable or that figures match.
    Manuscripts, books and unnumbered works can be supported by independent
    human review; neither this function nor an attestation overrides an
    identity conflict or an explicit supplement/preview classification.
    """
    data = parent.get("data", parent)
    if not isinstance(data, Mapping):
        raise PdfVerificationError("Parent metadata is unavailable")
    reader = _pdf_pages(path)
    count = len(reader.pages)
    if completeness_review is not None:
        review = completeness_review
        if not isinstance(review, Mapping):
            raise PdfVerificationError("Completeness review must be a mapping")
        expected = {"parent_key": parent_key, "library_type": getattr(client, "library_type", None),
                    "library_id": getattr(client, "library_id", None), "title": str(data.get("title") or "").strip()}
        if any(value in (None, "") or review.get(key) != value for key, value in expected.items()):
            raise PdfVerificationError("Completeness review target library, item, or title does not match")
        creators = data.get("creators") or []
        identifiers = [str(data.get("DOI") or ""), str(data.get("ISBN") or "")]
        identifiers += [str(c.get("lastName") or c.get("name") or "") for c in creators if isinstance(c, Mapping)]
        reviewer_identifier = normalize_title(str(review.get("creator_or_identifier") or ""))
        if not reviewer_identifier or reviewer_identifier not in {normalize_title(v) for v in identifiers if v}:
            raise PdfVerificationError("Completeness review creator or identifier does not match parent")
        if review.get("complete_confirmed") is not True:
            raise PdfVerificationError("Completeness review must confirm publication coverage")
        if any(not str(review.get(k) or "").strip() for k in ("reviewer", "evidence", "version")):
            raise PdfVerificationError("Completeness review requires reviewer, version, and evidence")
        source = urlparse(str(review.get("source_url") or ""))
        if source.scheme != "https" or not source.netloc or source.username or source.password:
            raise PdfVerificationError("Completeness review requires an authoritative HTTPS source URL")
        if isinstance(review.get("page_count"), bool) or review.get("page_count") != count:
            raise PdfVerificationError("Completeness review page count does not match PDF")
        with path.open("rb") as pdf_file:
            digest = hashlib.sha256()
            for chunk in iter(lambda: pdf_file.read(1024 * 1024), b""):
                digest.update(chunk)
            sha256 = digest.hexdigest()
        if str(review.get("pdf_sha256") or "").lower() != sha256:
            raise PdfVerificationError("Completeness review does not match PDF bytes")
        method = "user-approved-version-review" if review.get("related_version_confirmed") is True else "human-review"
        return {"method": method, **expected, "creator_or_identifier": review["creator_or_identifier"],
                "source_url": source.geturl(), "page_count": count, "pdf_sha256": sha256,
                "reviewer": review["reviewer"], "version": review["version"], "evidence": review["evidence"]}

    span = _published_page_range(data)
    doi = normalize_doi(str(data.get("DOI") or data.get("doi") or ""))
    # Older journal articles may have no DOI. Accept only a tightly bound
    # citation printed on their first page, the full journal name in an early
    # running header, and every subsequent printed page in order. Extra pages
    # (for example, a duplicate scan) may occur between numbered pages.
    if span and not doi and count >= len(span):
        date = re.search(r"\b(?:18|19|20)\d{2}\b", str(data.get("date") or ""))
        volume = str(data.get("volume") or "").strip()
        journal = normalize_title(str(data.get("publicationTitle") or ""))
        if date and re.fullmatch(r"\d+", volume) and len(journal) >= 8:
            try:
                extracted = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                                           capture_output=True, text=True, timeout=90, check=True).stdout
                pages = extracted.split("\f")[:count]
                citation = re.compile(re.escape(date[0]) + r"\s*;\s*" + re.escape(volume) + r"\s*:\s*"
                                      + re.escape(span[0]) + r"\s*[-–—]\s*" + re.escape(span[-1]), re.I)
                early_journal = normalize_title(" ".join(pages[:3]))
                if len(pages) == count and citation.search(pages[0]) and journal in early_journal:
                    cursor = 1
                    for number in span[1:]:
                        while cursor < count and not _printed_page_at_edge(pages[cursor], number):
                            cursor += 1
                        if cursor == count:
                            break
                        cursor += 1
                    else:
                        return {"method": "journal-citation-and-ordered-pages", "page_count": count,
                                "printed_first": span[0], "printed_last": span[-1],
                                "note": "Citation and page numbers establish extent; identity is checked separately."}
            except (OSError, subprocess.SubprocessError):
                pass
    if span and doi and count >= len(span):
        try:
            pages = [page.extract_text() or "" for page in reader.pages]
        except Exception as exc:
            raise PdfVerificationError("Cannot extract pages to assess publication extent") from exc
        for start in range(count - len(span) + 1):
            candidate = pages[start:start + len(span)]
            first = candidate[0].casefold()
            # A manuscript's printed-page references do not prove its extent.
            if re.search(r"\b(?:author|accepted)\s+manuscript\b", first):
                continue
            if doi.casefold() not in first:
                continue
            opening_lines = [line.strip() for line in candidate[0].splitlines() if line.strip()][:4]
            opening_range = re.compile(
                r"(?<![A-Za-z0-9])" + re.escape(span[0]) + r"\s*[-–—]\s*"
                + re.escape(span[-1]) + r"(?![A-Za-z0-9])",
                re.I,
            )
            first_page_present = _printed_page_at_edge(candidate[0], span[0]) or any(
                opening_range.search(line) for line in opening_lines
            )
            remaining_pages_present = all(
                _printed_page_at_edge(text, number) or any(
                    re.match(r"^" + re.escape(number) + r"(?=[A-Za-z])", line)
                    and opening_range.search(line)
                    for line in [s.strip() for s in text.splitlines() if s.strip()][:4]
                )
                for text, number in zip(candidate[1:], span[1:])
            )
            if first_page_present and remaining_pages_present:
                return {"method": "contiguous-printed-pages", "page_count": count,
                        "first_pdf_page": start + 1, "printed_first": span[0], "printed_last": span[-1],
                        "note": "Page-range evidence only; individual content and figures are not verified."}
    raise PdfVerificationError("PDF completeness requires review: published extent and version could not be established")


def verify_related_version_pdf(client: Any, parent_key: str, path: pathlib.Path,
                               parent: Mapping[str, Any], review: Mapping[str, Any]) -> dict[str, Any]:
    """Check an explicitly approved related version without changing the parent title.

    The independent text check still applies to the version's own title and the
    parent's creators and identifiers. The attestation is bound to the exact
    item and PDF bytes and describes the version relationship and extent.
    """
    if not isinstance(review, Mapping) or review.get("related_version_confirmed") is not True:
        raise PdfVerificationError("Related version requires explicit user confirmation")
    related_title = str(review.get("related_title") or "").strip()
    relationship = str(review.get("relationship") or "").strip()
    if not related_title or not relationship:
        raise PdfVerificationError("Related version requires its title and relationship")
    extent = verify_pdf_completeness(path, parent, client=client, parent_key=parent_key,
                                     completeness_review=review)
    data = parent.get("data", parent)
    variant = dict(data)
    variant["title"] = related_title
    verify_pdf_identity(path, variant)
    return {"method": "user-confirmed-related-version", "parent_title": data.get("title"),
            "related_title": related_title, "relationship": relationship, "review": extent}


def pdf_upload_preflight(client: Any, parent_key: str, path: pathlib.Path, *,
                         identity_review: Mapping[str, Any] | None = None,
                         completeness_review: Mapping[str, Any] | None = None,
                         related_version_review: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Verify the PDF and inspect every current child before any Zotero write."""
    parent = client.get_item(parent_key)
    identity = {"method": "extracted-text"}
    try:
        verify_pdf_identity(path, parent)
    except (PdfIdentityConflict, PdfNotFullText):
        raise
    except PdfVerificationError:
        if related_version_review is not None:
            identity = verify_related_version_pdf(client, parent_key, path, parent, related_version_review)
            completeness_review = related_version_review
        elif identity_review is not None:
            identity = verify_reviewed_pdf_identity(client, parent_key, path, parent, identity_review)
        else:
            raise
    completeness = verify_pdf_completeness(path, parent, client=client, parent_key=parent_key,
                                           completeness_review=completeness_review)
    digest = hash_file_md5(path)
    children: list[dict[str, Any]] = []
    start = 0
    while True:
        page = client.list_children(parent_key, limit=100, start=start)
        children.extend(page)
        if len(page) < 100:
            break
        start += len(page)
    warnings: list[str] = []
    duplicate = None
    for child in children:
        data = child.get("data", child)
        if not isinstance(data, Mapping) or data.get("itemType") != "attachment" or data.get("deleted"):
            continue
        detail = classify_pdf_attachment_detail(data)
        key = str(data.get("key") or child.get("key") or "")
        if detail in {"broken_linked_file", "unresolved_linked_file"}:
            warnings.append(f"{key}: {detail}; review this attachment on the relevant device")
        if detail in {"stored_imported_file", "stored_imported_url"}:
            existing_md5 = data.get("md5")
            if not existing_md5:
                try:
                    with tempfile.TemporaryDirectory(prefix="zot-pdf-duplicate-") as tmp:
                        stored_path = pathlib.Path(tmp) / "attachment.pdf"
                        client.download_attachment(key, stored_path)
                        existing_md5 = hash_file_md5(stored_path)
                except Exception as exc:
                    raise PdfVerificationError(
                        f"Cannot verify existing attachment {key} before upload: {exc}"
                    ) from exc
            if str(existing_md5).casefold() == digest.casefold():
                duplicate = key
    fresh = client.get_item(parent_key)
    if fresh.get("version") != parent.get("version") or fresh.get("data") != parent.get("data"):
        raise PdfVerificationError("Parent reference changed during PDF verification; retry with fresh data")
    return {"md5": digest, "duplicate_key": duplicate, "warnings": warnings, "identity": identity,
            "completeness": completeness}


def verify_stored_pdf(client: Any, key: str, expected_md5: str) -> None:
    """Read uploaded bytes back through the client and compare the checksum."""
    try:
        with tempfile.TemporaryDirectory(prefix="zot-pdf-verify-") as tmp:
            path = pathlib.Path(tmp) / "attachment.pdf"
            client.download_attachment(key, path, expected_md5=expected_md5)
            if hash_file_md5(path) != expected_md5:
                raise PdfVerificationError("Uploaded PDF checksum differs from the source")
    except PdfVerificationError:
        raise
    except Exception as exc:
        raise PdfVerificationError(f"PDF attachment {key} was written but readback failed: {exc}") from exc


def verified_existing_pdf(client: Any, parent_key: str, *,
                          identity_reviews: Mapping[str, Mapping[str, Any]] | None = None,
                          completeness_reviews: Mapping[str, Mapping[str, Any]] | None = None) -> bool:
    """Check stored bytes, identity, and extent; block ambiguous existing files.

    Return False when no full text is stored. Explicitly labeled supplementary
    files and previews may accompany a full text. A file that cannot
    be downloaded or verified must be reviewed, not silently counted as valid
    or replaced with another automatic attachment.
    """
    parent = client.get_item(parent_key)
    start = 0
    stored = []
    while True:
        page = client.list_children(parent_key, limit=100, start=start)
        stored.extend(child for child in page if classify_pdf_attachment_detail(child)
                      in {"stored_imported_file", "stored_imported_url"})
        if len(page) < 100:
            break
        start += len(page)
    if not stored:
        return False
    errors = []
    verified = 0
    for child in stored:
        data = child.get("data", child)
        key = str(data.get("key") or child.get("key") or "")
        try:
            with tempfile.TemporaryDirectory(prefix="zot-pdf-audit-") as tmp:
                path = pathlib.Path(tmp) / "attachment.pdf"
                expected_md5 = data.get("md5")
                client.download_attachment(key, path, expected_md5=expected_md5)
                if expected_md5 and hash_file_md5(path).casefold() != str(expected_md5).casefold():
                    raise PdfVerificationError("Stored PDF checksum differs from attachment metadata")
                try:
                    verify_pdf_identity(path, parent)
                except (PdfIdentityConflict, PdfNotFullText):
                    raise
                except PdfVerificationError:
                    review = (identity_reviews or {}).get(key)
                    if review is None:
                        raise
                    verify_reviewed_pdf_identity(client, parent_key, path, parent, review)
                verify_pdf_completeness(path, parent, client=client, parent_key=parent_key,
                                        completeness_review=(completeness_reviews or {}).get(key))
            verified += 1
        except PdfNotFullText as exc:
            label = str(data.get("title") or "")
            if not re.match(r"(?i)^\s*(?:supplement(?:ary|al)?\b|supporting information\b|(?:first[- ]page )?preview\b)", label):
                errors.append(f"{key}: {exc}")
        except Exception as exc:
            errors.append(f"{key}: {exc}")
    if errors:
        raise PdfVerificationError("Existing PDF attachment requires review: " + "; ".join(errors))
    return bool(verified)
