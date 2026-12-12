"""Provider-neutral cleanup for bibliographic text fields."""

from __future__ import annotations

import html
import re

_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_ENTITY_RE = re.compile(r"&(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);")
# Damage signatures only — never flag a clean "Vitamin D3 status":
#   - lowercase letter fused to a digit (Free25, serum25, type1)
#   - digit fused to a following lowercase letter (D3status)
#   - uppercase letter + 2+ digits fused across a hyphenated continuation (D25-hydroxy)
_GLUED_NUM_RE = re.compile(
    r"(?<=[a-z])\d|\d(?=[a-z])|(?<=[A-Z])\d{2,}(?=-)",
)


def strip_markup(text: str | None) -> str:
    """Remove HTML/JATS markup, decode entities, and normalize whitespace.

    Provider-neutral only. Domain subtitle-join heuristics live in
    ``lib.vitamin_match.strip_markup``.
    """
    if not text:
        return ""
    value = html.unescape(html.unescape(str(text)))
    value = _TAG_RE.sub(" ", value)
    value = _ENTITY_RE.sub(" ", value)
    value = value.replace("\u00ad", "").replace("\u2010", "-").replace("\u2011", "-")
    value = re.sub(r"\s+", " ", value).strip()
    # Letter + single subscript digit only: "D 3" -> "D3", "K 2" -> "K2".
    # Standalone capital letter — never glue "Free 25", "serum 25", "type 1".
    return re.sub(r"\b([A-Z])\s+(\d)\b", r"\1\2", value)


def normalize_title(text: str | None) -> str:
    """Return lowercase alphanumeric title tokens for matching and keys."""
    value = re.sub(r"[^a-z0-9]+", " ", strip_markup(text).lower())
    return re.sub(r"\s+", " ", value).strip()


def sanitize_field(value: str | None) -> str:
    """Normalize a plain bibliographic field."""
    return strip_markup(value)


def needs_sanitize(value: str | None) -> bool:
    """Return whether cleanup would materially change a field."""
    return bool(value) and strip_markup(value) != value


def clean_abstract(text: str | None) -> str:
    """Normalize abstract text and remove a leading publisher label."""
    if not text:
        return ""
    value = strip_markup(text)
    value = re.sub(r"^(?:a\s*)?bstract\s*[:.\-–—]?\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^abstract\s+", "", value, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", value).strip()


def reconstruct_inverted_abstract(index: dict | None) -> str:
    """Rebuild abstract text from a ``word -> positions`` index.

    Several providers (OpenAlex most prominently) ship abstracts this way.
    Rebuilding is deterministic, so it belongs here rather than beside the
    fetchers that happen to receive one.
    """
    if not index:
        return ""
    positions: dict[int, str] = {}
    for word, spots in index.items():
        for spot in spots or ():
            positions[int(spot)] = word
    if not positions:
        return ""
    return " ".join(positions[spot] for spot in sorted(positions)).strip()


def looks_glued_title(title: str | None, *, extra: re.Pattern[str] | None = None) -> bool:
    """Detect digit-joining damage in an imported title.

    ``extra`` lets a project add its own signatures without putting that
    vocabulary in this module. Valid titles like ``Vitamin D3 status`` are
    not flagged.
    """
    if not title:
        return False
    return bool(_GLUED_NUM_RE.search(title) or (extra and extra.search(title)))
