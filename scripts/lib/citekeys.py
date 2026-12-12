"""Provider-neutral citekey generation."""

from __future__ import annotations

import re
from typing import Literal

from .text import normalize_title, strip_markup

CitekeyStyle = Literal["wc", "pascal"]

_STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "and",
        "in",
        "on",
        "for",
        "to",
        "with",
        "by",
        "from",
        "as",
    }
)


def _unique(base: str, zkey: str, used: set[str] | None) -> str:
    used_set = used if used is not None else set()
    if base not in used_set:
        used_set.add(base)
        return base
    suffix = re.sub(r"[^a-zA-Z0-9]", "", zkey or "x") or "x"
    candidate = f"{base}{suffix}"
    number = 2
    while candidate in used_set:
        candidate = f"{base}{suffix}{number}"
        number += 1
    used_set.add(candidate)
    return candidate


def make_wc_citekey(
    author_last: str | None,
    year: str | None,
    title: str | None,
    *,
    zkey: str = "",
    used: set[str] | None = None,
) -> str:
    """Build a lowercase author-year-title citekey."""
    author = re.sub(r"[^a-z0-9]", "", (author_last or "anon").lower()) or "anon"
    normalized_year = re.sub(r"[^0-9]", "", year or "")[:4] or "nd"
    words = re.findall(r"[a-z0-9]+", normalize_title(title))
    content = [word for word in words if word not in _STOP]
    slug = "".join((content or words[:4] or ["untitled"])[:8])
    return _unique(f"{author}{normalized_year}{slug}", zkey.lower(), used)


def _pascal_title_words(title: str | None) -> list[str]:
    words = re.findall(r"[a-zA-Z0-9]+", strip_markup(title))
    content = [word for word in words if word.lower() not in _STOP]
    selected = (content or words[:4] or ["Untitled"])[:4]
    return [
        word
        if word.isupper() and len(word) <= 4
        else word.upper()
        if len(word) == 1
        else word[0].upper() + word[1:]
        for word in selected
    ]


def make_pascal_citekey(
    author_last: str | None,
    year: str | None,
    title: str | None,
    *,
    zkey: str = "",
    used: set[str] | None = None,
) -> str:
    """Build a PascalCase author-year-title citekey."""
    author = re.sub(r"[^a-zA-Z0-9]", "", author_last or "Anon") or "Anon"
    normalized_year = re.sub(r"[^0-9]", "", year or "")[:4] or "nd"
    base = f"{author}{normalized_year}{''.join(_pascal_title_words(title))}"
    return _unique(base, zkey, used)


def make_citekey(
    style: CitekeyStyle,
    author_last: str | None,
    year: str | None,
    title: str | None,
    *,
    zkey: str = "",
    used: set[str] | None = None,
) -> str:
    """Dispatch to the configured citekey style."""
    builder = make_pascal_citekey if style == "pascal" else make_wc_citekey
    return builder(author_last, year, title, zkey=zkey, used=used)
