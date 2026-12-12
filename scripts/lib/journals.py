"""Journal and press name normalization for the `'fields` full-name rule.

`'fields` requires the **full** journal name or press name — never an
abbreviation. Detecting abbreviations and expanding the known ones is
deterministic, so it lives here rather than in each repair script.
"""

from __future__ import annotations

import re

from .casing import SMALL_WORDS, is_shouting, title_case_words

#: Journal names that are genuinely short — not abbreviations to expand.
OFFICIAL_SHORT = frozenset(
    {
        "bone",
        "cancer",
        "cell",
        "circulation",
        "hereditas",
        "hypertension",
        "lancet",
        "mayo clinic proceedings",
        "nature",
        "nutrients",
        "pediatrics",
        "plos one",
        "science",
        "the lancet",
    }
)

#: Casefolded name -> canonical full name.
JOURNAL_EXPAND: dict[str, str] = {
    "bmj": "BMJ (British Medical Journal)",
    "circulation": "Circulation",
    "faseb j": "The FASEB Journal",
    "faseb journal": "The FASEB Journal",
    "hypertension": "Hypertension",
    "jama": "JAMA: The Journal of the American Medical Association",
    "lancet": "The Lancet",
    "mayo clinic proceedings": "Mayo Clinic Proceedings",
    "nature": "Nature",
    "plos one": "PLOS ONE",
    "pnas": (
        "Proceedings of the National Academy of Sciences of the United States of America"
    ),
    "proc natl acad sci usa": (
        "Proceedings of the National Academy of Sciences of the United States of America"
    ),
    "proceedings of the national academy of sciences of the united states of america": (
        "Proceedings of the National Academy of Sciences of the United States of America"
    ),
    "science": "Science",
    "the faseb journal": "The FASEB Journal",
    "the lancet": "The Lancet",
}

#: Names whose canonical form is an acronym, so case repair must leave them be.
_ACRONYM_TITLES = frozenset(
    {"bmj", "jama", "plos one", "pnas"}
)

_ABBREV_RE = re.compile(r"\b[A-Za-z]{1,4}\.")


def expanded_name(name: str | None) -> str:
    """Return the canonical full name for a known journal, else ``''``."""
    return JOURNAL_EXPAND.get((name or "").strip().casefold(), "")


def looks_abbreviated(name: str | None) -> bool:
    """Return whether a journal name still looks abbreviated under `'fields`."""
    value = (name or "").strip()
    if not value:
        return False
    key = value.casefold()
    if key in OFFICIAL_SHORT or key in JOURNAL_EXPAND:
        # Short-but-official is fine; a known name is a gap only when the stored
        # form differs from its canonical expansion.
        return key in JOURNAL_EXPAND and JOURNAL_EXPAND[key] != value
    return bool(_ABBREV_RE.search(value)) and len(value) < 50


def normalize_journal(name: str | None) -> str:
    """Expand a known journal name and repair obvious capitalization damage."""
    value = (name or "").strip()
    if not value:
        return value
    key = value.casefold()
    if key in JOURNAL_EXPAND:
        return JOURNAL_EXPAND[key]
    if key in OFFICIAL_SHORT:
        if not is_shouting(value) or len(value.split()) <= 3:
            return value
        return title_case_words(value)
    if is_shouting(value):
        return title_case_words(value)
    if value == value.lower() and len(value) > 12:
        return title_case_words(value)
    parts = value.split()
    if parts and parts[-1].islower() and parts[-1].casefold() not in SMALL_WORDS:
        return title_case_words(value)
    return value


def needs_case_fix(name: str | None) -> bool:
    """Return whether a journal name would change under :func:`normalize_journal`."""
    value = (name or "").strip()
    if not value:
        return False
    key = value.casefold()
    if key in JOURNAL_EXPAND and JOURNAL_EXPAND[key] != value:
        return True
    if key in _ACRONYM_TITLES:
        return False
    if is_shouting(value) and key not in OFFICIAL_SHORT:
        return True
    return normalize_journal(value) != value
