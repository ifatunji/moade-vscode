"""Normalization helpers for persistent bibliographic identifiers."""

from __future__ import annotations

import re

_DOI_PREFIX_RE = re.compile(
    r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)",
    re.IGNORECASE,
)
# Registrant/suffix shape — a routing test, not full Crossref grammar.
_DOI_SHAPE_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.IGNORECASE)
# F1000 / Faculty Opinions recommendation DOIs (not the primary article).
_BAD_DOI_RE = re.compile(r"^10\.3410/f\.", re.IGNORECASE)
# Short / non-journal DOI families that often mark media, not articles.
_MEDIA_DOI_PREFIXES = (
    "10.4016/",  # SciVee / media mirrors
)


# Head of a DOI when Zotero fused extra tokens (PMID, RIS leftovers, etc.).
_DOI_HEAD_RE = re.compile(r"(10\.\d{4,9}/[^\s%]+)", re.IGNORECASE)

# Zotero stores multiple ISBNs as a whitespace-delimited field.  Individual
# values may retain conventional hyphens, but labels and other prose are not
# part of an ISBN and should be surfaced as malformed source data.
_ISBN_VALUE_RE = re.compile(r"^[0-9Xx][0-9Xx-]*$")
_ISBN_SPLIT_RE = re.compile(r"[;,\s]+")


def to_bare_doi(doi: str | None) -> str:
    """Strip DOI labels, resolver URLs, and trailing citation punctuation."""
    if not doi:
        return ""
    cleaned = _DOI_PREFIX_RE.sub("", str(doi).strip()).rstrip(".,;")
    # Prefer the DOI-shaped head when the field is fused with junk
    # (e.g. ``10.7326/m23-1588 %m 38145569``).
    match = _DOI_HEAD_RE.search(cleaned)
    if match:
        return match.group(1).rstrip(".,;")
    return cleaned


def normalize_doi(doi: str | None) -> str:
    """Return a case-insensitive comparison form for a DOI."""
    return to_bare_doi(doi).lower()


def doi_url(doi: str | None) -> str:
    """Return the canonical HTTPS resolver URL for a DOI."""
    bare = to_bare_doi(doi)
    return f"https://doi.org/{bare}" if bare else ""


def looks_like_doi(value: str | None) -> bool:
    """Return whether a value is a bare DOI once labels and URLs are stripped."""
    return bool(_DOI_SHAPE_RE.match(to_bare_doi(value)))


def is_bad_doi(doi: str | None) -> bool:
    """Return whether *doi* is a known non-primary recommendation DOI."""
    normalized = normalize_doi(doi)
    return bool(normalized and _BAD_DOI_RE.match(normalized))


def is_media_doi(doi: str | None) -> bool:
    """Return whether *doi* belongs to a known media-mirror prefix."""
    normalized = normalize_doi(doi)
    return bool(
        normalized and any(normalized.startswith(prefix) for prefix in _MEDIA_DOI_PREFIXES)
    )


def split_isbn_values(value: object | None) -> list[str]:
    """Return the individual ISBN tokens stored in a Zotero ISBN field.

    Zotero permits multiple ISBNs separated by spaces.  Commas and semicolons
    are accepted as defensive separators because imported records sometimes
    carry those forms as well.  The original source value is never changed.
    """
    return [token for token in _ISBN_SPLIT_RE.split(str(value or "").strip()) if token]


def normalize_isbn(value: object | None) -> str:
    """Return an ISBN's checksum form (digits, with an optional final ``X``).

    An empty string means the token contains unsupported characters or is not
    ten or thirteen characters long.  Checksum validation is deliberately
    separate in :func:`is_valid_isbn`.
    """
    text = str(value or "").strip()
    if not text or not _ISBN_VALUE_RE.fullmatch(text):
        return ""
    normalized = text.replace("-", "").upper()
    if len(normalized) not in {10, 13}:
        return ""
    if "X" in normalized[:-1] or (len(normalized) == 13 and "X" in normalized):
        return ""
    return normalized


def is_valid_isbn(value: object | None) -> bool:
    """Return whether *value* is a checksum-valid ISBN-10 or ISBN-13."""
    normalized = normalize_isbn(value)
    if len(normalized) == 10:
        total = sum(
            (10 - index) * (10 if character == "X" else int(character))
            for index, character in enumerate(normalized)
        )
        return total % 11 == 0
    if len(normalized) == 13:
        if not normalized.startswith(("978", "979")):
            return False
        total = sum(
            int(character) * (1 if index % 2 == 0 else 3)
            for index, character in enumerate(normalized)
        )
        return total % 10 == 0
    return False


def select_export_isbn(value: object | None) -> str:
    """Select one deterministic, valid ISBN for a scalar BibTeX field.

    BibTeX/Biber models ``isbn`` as a scalar even though Zotero supports a
    whitespace-delimited list.  Treat the first checksum-valid token in source
    order as the edition anchor.  When that token is ISBN-10 and its exact
    ISBN-13 equivalent is also present, emit the modern equivalent; never jump
    to a different edition merely because it has an ISBN-13.  Zotero's richer
    source field remains untouched.  Return an empty string when no token is
    valid so callers report the defect rather than silently inventing or
    discarding an identifier.
    """
    valid = [
        normalize_isbn(token)
        for token in split_isbn_values(value)
        if is_valid_isbn(token)
    ]
    if not valid:
        return ""
    selected = valid[0]
    if len(selected) != 10:
        return selected

    body = f"978{selected[:9]}"
    weighted_sum = sum(
        int(character) * (1 if index % 2 == 0 else 3)
        for index, character in enumerate(body)
    )
    checksum = (10 - weighted_sum % 10) % 10
    equivalent = f"{body}{checksum}"
    return equivalent if equivalent in valid else selected
