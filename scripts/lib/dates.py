"""Provider-neutral year handling for bibliographic date strings."""

from __future__ import annotations

import re

_YEAR_RE = re.compile(r"(?<!\d)(?:15|16|17|18|19|20)\d{2}(?!\d)")


def has_year(value: str | None) -> bool:
    """Return whether a date string carries a plausible publication year."""
    return bool(_YEAR_RE.search(value or ""))


def extract_year(value: str | None) -> str:
    """Return the first plausible four-digit year in a date string."""
    match = _YEAR_RE.search(value or "")
    return match.group(0) if match else ""
