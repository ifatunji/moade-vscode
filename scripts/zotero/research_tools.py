"""Zotero and TeX research tools: in-text citation translation, fuzzy section search,
quotes/notes research reports (.tex / .log), and multi-scale fractal search.

Shared implementation consumed by both the `zot.py` CLI and the Moade VS Code extension.
"""

from __future__ import annotations

import datetime as _dt
import math
import pathlib
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any, Optional

from .models import safe_str_coerce
from .translate import parse_local_bibtex_items
from .util import html_to_markdown

# ── Shared normalization & stopword helpers ──────────────────────────────────

STOPWORDS: frozenset[str] = frozenset(
    {
        "about", "above", "across", "after", "again", "against", "all", "almost",
        "alone", "along", "already", "also", "although", "always", "among", "and",
        "another", "any", "are", "around", "because", "been", "before", "being",
        "below", "between", "both", "but", "can", "cannot", "could", "did", "does",
        "doing", "done", "down", "during", "each", "either", "else", "even", "ever",
        "every", "few", "first", "for", "from", "further", "had", "has", "have",
        "having", "her", "here", "hers", "herself", "him", "himself", "his", "how",
        "however", "into", "its", "itself", "just", "less", "like", "likely", "made",
        "make", "many", "may", "might", "more", "most", "much", "must", "neither",
        "next", "nor", "not", "now", "often", "once", "one", "only", "onto", "other",
        "others", "our", "ours", "out", "over", "own", "part", "per", "perhaps",
        "rather", "really", "same", "see", "seem", "seems", "several", "shall",
        "she", "should", "show", "shows", "shown", "since", "some", "something",
        "still", "study", "such", "take", "than", "that", "the", "their", "theirs",
        "them", "themselves", "then", "there", "therefore", "these", "they", "this",
        "those", "though", "through", "thus", "too", "toward", "towards", "two",
        "under", "until", "upon", "use", "used", "using", "very", "was", "way",
        "well", "were", "what", "when", "where", "whether", "which", "while", "who",
        "whom", "whose", "why", "will", "with", "within", "without", "would", "yet",
        "your", "yours", "paper", "article", "work", "research", "analysis",
        "data", "results", "section", "table", "figure", "chapter", "note", "notes",
    }
)


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_surname(name: str) -> str:
    """Normalize an author surname for accent- and case-insensitive matching."""
    cleaned = _strip_accents(name or "").lower()
    cleaned = re.sub(r"[{}'\"`.,]", "", cleaned)
    cleaned = re.sub(r"[\s\-]+", " ", cleaned).strip()
    return cleaned


def strip_latex_and_markdown(text: str) -> str:
    """Strip common LaTeX and Markdown syntax to recover readable prose."""
    cleaned = text or ""
    cleaned = re.sub(r"(?<!\\)%[^\n]*", " ", cleaned)
    cleaned = re.sub(r"<!--[\s\S]*?-->", " ", cleaned)
    cleaned = re.sub(r"\$\$[\s\S]*?\$\$", " ", cleaned)
    cleaned = re.sub(r"\$[^$\n]*?\$", " ", cleaned)
    cleaned = re.sub(r"\\(?:cite|parencite|textcite|footcite|autocite|nocite)[A-Za-z]*\*?(?:\[[^\]]*\]){0,2}\{[^}]*\}", " ", cleaned)
    cleaned = re.sub(r"\\(?:begin|end)\{[^}]*\}", " ", cleaned)
    cleaned = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}", r" \1 ", cleaned)
    cleaned = re.sub(r"\\[A-Za-z]+\*?", " ", cleaned)
    cleaned = re.sub(r"[`*_#>\[\]{}]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def tokenize_terms(text: str, *, min_len: int = 3) -> list[str]:
    """Return normalized non-stopword content tokens from prose."""
    cleaned = _strip_accents(strip_latex_and_markdown(text)).lower()
    raw = re.findall(r"[a-z][a-z0-9'-]+", cleaned)
    tokens: list[str] = []
    for tok in raw:
        tok = tok.strip("'-")
        if len(tok) < min_len or tok in STOPWORDS:
            continue
        tokens.append(tok)
    return tokens


def extract_year(raw_date: Any) -> str:
    match = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", str(raw_date or ""))
    return match.group(1) if match else ""


def _creators_to_surnames(creators: Any) -> list[str]:
    if not isinstance(creators, Sequence) or isinstance(creators, (str, bytes)):
        return []
    authors = [
        c for c in creators
        if isinstance(c, Mapping) and str(c.get("creatorType") or "author").lower() in {"author", "editor"}
    ]
    primary = [c for c in authors if str(c.get("creatorType") or "author").lower() == "author"] or authors
    surnames: list[str] = []
    for c in primary:
        last = str(c.get("lastName") or "").strip()
        if not last:
            full = str(c.get("name") or "").strip()
            if "," in full:
                last = full.split(",", 1)[0].strip()
            elif full:
                last = full.split()[-1].strip()
        if last:
            surnames.append(last)
    return surnames


def _escape_latex(text: str) -> str:
    """Escape minimal LaTeX special characters for safe .tex report emission."""
    replacements = (
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
        ("{", r"\{"),
        ("}", r"\}"),
        ("~", r"\textasciitilde{}"),
        ("^", r"\textasciicircum{}"),
    )
    out = text or ""
    for old, new in replacements:
        out = out.replace(old, new)
    return out


# ── Record normalization (bridges .bib, local ZoteroDB, and Web API items) ───

def normalize_research_record(raw: Mapping[str, Any], *, source: str = "zotero") -> dict[str, Any]:
    """Normalize a Zotero Web API item, ZoteroDB item, or parsed BibTeX entry
    into one uniform record shape."""
    data = raw.get("data") if isinstance(raw.get("data"), Mapping) else None
    fields = raw.get("fields") if isinstance(raw.get("fields"), Mapping) else None

    if data is not None:
        title = str(data.get("title") or "").strip()
        abstract = str(data.get("abstractNote") or "").strip()
        date_val = str(data.get("date") or "").strip()
        pub = str(data.get("publicationTitle") or data.get("publisher") or data.get("bookTitle") or "").strip()
        creators = data.get("creators") or []
        raw_tags = data.get("tags") or []
        tags = [str(t.get("tag") if isinstance(t, Mapping) else t).strip() for t in raw_tags if t]
        item_type = str(data.get("itemType") or raw.get("itemType") or "document")
        doi = str(data.get("DOI") or "").strip()
        extra = str(data.get("extra") or "")
        key = str(raw.get("key") or data.get("key") or "").strip()
        citekey = str(raw.get("citekey") or data.get("citationKey") or "").strip()
    elif fields is not None:
        title = str(fields.get("title") or "").strip()
        abstract = str(fields.get("abstractNote") or "").strip()
        date_val = str(fields.get("date") or "").strip()
        pub = str(fields.get("publicationTitle") or fields.get("publisher") or fields.get("bookTitle") or "").strip()
        creators = raw.get("creators") or []
        raw_tags = raw.get("tags") or []
        tags = [str(t.get("tag") if isinstance(t, Mapping) else t).strip() for t in raw_tags if t]
        item_type = str(raw.get("itemType") or "document")
        doi = str(fields.get("DOI") or "").strip()
        extra = str(fields.get("extra") or "")
        key = str(raw.get("key") or "").strip()
        citekey = str(raw.get("citekey") or fields.get("citationKey") or "").strip()
    else:
        title = str(raw.get("title") or "").strip()
        abstract = str(raw.get("abstractNote") or raw.get("abstract") or "").strip()
        date_val = str(raw.get("date") or raw.get("year") or "").strip()
        pub = str(raw.get("publicationTitle") or raw.get("journal") or raw.get("publisher") or "").strip()
        creators = raw.get("creators") or []
        raw_tags = raw.get("tags") or raw.get("keywords") or []
        if isinstance(raw_tags, str):
            tags = [t.strip() for t in re.split(r"[,;]", raw_tags) if t.strip()]
        else:
            tags = [str(t.get("tag") if isinstance(t, Mapping) else t).strip() for t in raw_tags if t]
        item_type = str(raw.get("itemType") or raw.get("entryType") or "document")
        doi = str(raw.get("DOI") or raw.get("doi") or "").strip()
        extra = str(raw.get("extra") or "")
        key = str(raw.get("key") or raw.get("zkey") or raw.get("citekey") or "").strip()
        citekey = str(raw.get("citekey") or raw.get("citationKey") or "").strip()

    if not citekey and extra:
        m = re.search(r"(?:^|\n)Citation Key:\s*(\S+)", extra, flags=re.IGNORECASE)
        if m:
            citekey = m.group(1).strip()

    surnames = _creators_to_surnames(creators)
    if not surnames and raw.get("authors"):
        raw_authors = raw.get("authors")
        if isinstance(raw_authors, str):
            surnames = [a.strip() for a in re.split(r"\s+and\s+|,\s*|;\s*", raw_authors) if a.strip()]
        elif isinstance(raw_authors, Sequence):
            surnames = [str(a).strip() for a in raw_authors if str(a).strip()]

    year = extract_year(date_val)
    if not citekey:
        if surnames and year:
            first_slug = re.sub(r"[^a-z0-9]", "", normalize_surname(surnames[0]))
            citekey = f"{first_slug}{year}" if first_slug else key
        else:
            citekey = key or "unknown"

    # Normalize notes (may come from local DB `notes` or attached note items)
    norm_notes: list[dict[str, str]] = []
    for idx, n in enumerate(raw.get("notes") or [], start=1):
        if isinstance(n, Mapping):
            nkey = str(n.get("noteKey") or n.get("key") or f"note-{idx}")
            html_body = str(n.get("noteHtml") or n.get("note") or (n.get("data") or {}).get("note") or "")
            plain = html_to_markdown(html_body) if "<" in html_body else html_body.strip()
        else:
            nkey = f"note-{idx}"
            text_val = str(n or "")
            plain = html_to_markdown(text_val) if "<" in text_val else text_val.strip()
        if plain:
            norm_notes.append({"noteKey": nkey, "text": plain})

    collections = [str(c) for c in (raw.get("collections") or []) if c]

    return {
        "key": key or citekey,
        "citekey": citekey,
        "itemType": item_type,
        "title": title or "(untitled)",
        "authors": surnames,
        "year": year,
        "publication": pub,
        "abstract": abstract,
        "doi": doi,
        "tags": [t for t in tags if t],
        "collections": collections,
        "notes": norm_notes,
        "source": source,
    }


# ═════════════════════════════════════════════════════════════════════════════
# 1. IN-TEXT CITATION TRANSLATOR → LINKED .BIB
# ═════════════════════════════════════════════════════════════════════════════

_BIB_ENTRY_HEADER_RE = re.compile(r"@([A-Za-z][A-Za-z0-9]*)\s*[({]\s*([^,\s]+)\s*,")
_TEX_INPUT_RE = re.compile(r"(?<!\\)\\(?:input|include)\s*\{([^}]+)\}")
_TEX_BIB_RE = re.compile(r"(?<!\\)\\(?:bibliography|addbibresource)\s*\{([^}]+)\}")

# Author token: allows surnames like "Du Bois", "Bonilla-Silva", "O'Brien", "de la Cruz", "Van Dijk"
_SURNAME_PART = r"(?:(?:[Dd]e|[Dd]el|[Dd]ella|[Dd]a|[Dd]i|[Dd]u|[Ll]a|[Ll]e|[Vv]an|[Vv]on|[Dd]er|[Dd]en|[Dd]os|[Dd]as|[Ss]t\.?)\s+)*[A-Z][A-Za-z'\u2019\-]+"
_AUTHOR_CLAUSE = (
    rf"(?P<authors>{_SURNAME_PART}"
    rf"(?:(?:\s*,\s*{_SURNAME_PART})*(?:\s*,?\s*(?:and|&)\s+{_SURNAME_PART})|\s+et\s+al\.?)?)"
)
_YEAR_CLAUSE = r"(?P<year>(?:1[5-9]\d{2}|20\d{2})(?P<suffix>[a-z])?)"
_LOCATOR_CLAUSE = r"(?:(?:\s*:\s*|\s*,\s*(?:pp?\.|ch\.|sec\.|para\.|fn\.)?\s*)(?P<locator>\d+(?:\s*[-–—]\s*\d+)?))?"
_PREFIX_CLAUSE = r"(?:(?P<prefix>(?:see\s+also|see|e\.g\.|cf\.|compare|for\s+example|citing)\s*,?\s+))?"

_SINGLE_CITE_ITEM_RE = re.compile(
    rf"^\s*{_PREFIX_CLAUSE}{_AUTHOR_CLAUSE}\s*,?\s*{_YEAR_CLAUSE}{_LOCATOR_CLAUSE}\s*$"
)

# Parenthetical group: (...) containing at least one 4-digit year
_PAREN_GROUP_RE = re.compile(r"\(([^()\n]{4,240})\)")

# Narrative citation: "Ifatunji (2024)" or "Omi and Winant (2014: 12)" or "Ifatunji et al. (2024, p. 15)"
_NARRATIVE_CITE_RE = re.compile(
    rf"(?<![\\A-Za-z])(?P<authors>{_SURNAME_PART}"
    rf"(?:(?:\s*,\s*{_SURNAME_PART})*(?:\s*,?\s*(?:and|&)\s+{_SURNAME_PART})|\s+et\s+al\.?)?)"
    rf"\s*\(\s*{_YEAR_CLAUSE}{_LOCATOR_CLAUSE}\s*\)"
)


_STRING_MACRO_RE = re.compile(
    r"@string\s*[({]\s*([A-Za-z0-9_:-]+)\s*=\s*(?:\{([^}]*)\}|\"([^\"]*)\")\s*[)}]",
    re.IGNORECASE,
)


def _extract_bib_string_macros(bib_text: str) -> dict[str, str]:
    macros: dict[str, str] = {}
    for m in _STRING_MACRO_RE.finditer(bib_text):
        key = m.group(1).strip().lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        macros[key] = val
    return macros


def _expand_string_macros(raw_entry: str, macros: Mapping[str, str]) -> str:
    if not macros:
        return raw_entry

    def _repl(match: re.Match[str]) -> str:
        field_prefix = match.group(1)
        token = match.group(2).strip().lower()
        if token in macros:
            return f"{field_prefix}{{{macros[token]}}}"
        return match.group(0)

    return re.sub(r"(=\s*)([A-Za-z][A-Za-z0-9_:-]*)(?=\s*[,}])", _repl, raw_entry)


def parse_bib_entries_with_keys(bib_text: str, *, source_path: str = "") -> list[dict[str, Any]]:
    """Parse a `.bib` string retaining exact BibTeX citekeys, normalized authors,
    year, suffix, BibLaTeX date/in-text metadata, and raw BibTeX entry text.

    Each BibTeX block is parsed individually so preceding `@comment`, `@string`,
    `@preamble`, or malformed entries can never misalign subsequent citekeys.
    """
    entries: list[dict[str, Any]] = []
    macros = _extract_bib_string_macros(bib_text)

    cursor = 0
    while True:
        at_pos = bib_text.find("@", cursor)
        if at_pos < 0:
            break
        m = _BIB_ENTRY_HEADER_RE.match(bib_text, at_pos)
        if not m:
            # Handle `@comment{...}` / `@preamble{...}` / `@string{...}` without a citekey comma
            non_key_m = re.match(r"@([A-Za-z][A-Za-z0-9]*)\s*([({])", bib_text[at_pos:])
            if non_key_m:
                open_ch = non_key_m.group(2)
                close_ch = "}" if open_ch == "{" else ")"
                depth = 1
                idx = at_pos + non_key_m.end()
                while idx < len(bib_text) and depth > 0:
                    if bib_text[idx] == open_ch:
                        depth += 1
                    elif bib_text[idx] == close_ch:
                        depth -= 1
                    idx += 1
                cursor = idx
                continue
            cursor = at_pos + 1
            continue

        entry_type = m.group(1).lower()
        citekey = m.group(2).strip()
        open_idx = bib_text.find("{", at_pos)
        paren_idx = bib_text.find("(", at_pos)
        if open_idx >= 0 and (paren_idx < 0 or open_idx < paren_idx):
            open_ch, close_ch, start_idx = "{", "}", open_idx
        elif paren_idx >= 0:
            open_ch, close_ch, start_idx = "(", ")", paren_idx
        else:
            cursor = at_pos + 1
            continue
        depth = 1
        idx = start_idx + 1
        while idx < len(bib_text) and depth > 0:
            ch = bib_text[idx]
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
            idx += 1
        raw_entry = bib_text[at_pos:idx]
        cursor = idx
        if entry_type in {"comment", "preamble", "string"}:
            continue

        expanded_entry = _expand_string_macros(raw_entry, macros)
        parsed_list = parse_local_bibtex_items(expanded_entry)
        item = parsed_list[0] if parsed_list else {}

        surnames = _creators_to_surnames(item.get("creators") or [])
        year_raw = str(item.get("date") or "")
        # Also support BibLaTeX `date = {2024-05}` when `year` was omitted
        if not year_raw:
            date_m = re.search(r"\bdate\s*=\s*[\{\"]([^\}\"]+)[\}\"]", expanded_entry, flags=re.IGNORECASE)
            if date_m:
                year_raw = date_m.group(1).strip()
        year = extract_year(year_raw)

        # Check for suffix on citekey (e.g. ifatunji2024a) or year/date field
        suffix = ""
        ym = re.search(r"\b(1[5-9]\d{2}|20\d{2})([a-z])\b", year_raw)
        if ym:
            suffix = ym.group(2)
        else:
            km = re.search(rf"{re.escape(year)}([a-z])$", citekey) if year else None
            if km:
                suffix = km.group(1)

        # Inspect zot.py's deterministic in-text_* metadata if present
        intext_author_m = re.search(r"in-text_author1_last\s*=\s*[\{\"]([^\}\"]+)[\}\"]", expanded_entry, flags=re.IGNORECASE)
        if not surnames and intext_author_m:
            surnames = [intext_author_m.group(1).strip()]
        intext_year_m = re.search(r"in-text_year\s*=\s*[\{\"]([^\}\"]+)[\}\"]", expanded_entry, flags=re.IGNORECASE)
        if not year and intext_year_m:
            year = extract_year(intext_year_m.group(1))
        intext_fallback_m = re.search(r"in-text_fallback\s*=\s*[\{\"]([^\}\"]+)[\}\"]", expanded_entry, flags=re.IGNORECASE)
        intext_fallback = intext_fallback_m.group(1).strip() if intext_fallback_m else ""

        entries.append(
            {
                "citekey": citekey,
                "entryType": entry_type,
                "title": str(item.get("title") or "").strip(),
                "authors": surnames,
                "normalizedAuthors": [normalize_surname(s) for s in surnames],
                "year": year,
                "suffix": suffix,
                "inTextFallback": intext_fallback,
                "abstract": str(item.get("abstractNote") or "").strip(),
                "publication": str(item.get("publicationTitle") or item.get("publisher") or "").strip(),
                "sourcePath": source_path,
                "rawBibtex": raw_entry,
            }
        )
    return entries


def load_bib_index(bib_paths: Sequence[pathlib.Path]) -> dict[str, Any]:
    """Load and index one or more `.bib` files for fast author-year lookup."""
    entries: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    by_author_year: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for raw_path in bib_paths:
        p = pathlib.Path(raw_path).expanduser()
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for entry in parse_bib_entries_with_keys(text, source_path=str(p)):
            entries.append(entry)
            by_key[entry["citekey"]] = entry
            if entry["normalizedAuthors"] and entry["year"]:
                key_pair = (entry["normalizedAuthors"][0], entry["year"])
                by_author_year.setdefault(key_pair, []).append(entry)

    return {
        "entries": entries,
        "byKey": by_key,
        "byAuthorYear": by_author_year,
        "bibFiles": [str(pathlib.Path(p).expanduser()) for p in bib_paths if pathlib.Path(p).expanduser().is_file()],
    }


def _parse_author_list_from_citation(author_str: str) -> tuple[list[str], bool]:
    """Return `(normalized_surnames, is_et_al)` from an in-text author clause."""
    cleaned = author_str.strip()
    is_et_al = bool(re.search(r"\bet\s+al\.?$", cleaned))
    cleaned = re.sub(r"\s+et\s+al\.?$", "", cleaned).strip()
    parts = re.split(r"\s*,\s*(?:and|&)\s+|\s+(?:and|&)\s+|\s*,\s*", cleaned)
    surnames = [normalize_surname(p) for p in parts if p.strip()]
    return surnames, is_et_al


def _mask_protected_tex_regions(text: str) -> str:
    """Replace comments, math, and existing LaTeX citation commands with spaces
    of equal length so in-text citation offsets stay exact."""
    def _blank(m: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))

    masked = text
    masked = re.sub(r"(?<!\\)%[^\n]*", _blank, masked)
    masked = re.sub(r"<!--[\s\S]*?-->", _blank, masked)
    masked = re.sub(r"\$\$[\s\S]*?\$\$", _blank, masked)
    masked = re.sub(r"\$[^$\n]*?\$", _blank, masked)
    masked = re.sub(
        r"\\(?:[A-Za-z]*cite[A-Za-z]*|nocite)\*?(?:\[[^\]]*\]){0,2}\{[^}]*\}",
        _blank,
        masked,
    )
    return masked


def extract_in_text_citations(text: str) -> list[dict[str, Any]]:
    """Extract parenthetical and narrative author-year citations from prose."""
    masked = _mask_protected_tex_regions(text)
    found: list[dict[str, Any]] = []
    occupied_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in occupied_spans)

    # 1. Parenthetical citations: "(Ifatunji 2024; Omi and Winant 2014: 12)"
    for match in _PAREN_GROUP_RE.finditer(masked):
        inner = match.group(1)
        if not re.search(r"\b(?:1[5-9]\d{2}|20\d{2})[a-z]?\b", inner):
            continue
        segments = [seg.strip() for seg in inner.split(";") if seg.strip()]
        if not segments:
            continue
        parsed_segments: list[dict[str, Any]] = []
        valid_all = True
        for seg in segments:
            sm = _SINGLE_CITE_ITEM_RE.match(seg)
            if not sm:
                valid_all = False
                break
            surnames, is_et_al = _parse_author_list_from_citation(sm.group("authors"))
            if not surnames:
                valid_all = False
                break
            year_full = sm.group("year")
            suffix = sm.group("suffix") or ""
            year_num = year_full[:4]
            parsed_segments.append(
                {
                    "raw": seg,
                    "prefix": (sm.group("prefix") or "").strip(),
                    "authors": surnames,
                    "etAl": is_et_al,
                    "year": year_num,
                    "suffix": suffix,
                    "locator": (sm.group("locator") or "").strip(),
                }
            )
        if not valid_all or not parsed_segments:
            continue
        start, end = match.start(), match.end()
        occupied_spans.append((start, end))
        found.append(
            {
                "kind": "parenthetical",
                "start": start,
                "end": end,
                "raw": text[start:end],
                "items": parsed_segments,
            }
        )

    # 2. Narrative citations: "Ifatunji (2024)" or "Omi and Winant (2014, p. 15)"
    for match in _NARRATIVE_CITE_RE.finditer(masked):
        start, end = match.start(), match.end()
        if _overlaps(start, end):
            continue
        surnames, is_et_al = _parse_author_list_from_citation(match.group("authors"))
        if not surnames:
            continue
        # Guard against non-author title-case words followed by a year in parens
        if len(surnames) == 1 and surnames[0] in {
            "in", "since", "after", "before", "during", "between", "from", "until",
            "table", "figure", "section", "chapter", "appendix", "census", "survey",
            "spring", "summer", "fall", "winter", "january", "february", "march",
            "april", "may", "june", "july", "august", "september", "october",
            "november", "december",
        }:
            continue
        year_full = match.group("year")
        suffix = match.group("suffix") or ""
        year_num = year_full[:4]
        occupied_spans.append((start, end))
        found.append(
            {
                "kind": "narrative",
                "start": start,
                "end": end,
                "raw": text[start:end],
                "items": [
                    {
                        "raw": text[start:end],
                        "prefix": "",
                        "authors": surnames,
                        "etAl": is_et_al,
                        "year": year_num,
                        "suffix": suffix,
                        "locator": (match.group("locator") or "").strip(),
                    }
                ],
            }
        )

    found.sort(key=lambda item: item["start"])
    return found


def resolve_single_citation(
    item: Mapping[str, Any],
    bib_index: Mapping[str, Any],
) -> dict[str, Any]:
    """Resolve one parsed author-year citation item against a loaded bib index."""
    authors: list[str] = list(item.get("authors") or [])
    year = str(item.get("year") or "")
    suffix = str(item.get("suffix") or "")
    is_et_al = bool(item.get("etAl"))

    if not authors or not year:
        return {"status": "unresolved", "candidates": [], "citekey": None}

    by_ay = bib_index.get("byAuthorYear") or {}
    candidates = list(by_ay.get((authors[0], year), []))

    # Fallback: fuzzy surname match on same year (handles hyphen/prefix differences)
    if not candidates:
        for (entry_a1, entry_y), bucket in by_ay.items():
            if entry_y != year:
                continue
            if SequenceMatcher(None, authors[0], entry_a1).ratio() >= 0.86:
                candidates.extend(bucket)

    if not candidates:
        return {"status": "unresolved", "candidates": [], "citekey": None}

    # Narrow by secondary authors when specified
    if len(authors) > 1:
        narrowed = [
            c for c in candidates
            if len(c.get("normalizedAuthors") or []) >= len(authors)
            and all(
                c["normalizedAuthors"][idx] == authors[idx]
                or SequenceMatcher(None, c["normalizedAuthors"][idx], authors[idx]).ratio() >= 0.85
                for idx in range(len(authors))
            )
        ]
        if narrowed:
            candidates = narrowed
    elif is_et_al:
        narrowed = [c for c in candidates if len(c.get("normalizedAuthors") or []) >= 3]
        if narrowed:
            candidates = narrowed
    else:
        # Prefer single-author entry when citation names 1 author without "et al."
        exact_single = [c for c in candidates if len(c.get("normalizedAuthors") or []) == 1]
        if len(exact_single) == 1:
            candidates = exact_single

    if suffix and len(candidates) > 1:
        suffixed = [
            c for c in candidates
            if c.get("suffix") == suffix or str(c.get("citekey") or "").endswith(f"{year}{suffix}")
        ]
        if suffixed:
            candidates = suffixed

    if len(candidates) == 1:
        return {
            "status": "exact",
            "citekey": candidates[0]["citekey"],
            "entry": candidates[0],
            "candidates": [candidates[0]["citekey"]],
        }

    return {
        "status": "ambiguous",
        "citekey": None,
        "candidates": [c["citekey"] for c in candidates],
    }


def _format_locator_opt(locator: str) -> str:
    if not locator:
        return ""
    clean = locator.strip()
    if re.match(r"^(?:pp?\.|ch\.|sec\.|para\.|fn\.)", clean, flags=re.IGNORECASE):
        return f"[{clean}]"
    prefix = "pp. " if re.search(r"[-–—]", clean) else "p. "
    return f"[{prefix}{clean}]"


def format_converted_citation(
    citation: Mapping[str, Any],
    resolutions: Sequence[Mapping[str, Any]],
    *,
    parencite_cmd: str = "parencite",
    textcite_cmd: str = "textcite",
) -> Optional[str]:
    """Format a fully resolved citation into LaTeX; returns None if any part is unresolved/ambiguous."""
    if not resolutions or any(r.get("status") != "exact" or not r.get("citekey") for r in resolutions):
        return None

    items = citation.get("items") or []
    kind = citation.get("kind")

    if kind == "narrative":
        key = resolutions[0]["citekey"]
        loc_opt = _format_locator_opt(items[0].get("locator", ""))
        return f"\\{textcite_cmd}{loc_opt}{{{key}}}"

    # Parenthetical
    if len(items) == 1:
        key = resolutions[0]["citekey"]
        prefix = items[0].get("prefix", "").strip()
        loc_opt = _format_locator_opt(items[0].get("locator", ""))
        if prefix and loc_opt:
            return f"\\{parencite_cmd}[{prefix}]{loc_opt}{{{key}}}"
        if prefix:
            return f"\\{parencite_cmd}[{prefix}][]{{{key}}}"
        return f"\\{parencite_cmd}{loc_opt}{{{key}}}"

    # Multiple citations in one parenthetical
    has_per_item_opts = any(it.get("prefix") or it.get("locator") for it in items)
    if not has_per_item_opts:
        keys = ",".join(r["citekey"] for r in resolutions)
        return f"\\{parencite_cmd}{{{keys}}}"

    multi_cmd = f"{parencite_cmd}s" if not parencite_cmd.endswith("s") else parencite_cmd
    chunks: list[str] = []
    for it, res in zip(items, resolutions, strict=True):
        prefix = it.get("prefix", "").strip()
        loc_opt = _format_locator_opt(it.get("locator", ""))
        if prefix and loc_opt:
            chunks.append(f"[{prefix}]{loc_opt}{{{res['citekey']}}}")
        elif prefix:
            chunks.append(f"[{prefix}][]{{{res['citekey']}}}")
        else:
            chunks.append(f"{loc_opt}{{{res['citekey']}}}")
    return f"\\{multi_cmd}" + "".join(chunks)


def discover_tex_tree(root_file: pathlib.Path) -> dict[str, list[pathlib.Path]]:
    """Recursively discover `.tex` files via `\\input`/`\\include` and linked `.bib`
    files via `\\bibliography`/`\\addbibresource`, safely avoiding cycles."""
    root = pathlib.Path(root_file).expanduser().resolve()
    tex_files: list[pathlib.Path] = []
    bib_files: list[pathlib.Path] = []
    seen_tex: set[pathlib.Path] = set()
    seen_bib: set[pathlib.Path] = set()

    def _visit(current: pathlib.Path) -> None:
        resolved = current.resolve()
        if resolved in seen_tex or not resolved.is_file():
            return
        seen_tex.add(resolved)
        tex_files.append(resolved)
        text = resolved.read_text(encoding="utf-8", errors="replace")
        # Strip comments before scanning directives
        uncommented = re.sub(r"(?<!\\)%[^\n]*", "", text)

        for bm in _TEX_BIB_RE.finditer(uncommented):
            for raw_ref in bm.group(1).split(","):
                ref = raw_ref.strip()
                if not ref:
                    continue
                candidate = resolved.parent / ref
                if not candidate.suffix:
                    candidate = candidate.with_suffix(".bib")
                if not candidate.is_file():
                    candidate = root.parent / (ref if pathlib.Path(ref).suffix else f"{ref}.bib")
                if candidate.is_file():
                    c_res = candidate.resolve()
                    if c_res not in seen_bib:
                        seen_bib.add(c_res)
                        bib_files.append(c_res)

        for im in _TEX_INPUT_RE.finditer(uncommented):
            ref = im.group(1).strip()
            if not ref:
                continue
            candidates = [resolved.parent / ref, root.parent / ref]
            if not pathlib.Path(ref).suffix:
                candidates.extend(
                    [resolved.parent / f"{ref}.tex", root.parent / f"{ref}.tex"]
                )
            for cand in candidates:
                if cand.is_file():
                    _visit(cand)
                    break

    _visit(root)
    return {"tex_files": tex_files, "bib_files": bib_files}


def translate_citations_in_text(
    text: str,
    bib_index: Mapping[str, Any],
    *,
    parencite_cmd: str = "parencite",
    textcite_cmd: str = "textcite",
) -> dict[str, Any]:
    """Translate all unambiguously resolved in-text citations in `text`."""
    extracted = extract_in_text_citations(text)
    replacements: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []

    for cite in extracted:
        resolutions = [resolve_single_citation(it, bib_index) for it in cite["items"]]
        latex = format_converted_citation(
            cite,
            resolutions,
            parencite_cmd=parencite_cmd,
            textcite_cmd=textcite_cmd,
        )
        if latex is not None:
            replacements.append(
                {
                    "start": cite["start"],
                    "end": cite["end"],
                    "raw": cite["raw"],
                    "latex": latex,
                    "kind": cite["kind"],
                    "citekeys": [r["citekey"] for r in resolutions],
                }
            )
        else:
            has_ambig = any(r["status"] == "ambiguous" for r in resolutions)
            bucket = ambiguous if has_ambig else unresolved
            bucket.append(
                {
                    "start": cite["start"],
                    "end": cite["end"],
                    "raw": cite["raw"],
                    "kind": cite["kind"],
                    "details": [
                        {
                            "raw": it["raw"],
                            "status": res["status"],
                            "candidates": res.get("candidates", []),
                        }
                        for it, res in zip(cite["items"], resolutions, strict=True)
                    ],
                }
            )

    # Apply replacements from back to front so offsets stay valid
    converted = text
    for rep in reversed(replacements):
        converted = converted[: rep["start"]] + rep["latex"] + converted[rep["end"] :]

    return {
        "original": text,
        "converted": converted,
        "changed": converted != text,
        "total_detected": len(extracted),
        "translated_count": len(replacements),
        "ambiguous_count": len(ambiguous),
        "unresolved_count": len(unresolved),
        "replacements": replacements,
        "ambiguous": ambiguous,
        "unresolved": unresolved,
    }


def translate_tex_tree(
    root_tex: pathlib.Path,
    *,
    bib_paths: Optional[Sequence[pathlib.Path]] = None,
    apply: bool = False,
    parencite_cmd: str = "parencite",
    textcite_cmd: str = "textcite",
    fallback_lookup: Optional[Callable[[Mapping[str, Any]], Optional[dict[str, Any]]]] = None,
    append_bib_path: Optional[pathlib.Path] = None,
) -> dict[str, Any]:
    """Recursively translate in-text citations across a `.tex` document tree
    and optionally append newly resolved Zotero BibTeX entries to a linked `.bib`."""
    tree = discover_tex_tree(root_tex)
    all_bibs: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for p in list(bib_paths or []) + list(tree["bib_files"]):
        res = pathlib.Path(p).expanduser().resolve()
        if res.is_file() and res not in seen:
            seen.add(res)
            all_bibs.append(res)

    # If no explicit/directive .bib found, check sibling .bib files in root directory
    if not all_bibs:
        root_dir = pathlib.Path(root_tex).expanduser().resolve().parent
        for cand in sorted(root_dir.glob("*.bib")):
            if cand.is_file():
                all_bibs.append(cand.resolve())

    bib_index = load_bib_index(all_bibs)
    added_bib_entries: list[dict[str, Any]] = []

    file_reports: list[dict[str, Any]] = []
    total_detected = 0
    total_translated = 0
    total_ambiguous = 0
    total_unresolved = 0

    for tex_path in tree["tex_files"]:
        text = tex_path.read_text(encoding="utf-8", errors="replace")
        result = translate_citations_in_text(
            text,
            bib_index,
            parencite_cmd=parencite_cmd,
            textcite_cmd=textcite_cmd,
        )

        # Optional Zotero fallback lookup for unresolved items
        if fallback_lookup and result["unresolved"]:
            new_entries_found = False
            for unres in result["unresolved"]:
                for detail in unres.get("details") or []:
                    if detail.get("status") != "unresolved":
                        continue
                    sm = _SINGLE_CITE_ITEM_RE.match(detail.get("raw", ""))
                    if not sm:
                        continue
                    surnames, is_et_al = _parse_author_list_from_citation(sm.group("authors"))
                    probe = {
                        "authors": surnames,
                        "etAl": is_et_al,
                        "year": sm.group("year")[:4],
                        "suffix": sm.group("suffix") or "",
                    }
                    fetched = fallback_lookup(probe)
                    if fetched and fetched.get("citekey") and fetched["citekey"] not in bib_index["byKey"]:
                        bib_index["entries"].append(fetched)
                        bib_index["byKey"][fetched["citekey"]] = fetched
                        if fetched.get("normalizedAuthors") and fetched.get("year"):
                            bib_index["byAuthorYear"].setdefault(
                                (fetched["normalizedAuthors"][0], fetched["year"]), []
                            ).append(fetched)
                        added_bib_entries.append(fetched)
                        new_entries_found = True
            if new_entries_found:
                result = translate_citations_in_text(
                    text,
                    bib_index,
                    parencite_cmd=parencite_cmd,
                    textcite_cmd=textcite_cmd,
                )

        if apply and result["changed"]:
            tex_path.write_text(result["converted"], encoding="utf-8")

        total_detected += result["total_detected"]
        total_translated += result["translated_count"]
        total_ambiguous += result["ambiguous_count"]
        total_unresolved += result["unresolved_count"]

        file_reports.append(
            {
                "file": str(tex_path),
                "changed": result["changed"],
                "applied": bool(apply and result["changed"]),
                "total_detected": result["total_detected"],
                "translated_count": result["translated_count"],
                "ambiguous_count": result["ambiguous_count"],
                "unresolved_count": result["unresolved_count"],
                "replacements": result["replacements"],
                "ambiguous": result["ambiguous"],
                "unresolved": result["unresolved"],
            }
        )

    bib_appended_to = None
    if apply and added_bib_entries:
        target_bib = append_bib_path or (all_bibs[0] if all_bibs else None)
        if target_bib is not None:
            target_path = pathlib.Path(target_bib).expanduser()
            existing = target_path.read_text(encoding="utf-8", errors="replace") if target_path.is_file() else ""
            blocks = [e["rawBibtex"].strip() for e in added_bib_entries if e.get("rawBibtex")]
            if blocks:
                sep = "\n\n" if existing.strip() else ""
                target_path.write_text(existing.rstrip() + sep + "\n\n".join(blocks) + "\n", encoding="utf-8")
                bib_appended_to = str(target_path)

    return {
        "root_file": str(pathlib.Path(root_tex).expanduser().resolve()),
        "tex_files": [str(p) for p in tree["tex_files"]],
        "bib_files": bib_index["bibFiles"],
        "bib_entries_loaded": len(bib_index["entries"]),
        "applied": bool(apply),
        "summary": {
            "files_scanned": len(file_reports),
            "total_detected": total_detected,
            "translated": total_translated,
            "ambiguous": total_ambiguous,
            "unresolved": total_unresolved,
            "bib_entries_added": len(added_bib_entries),
            "bib_appended_to": bib_appended_to,
        },
        "files": file_reports,
    }


# ═════════════════════════════════════════════════════════════════════════════
# 2. FUZZY SECTION SEARCH → ZOTERO CITATIONS, NOTES & QUOTES
# ═════════════════════════════════════════════════════════════════════════════

def extract_salient_terms(text: str, *, max_terms: int = 18) -> dict[str, Any]:
    """Extract weighted keywords, bigrams, author/year clues, and phrases from
    a selected paragraph or section."""
    plain = strip_latex_and_markdown(text)
    tokens = tokenize_terms(plain)
    counts = Counter(tokens)
    top_terms = [term for term, _ in counts.most_common(max_terms)]

    # Bigrams capture domain compounds ("racial capitalism", "skin color", "upper echelons")
    bigrams: Counter[str] = Counter()
    for a, b in zip(tokens, tokens[1:], strict=False):
        if a != b:
            bigrams[f"{a} {b}"] += 1
    top_bigrams = [bg for bg, _ in bigrams.most_common(10)]

    years = sorted(set(re.findall(r"\b(?:1[5-9]\d{2}|20\d{2})\b", plain)))
    # Capitalized surnames / concepts (length >= 3, not at sentence start only)
    proper_cues = sorted(
        {
            normalize_surname(m.group(0))
            for m in re.finditer(r"\b[A-Z][a-z]{2,}(?:-[A-Z][a-z]{2,})?\b", plain)
            if normalize_surname(m.group(0)) not in STOPWORDS
        }
    )[:20]

    return {
        "plain_preview": plain[:240],
        "terms": top_terms,
        "term_weights": {t: counts[t] for t in top_terms},
        "bigrams": top_bigrams,
        "years": years,
        "proper_cues": proper_cues,
    }


def extract_quotes_from_text(plain_text: str) -> list[dict[str, Optional[str]]]:
    """Extract direct quotes and optional explicit page locators from note text.
    Never invents page numbers when none are present in the source note."""
    quotes: list[dict[str, Optional[str]]] = []
    seen: set[str] = set()
    locator_after_re = re.compile(r"^\s*(?:\(\s*)?(?:pp?\.\s*(\d+(?:\s*[-–—]\s*\d+)?))\s*\)?", re.IGNORECASE)

    # 1. Markdown blockquotes (> ...)
    for block in re.finditer(r"(?:^|\n)((?:>[ \t]*[^\n]+(?:\n|$))+)", plain_text):
        body = re.sub(r"(?m)^>[ \t]*", "", block.group(1)).strip()
        if len(body) < 15:
            continue
        page_m = re.search(r"\b(pp?\.\s*\d+(?:\s*[-–—]\s*\d+)?)\b", body, flags=re.IGNORECASE)
        key = body.lower()
        if key not in seen:
            seen.add(key)
            quotes.append({"quote": body, "page": page_m.group(1) if page_m else None})

    # 2. Inline double-quoted passages (>= 20 chars)
    for m in re.finditer(r"[\"“]([^\"”\n]{20,600})[\"”]", plain_text):
        body = m.group(1).strip()
        key = body.lower()
        if key in seen:
            continue
        after = plain_text[m.end() : m.end() + 40]
        lm = locator_after_re.match(after)
        page = f"p. {lm.group(1)}" if lm else None
        seen.add(key)
        quotes.append({"quote": body, "page": page})

    return quotes


def score_record_for_section(
    profile: Mapping[str, Any],
    record: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute a deterministic multi-signal fuzzy relevance score for a record."""
    terms: list[str] = list(profile.get("terms") or [])
    weights: Mapping[str, int] = profile.get("term_weights") or {}
    bigrams: list[str] = list(profile.get("bigrams") or [])
    years: set[str] = set(profile.get("years") or [])
    proper_cues: set[str] = set(profile.get("proper_cues") or [])

    title_text = str(record.get("title") or "")
    abstract_text = str(record.get("abstract") or "")
    tags_text = " ".join(record.get("tags") or [])
    pub_text = str(record.get("publication") or "")
    notes_list = record.get("notes") or []

    title_tokens = set(tokenize_terms(title_text))
    abstract_tokens = set(tokenize_terms(abstract_text))
    tag_tokens = set(tokenize_terms(tags_text))
    pub_tokens = set(tokenize_terms(pub_text))
    all_note_text = "\n".join(str(n.get("text") or "") for n in notes_list)
    note_tokens = set(tokenize_terms(all_note_text))

    norm_authors = {normalize_surname(a) for a in (record.get("authors") or []) if a}

    score = 0.0
    matched_terms: list[str] = []
    reasons: list[str] = []

    total_weight = sum(weights.get(t, 1) for t in terms) or 1
    weighted_hits = 0.0

    for t in terms:
        w = float(weights.get(t, 1))
        hit_score = 0.0
        if t in title_tokens:
            hit_score = max(hit_score, 1.0)
        if t in tag_tokens:
            hit_score = max(hit_score, 0.85)
        if t in abstract_tokens:
            hit_score = max(hit_score, 0.70)
        if t in note_tokens:
            hit_score = max(hit_score, 0.75)
        if t in pub_tokens:
            hit_score = max(hit_score, 0.45)

        # Fuzzy stem/prefix match when exact token missed
        if hit_score == 0.0 and len(t) >= 5:
            prefix = t[:5]
            if any(cand.startswith(prefix) for cand in title_tokens):
                hit_score = 0.55
            elif any(cand.startswith(prefix) for cand in abstract_tokens | note_tokens):
                hit_score = 0.35

        if hit_score > 0.0:
            matched_terms.append(t)
            weighted_hits += w * hit_score

    score += (weighted_hits / total_weight) * 60.0

    # Bigram phrase bonus
    lower_blob = _strip_accents(f"{title_text} {abstract_text} {tags_text} {all_note_text}").lower()
    matched_bigrams = [bg for bg in bigrams if bg in lower_blob]
    if matched_bigrams:
        score += min(20.0, len(matched_bigrams) * 5.0)
        reasons.append(f"phrases: {', '.join(matched_bigrams[:3])}")

    # Author/year cue bonus
    author_hits = sorted(norm_authors & proper_cues)
    if author_hits:
        score += 15.0
        reasons.append(f"author cue: {', '.join(author_hits)}")
        if record.get("year") and record["year"] in years:
            score += 10.0
            reasons.append(f"year cue: {record['year']}")

    # Title fuzzy alignment with query preview
    preview = str(profile.get("plain_preview") or "")
    if preview and title_text:
        seq = SequenceMatcher(None, _strip_accents(title_text).lower(), _strip_accents(preview[:300]).lower()).ratio()
        score += seq * 12.0

    # Collect matching notes and quotes
    matching_notes: list[dict[str, Any]] = []
    matching_quotes: list[dict[str, Any]] = []
    matched_set = set(matched_terms)
    for n in notes_list:
        ntext = str(n.get("text") or "")
        ntoks = set(tokenize_terms(ntext))
        overlap = sorted(ntoks & (matched_set or set(terms)))
        if overlap:
            matching_notes.append(
                {
                    "noteKey": n.get("noteKey", ""),
                    "matchedTerms": overlap[:8],
                    "excerpt": ntext[:360] + ("..." if len(ntext) > 360 else ""),
                }
            )
            for q in extract_quotes_from_text(ntext):
                qtoks = set(tokenize_terms(q["quote"] or ""))
                if qtoks & (matched_set or set(terms)):
                    matching_quotes.append(q)

    if matching_notes:
        score += min(10.0, len(matching_notes) * 3.0)
        reasons.append(f"{len(matching_notes)} matching note(s)")
    if matching_quotes:
        score += min(8.0, len(matching_quotes) * 4.0)
        reasons.append(f"{len(matching_quotes)} matching quote(s)")

    if matched_terms and not reasons:
        reasons.append(f"terms: {', '.join(matched_terms[:5])}")

    return {
        "score": round(score, 2),
        "key": record["key"],
        "citekey": record["citekey"],
        "title": record["title"],
        "authors": record["authors"],
        "year": record["year"],
        "publication": record["publication"],
        "itemType": record["itemType"],
        "suggested_latex": f"\\parencite{{{record['citekey']}}}",
        "matched_terms": matched_terms[:12],
        "matched_bigrams": matched_bigrams[:6],
        "matching_notes": matching_notes[:5],
        "matching_quotes": matching_quotes[:5],
        "reasons": reasons,
        "source": record.get("source", "zotero"),
    }


def fuzzy_search_corpus(
    section_text: str,
    records: Sequence[Mapping[str, Any]],
    *,
    limit: int = 15,
    min_score: float = 4.0,
) -> dict[str, Any]:
    """Fuzzy-search a collection of normalized Zotero/BibTeX records for a
    selected paragraph or section."""
    profile = extract_salient_terms(section_text)
    scored = [score_record_for_section(profile, rec) for rec in records]
    ranked = [r for r in scored if r["score"] >= min_score]
    ranked.sort(key=lambda r: (-r["score"], r["title"].lower()))
    top = ranked[: max(1, limit)]
    return {
        "query_profile": profile,
        "corpus_size": len(records),
        "match_count": len(top),
        "results": top,
    }


def format_fuzzy_search_txt(result: Mapping[str, Any]) -> str:
    """Format fuzzy section-search results as a readable `.txt` research memo."""
    profile = result.get("query_profile") or {}
    results = result.get("results") or []
    lines = [
        "MOADE FUZZY SECTION SEARCH REPORT",
        "=" * 60,
        f"Generated: {_dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Corpus searched: {result.get('corpus_size', 0)} record(s)",
        f"Matches returned: {len(results)}",
        f"Salient terms: {', '.join(profile.get('terms') or [])}",
    ]
    if profile.get("bigrams"):
        lines.append(f"Key phrases: {', '.join(profile['bigrams'][:6])}")
    lines.append("")

    if not results:
        lines.append("No relevant records matched the selected passage.")
        return "\n".join(lines) + "\n"

    for idx, hit in enumerate(results, start=1):
        authors = ", ".join(hit.get("authors") or []) or "Unknown"
        year = hit.get("year") or "n.d."
        lines.append(f"[{idx}] {authors} ({year}). {hit.get('title', '(untitled)')}")
        lines.append(f"    Score: {hit['score']} | Cite: {hit['suggested_latex']} | Key: {hit['key']} ({hit.get('source', 'zotero')})")
        if hit.get("publication"):
            lines.append(f"    Venue: {hit['publication']}")
        if hit.get("reasons"):
            lines.append(f"    Why: {'; '.join(hit['reasons'])}")
        for q in hit.get("matching_quotes") or []:
            loc = f" ({q['page']})" if q.get("page") else ""
            lines.append(f"    Quote{loc}: \"{q['quote']}\"")
        for n in hit.get("matching_notes") or []:
            lines.append(f"    Note [{n.get('noteKey', '')}]: {n.get('excerpt', '')}")
        lines.append("")

    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════════════
# 3. QUOTES & NOTES RESEARCH REPORT (.tex / .log)
# ═════════════════════════════════════════════════════════════════════════════

def build_quotes_notes_dataset(
    records: Sequence[Mapping[str, Any]],
    *,
    query: Optional[str] = None,
) -> dict[str, Any]:
    """Assemble structured quotes and analytical notes across normalized records."""
    query_tokens = set(tokenize_terms(query)) if query else set()
    entries: list[dict[str, Any]] = []
    total_quotes = 0
    total_notes = 0

    for rec in records:
        notes_out: list[dict[str, Any]] = []
        quotes_out: list[dict[str, Any]] = []
        for n in rec.get("notes") or []:
            body = str(n.get("text") or "").strip()
            if not body:
                continue
            if query_tokens:
                ntoks = set(tokenize_terms(body)) | set(tokenize_terms(rec.get("title", "")))
                if not (ntoks & query_tokens):
                    continue
            extracted_q = extract_quotes_from_text(body)
            for q in extracted_q:
                quotes_out.append(
                    {
                        "noteKey": n.get("noteKey", ""),
                        "quote": q["quote"],
                        "page": q.get("page"),
                    }
                )
            notes_out.append({"noteKey": n.get("noteKey", ""), "text": body})

        if not notes_out and not quotes_out:
            continue

        total_quotes += len(quotes_out)
        total_notes += len(notes_out)
        entries.append(
            {
                "key": rec["key"],
                "citekey": rec["citekey"],
                "title": rec["title"],
                "authors": rec["authors"],
                "year": rec["year"],
                "publication": rec["publication"],
                "doi": rec.get("doi", ""),
                "quotes": quotes_out,
                "notes": notes_out,
            }
        )

    return {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "query": query or "",
        "item_count": len(entries),
        "quote_count": total_quotes,
        "note_count": total_notes,
        "items": entries,
    }


def format_quotes_notes_report(
    dataset: Mapping[str, Any],
    *,
    fmt: str = "tex",
    title: Optional[str] = None,
) -> str:
    """Render a quotes-and-notes dataset as `.tex` or `.log`."""
    fmt_clean = fmt.lower().strip().lstrip(".")
    items = dataset.get("items") or []
    report_title = title or (
        f"Zotero Quotes and Notes: {dataset['query']}" if dataset.get("query") else "Zotero Quotes and Notes Report"
    )

    if fmt_clean == "log":
        lines = [
            f"=== {report_title} ===",
            f"Generated: {dataset.get('generated_at', '')}",
            f"Items: {dataset.get('item_count', 0)} | Quotes: {dataset.get('quote_count', 0)} | Notes: {dataset.get('note_count', 0)}",
            "",
        ]
        if not items:
            lines.append("No matching notes or quotes found.")
            return "\n".join(lines) + "\n"
        for idx, item in enumerate(items, start=1):
            authors = ", ".join(item.get("authors") or []) or "Unknown"
            year = item.get("year") or "n.d."
            lines.append(f"[{idx}] {authors} ({year}). {item['title']}")
            lines.append(f"    Key: {item['key']} | Citekey: {item['citekey']}" + (f" | DOI: {item['doi']}" if item.get("doi") else ""))
            if item.get("quotes"):
                lines.append("    -- QUOTES --")
                for q_idx, q in enumerate(item["quotes"], start=1):
                    loc = f" [{q['page']}]" if q.get("page") else " [page unrecorded]"
                    lines.append(f"      Q{q_idx}{loc} (note {q['noteKey']}): \"{q['quote']}\"")
            if item.get("notes"):
                lines.append("    -- NOTES --")
                for n_idx, n in enumerate(item["notes"], start=1):
                    lines.append(f"      N{n_idx} ({n['noteKey']}):")
                    for nl in n["text"].splitlines():
                        lines.append(f"        {nl}")
            lines.append("")
        return "\n".join(lines)

    # Default: `.tex`
    lines = [
        f"% {report_title}",
        f"% Generated: {dataset.get('generated_at', '')}",
        f"% Items: {dataset.get('item_count', 0)} | Quotes: {dataset.get('quote_count', 0)} | Notes: {dataset.get('note_count', 0)}",
        "",
        f"\\section{{{_escape_latex(report_title)}}}",
        "",
    ]
    if not items:
        lines.append("% No matching notes or quotes found.")
        return "\n".join(lines) + "\n"

    for item in items:
        authors = ", ".join(item.get("authors") or []) or "Unknown"
        year = item.get("year") or "n.d."
        heading = f"{authors} ({year}): {item['title']}"
        lines.append(f"\\subsection{{{_escape_latex(heading)}}}")
        lines.append(f"% Zotero key: {item['key']} | citekey: {item['citekey']}")
        lines.append("")
        for q in item.get("quotes") or []:
            loc_opt = f"[{_escape_latex(q['page'])}]" if q.get("page") else ""
            lines.append("% @quote:start")
            lines.append("\\begin{quote}")
            lines.append(_escape_latex(q["quote"] or ""))
            lines.append(f"\\end{{quote}}\\parencite{loc_opt}{{{item['citekey']}}}")
            lines.append("% @quote:end")
            lines.append("")
        for n in item.get("notes") or []:
            lines.append(f"% @note:start ({n['noteKey']})")
            lines.append(_escape_latex(n["text"]))
            lines.append("% @note:end")
            lines.append("")

    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════════════
# 4. FRACTAL MULTI-SCALE SEARCH FOR 'z
# ═════════════════════════════════════════════════════════════════════════════

def _record_term_vector(record: Mapping[str, Any]) -> dict[str, float]:
    """Build a weighted term-frequency vector across title, tags, abstract, and notes."""
    vec: Counter[str] = Counter()
    for t in tokenize_terms(record.get("title", "")):
        vec[t] += 3.0
    for tag in record.get("tags") or []:
        for t in tokenize_terms(tag):
            vec[t] += 2.5
    for t in tokenize_terms(record.get("abstract", "")):
        vec[t] += 1.2
    for n in record.get("notes") or []:
        for t in tokenize_terms(n.get("text", "")):
            vec[t] += 1.0
    return dict(vec)


def _cosine_similarity(vec_a: Mapping[str, float], vec_b: Mapping[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = sum(val * vec_b.get(k, 0.0) for k, val in vec_a.items())
    if dot <= 0.0:
        return 0.0
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _compute_centroid(vectors: Sequence[Mapping[str, float]]) -> dict[str, float]:
    acc: Counter[str] = Counter()
    if not vectors:
        return {}
    for vec in vectors:
        for k, v in vec.items():
            acc[k] += v
    n = float(len(vectors))
    return {k: v / n for k, v in acc.items()}


def _distinctive_labels(
    branch_vectors: Sequence[Mapping[str, float]],
    parent_centroid: Mapping[str, float],
    *,
    exclude: set[str],
    top_k: int = 3,
) -> list[str]:
    """Select the terms that distinguish this branch most strongly from its parent."""
    centroid = _compute_centroid(branch_vectors)
    scored: list[tuple[float, str]] = []
    for term, weight in centroid.items():
        if term in exclude:
            continue
        parent_w = parent_centroid.get(term, 0.0)
        lift = weight - 0.55 * parent_w
        scored.append((lift, term))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    labels = [t for _, t in scored[:top_k]]
    if not labels:
        fallback = sorted(centroid.items(), key=lambda pair: (-pair[1], pair[0]))
        labels = [t for t, _ in fallback[:top_k]]
    return labels


def _partition_deterministic(
    indices: Sequence[int],
    vectors: Sequence[dict[str, float]],
    k: int,
) -> list[list[int]]:
    """Deterministic farthest-first cosine medoid partitioning (reproducible across runs)."""
    if len(indices) <= k:
        return [[idx] for idx in indices]

    # Pick first pivot: item with lowest average similarity to the rest (most distinct anchor)
    # Tie-break by index for complete determinism.
    pivots: list[int] = [indices[0]]
    while len(pivots) < k:
        best_idx = None
        best_min_dist = -1.0
        for cand in indices:
            if cand in pivots:
                continue
            min_dist = min(1.0 - _cosine_similarity(vectors[cand], vectors[p]) for p in pivots)
            if min_dist > best_min_dist:
                best_min_dist = min_dist
                best_idx = cand
        if best_idx is None:
            break
        pivots.append(best_idx)

    # 2 iterations of centroid refinement for cleaner clusters
    assignments: list[list[int]] = [[] for _ in pivots]
    centroids: list[dict[str, float]] = [vectors[p] for p in pivots]
    for _ in range(2):
        assignments = [[] for _ in pivots]
        for idx in indices:
            best_c = 0
            best_sim = -1.0
            for c_i, cent in enumerate(centroids):
                sim = _cosine_similarity(vectors[idx], cent)
                if sim > best_sim:
                    best_sim = sim
                    best_c = c_i
            assignments[best_c].append(idx)
        centroids = [
            _compute_centroid([vectors[i] for i in grp]) if grp else centroids[c_i]
            for c_i, grp in enumerate(assignments)
        ]

    return [grp for grp in assignments if grp]


def fractal_search_corpus(
    query: str,
    records: Sequence[Mapping[str, Any]],
    *,
    max_depth: int = 3,
    branching: int = 3,
    min_cluster_size: int = 4,
    limit: int = 30,
) -> dict[str, Any]:
    """Multi-scale self-similar ('fractal') search over a Zotero/bibliography corpus.

    At scale 0, retrieves the query neighborhood. At scales 1..max_depth,
    recursively applies the same cosine-partition + salience-labeling operator
    to reveal nested conceptual clusters, cross-scale bridge works, and
    multi-scale persistence scores.
    """
    profile = extract_salient_terms(query, max_terms=16)
    query_terms = set(profile["terms"])
    scored_pool = [score_record_for_section(profile, rec) for rec in records]

    # Pair each record with its macro score
    paired = [
        (rec, hit)
        for rec, hit in zip(records, scored_pool, strict=True)
        if hit["score"] > 0.0
    ]
    paired.sort(key=lambda pair: (-pair[1]["score"], pair[0]["title"].lower()))
    selected = paired[: max(1, limit)]

    if not selected:
        return {
            "query": query,
            "corpus_size": len(records),
            "retrieved_count": 0,
            "metrics": {
                "depth_reached": 0,
                "total_nodes": 0,
                "mean_branching_factor": 0.0,
                "branch_entropy_ratio": 0.0,
            },
            "bridges": [],
            "ranked_items": [],
            "tree": None,
        }

    sel_records = [p[0] for p in selected]
    sel_hits = [p[1] for p in selected]
    vectors = [_record_term_vector(r) for r in sel_records]
    root_centroid = _compute_centroid(vectors)

    # Track per-item multi-scale centrality and cross-branch bridge affinity
    persistence_bonus: list[float] = [0.0 for _ in sel_records]
    bridge_hits: dict[int, list[str]] = {}
    depth_reached = 0
    node_count = 0
    branch_counts: list[int] = []

    def _build_node(
        indices: list[int],
        scale: int,
        parent_centroid: dict[str, float],
        used_labels: set[str],
    ) -> dict[str, Any]:
        nonlocal depth_reached, node_count
        node_count += 1
        depth_reached = max(depth_reached, scale)

        node_vectors = [vectors[i] for i in indices]
        centroid = _compute_centroid(node_vectors)
        labels = _distinctive_labels(node_vectors, parent_centroid, exclude=used_labels)
        label_str = " / ".join(labels) if labels else (query.strip() or "Cluster")

        # Update persistence score: items close to their branch centroid across scales persist strongly
        for i in indices:
            centrality = _cosine_similarity(vectors[i], centroid)
            persistence_bonus[i] += centrality * (1.0 / (scale + 1)) * 12.0

        children: list[dict[str, Any]] = []
        if scale < max_depth and len(indices) >= max(2, min_cluster_size):
            k = min(max(2, branching), max(2, len(indices) // 2))
            groups = _partition_deterministic(indices, vectors, k)
            if len(groups) > 1:
                branch_counts.append(len(groups))
                group_centroids = [_compute_centroid([vectors[i] for i in g]) for g in groups]
                next_used = set(used_labels) | set(labels)
                for grp in groups:
                    child_node = _build_node(grp, scale + 1, centroid, next_used)
                    children.append(child_node)

                # Cross-branch bridge detection: items with meaningful cosine affinity to >= 2 sibling clusters
                for i in indices:
                    affinities = [
                        (c_i, _cosine_similarity(vectors[i], g_cent))
                        for c_i, g_cent in enumerate(group_centroids)
                    ]
                    strong = [children[c_i]["label"] for c_i, sim in affinities if sim >= 0.22]
                    if len(strong) >= 2:
                        bridge_hits.setdefault(i, []).extend(strong)

        node_items = [
            {
                "key": sel_records[i]["key"],
                "citekey": sel_records[i]["citekey"],
                "title": sel_records[i]["title"],
                "authors": sel_records[i]["authors"],
                "year": sel_records[i]["year"],
                "macro_score": sel_hits[i]["score"],
                "matching_notes": len(sel_hits[i]["matching_notes"]),
                "matching_quotes": len(sel_hits[i]["matching_quotes"]),
            }
            for i in indices
        ]

        return {
            "scale": scale,
            "label": label_str,
            "size": len(indices),
            "terms": labels,
            "items": node_items,
            "children": children,
        }

    all_indices = list(range(len(sel_records)))
    tree = _build_node(all_indices, 0, root_centroid, set(query_terms))

    # Branching entropy ratio at scale 1 (1.0 = evenly balanced branches, 0.0 = single cluster)
    top_children = tree.get("children") or []
    entropy_ratio = 0.0
    if len(top_children) > 1:
        total = float(sum(c["size"] for c in top_children))
        ent = -sum((c["size"] / total) * math.log(c["size"] / total) for c in top_children if c["size"] > 0)
        max_ent = math.log(len(top_children))
        entropy_ratio = round(ent / max_ent, 3) if max_ent > 0 else 0.0

    ranked_items = []
    for i, rec in enumerate(sel_records):
        fractal_score = round(sel_hits[i]["score"] + persistence_bonus[i], 2)
        ranked_items.append(
            {
                "key": rec["key"],
                "citekey": rec["citekey"],
                "title": rec["title"],
                "authors": rec["authors"],
                "year": rec["year"],
                "macro_score": sel_hits[i]["score"],
                "fractal_score": fractal_score,
                "suggested_latex": sel_hits[i]["suggested_latex"],
                "is_bridge": i in bridge_hits,
                "bridge_clusters": sorted(set(bridge_hits.get(i, []))),
                "matching_notes": sel_hits[i]["matching_notes"],
                "matching_quotes": sel_hits[i]["matching_quotes"],
            }
        )
    ranked_items.sort(key=lambda item: (-item["fractal_score"], item["title"].lower()))

    bridges = [item for item in ranked_items if item["is_bridge"]][:10]

    return {
        "query": query,
        "corpus_size": len(records),
        "retrieved_count": len(sel_records),
        "metrics": {
            "depth_reached": depth_reached,
            "total_nodes": node_count,
            "mean_branching_factor": round(sum(branch_counts) / len(branch_counts), 2) if branch_counts else 0.0,
            "branch_entropy_ratio": entropy_ratio,
        },
        "bridges": bridges,
        "ranked_items": ranked_items,
        "tree": tree,
    }


def format_fractal_search_report(result: Mapping[str, Any], *, fmt: str = "txt") -> str:
    """Render a fractal search result as a multi-scale tree report (`.txt` or `.tex`)."""
    fmt_clean = fmt.lower().strip().lstrip(".")
    metrics = result.get("metrics") or {}
    tree = result.get("tree")

    if fmt_clean == "tex":
        lines = [
            f"% Moade Fractal Search: {result.get('query', '')}",
            f"\\section{{Fractal Search: {_escape_latex(str(result.get('query', '')))}}}",
            f"% Corpus: {result.get('corpus_size', 0)} | Retrieved: {result.get('retrieved_count', 0)} | Depth: {metrics.get('depth_reached', 0)} | Entropy ratio: {metrics.get('branch_entropy_ratio', 0)}",
            "",
        ]
        sec_cmds = ["section", "subsection", "subsubsection", "paragraph"]

        def _emit_tex(node: Mapping[str, Any]) -> None:
            scale = int(node.get("scale", 0))
            if scale > 0:
                cmd = sec_cmds[min(scale, len(sec_cmds) - 1)]
                lines.append(f"\\{cmd}{{{_escape_latex(node.get('label', 'Cluster'))} ({node.get('size', 0)})}}")
                lines.append("")
            children = node.get("children") or []
            if not children:
                for it in node.get("items") or []:
                    authors = ", ".join(it.get("authors") or []) or "Unknown"
                    year = it.get("year") or "n.d."
                    lines.append(f"- {_escape_latex(authors)} ({_escape_latex(year)}): {_escape_latex(it.get('title', ''))} \\parencite{{{it['citekey']}}}")
                lines.append("")
            else:
                for ch in children:
                    _emit_tex(ch)

        if tree:
            _emit_tex(tree)
        return "\n".join(lines) + "\n"

    # Plain text / Markdown outline
    lines = [
        f"MOADE FRACTAL ZOTERO SEARCH: {result.get('query', '')}",
        "=" * 64,
        f"Corpus: {result.get('corpus_size', 0)} | Retrieved: {result.get('retrieved_count', 0)} | "
        f"Depth: {metrics.get('depth_reached', 0)} | Mean branching: {metrics.get('mean_branching_factor', 0)} | "
        f"Balance entropy: {metrics.get('branch_entropy_ratio', 0)}",
        "",
    ]

    if not tree:
        lines.append("No records matched the query.")
        return "\n".join(lines) + "\n"

    def _emit_txt(node: Mapping[str, Any]) -> None:
        scale = int(node.get("scale", 0))
        indent = "  " * scale
        lines.append(f"{indent}[Scale {scale}] {node.get('label', 'Cluster')} ({node.get('size', 0)} items)")
        children = node.get("children") or []
        if not children:
            for it in node.get("items") or []:
                authors = ", ".join(it.get("authors") or []) or "Unknown"
                year = it.get("year") or "n.d."
                notes_tag = f" [notes:{it['matching_notes']}, quotes:{it['matching_quotes']}]" if (it.get("matching_notes") or it.get("matching_quotes")) else ""
                lines.append(f"{indent}  - {authors} ({year}). {it.get('title', '')}  \\parencite{{{it['citekey']}}}{notes_tag}")
        else:
            for ch in children:
                _emit_txt(ch)

    _emit_txt(tree)

    bridges = result.get("bridges") or []
    if bridges:
        lines.append("")
        lines.append("CROSS-SCALE BRIDGES (connect multiple conceptual branches)")
        lines.append("-" * 64)
        for b in bridges[:8]:
            authors = ", ".join(b.get("authors") or []) or "Unknown"
            year = b.get("year") or "n.d."
            lines.append(
                f"  * {authors} ({year}) {b['suggested_latex']} — {b['title']} "
                f"[bridges: {', '.join(b.get('bridge_clusters') or [])}]"
            )

    return "\n".join(lines) + "\n"


# ── Local DB / BibTeX / Web API corpus loader helpers ────────────────────────

def load_records_from_sources(
    *,
    bib_paths: Optional[Sequence[pathlib.Path]] = None,
    zdb: Any = None,
    client: Any = None,
    query: Optional[str] = None,
    item_keys: Optional[Sequence[str]] = None,
    collection: Optional[str] = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Gather normalized research records from local ZoteroDB, Zotero Web API,
    and/or local `.bib` files with deduplication by key/citekey."""
    records: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(rec: dict[str, Any]) -> None:
        ident = rec.get("key") or rec.get("citekey")
        if not ident or ident in seen_keys:
            return
        seen_keys.add(ident)
        records.append(rec)

    if zdb is not None:
        if item_keys:
            for k in item_keys:
                try:
                    _add(normalize_research_record(zdb.get_item(k), source="zotero-local"))
                except Exception:
                    continue
        elif query:
            # Query local DB across metadata & notes using salient terms
            terms = extract_salient_terms(query, max_terms=6)["terms"] or [query.strip()]
            found_keys: list[str] = []
            seen_local: set[str] = set()
            for term in terms:
                if not term:
                    continue
                try:
                    rows = zdb.search_local(term, limit=max(40, limit // max(1, len(terms))), include_notes=True, keys_only=True)
                    for row in rows:
                        k = safe_str_coerce(row.get("key"), default=None, source_field="key")
                        if k and k not in seen_local:
                            seen_local.add(k)
                            found_keys.append(k)
                except Exception:
                    continue
            for k in found_keys[:limit]:
                try:
                    _add(normalize_research_record(zdb.get_item(k), source="zotero-local"))
                except Exception:
                    continue
        else:
            try:
                libs = zdb.list_libraries()
                for lib in libs:
                    lib_id = lib.get("libraryID")
                    if lib_id is None:
                        continue
                    for parent in zdb.list_parent_items(library_id=lib_id)[:limit]:
                        k = parent.get("key")
                        if k:
                            try:
                                _add(normalize_research_record(zdb.get_item(k), source="zotero-local"))
                            except Exception:
                                continue
            except Exception:
                pass

    if client is not None and not records:
        web_note_cap = 15
        if item_keys:
            for k in item_keys:
                try:
                    raw_item = client.get_item(k)
                except (AttributeError, TypeError):
                    raise
                except Exception:
                    continue
                if isinstance(raw_item, Mapping):
                    item_dict = dict(raw_item)
                    try:
                        item_dict["notes"] = client.list_notes(parent=k, limit=100)
                    except (AttributeError, TypeError):
                        raise
                    except Exception:
                        item_dict["notes"] = []
                    _add(normalize_research_record(item_dict, source="zotero-web"))
        elif query:
            terms = extract_salient_terms(query, max_terms=4)["terms"] or [query.strip()]
            q_str = " ".join(terms[:3])
            try:
                raw_items = client.search(
                    q_str,
                    limit=min(limit, 100),
                    collection=collection,
                    qmode="everything",
                )
            except (AttributeError, TypeError):
                raise
            except Exception:
                raw_items = []
            enriched_notes = 0
            for raw_item in raw_items or []:
                if not isinstance(raw_item, Mapping):
                    continue
                item_dict = dict(raw_item)
                data = item_dict.get("data") if isinstance(item_dict.get("data"), Mapping) else {}
                item_type = str(data.get("itemType") or item_dict.get("itemType") or "")
                if item_type in {"note", "attachment", "annotation"}:
                    continue
                item_key = str(item_dict.get("key") or data.get("key") or "")
                if item_key and enriched_notes < web_note_cap:
                    try:
                        item_dict["notes"] = client.list_notes(parent=item_key, limit=100)
                    except (AttributeError, TypeError):
                        raise
                    except Exception:
                        item_dict["notes"] = []
                    enriched_notes += 1
                _add(normalize_research_record(item_dict, source="zotero-web"))

    if bib_paths:
        bib_index = load_bib_index(bib_paths)
        for entry in bib_index["entries"]:
            _add(normalize_research_record(entry, source="bibtex"))

    return records
