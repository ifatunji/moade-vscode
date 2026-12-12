"""Combined exceptions for moade's bundled Python helpers.

The scripts in this directory (arch.py, dw_rss.py, publica_forensics.py,
google_books.py, grants_gov.py, nsf_api.py) are flat modules that each try
``from .exceptions import ...`` (relative, for package use) and fall back to
``from exceptions import ...`` (absolute, for direct-script use). When the
extension spawns them via the Python bridge they take the absolute path, so
this shared module must supply every class any of them needs.

Class names are prefix-namespaced (Archive*, DWRSS*, GoogleBooks*, GrantsGov*,
NSF*, ProPublica*), so merging is collision-free.
"""

from __future__ import annotations

from typing import Optional


# ────────────────────────────────────────────────────────────────────────────
# Shared base — lets callers catch all bundled-client errors at once if they
# want to. Each per-API base inherits both from RuntimeError (compatibility)
# and from _MoadeClientError (uniform handling). External code typically
# catches the per-API base or the built-in RuntimeError; _MoadeClientError
# is an implementation convenience.
# ────────────────────────────────────────────────────────────────────────────


class _HTTPErrorMixin(RuntimeError):
    """Shared __init__ for HTTP errors across bundled clients."""

    def __init__(self, status_code: int, url: str, body: Optional[str] = None):
        message = f"HTTP {status_code} from {url}"
        if body:
            snippet = body.strip().replace("\n", " ")
            if len(snippet) > 300:
                snippet = snippet[:300] + "..."
            message = f"{message}: {snippet}"
        super().__init__(message)
        self.status_code = status_code
        self.url = url
        self.body = body


# ────────────────────────────────────────────────────────────────────────────
# Internet Archive (arch.py)
# ────────────────────────────────────────────────────────────────────────────


class ArchiveAPIError(RuntimeError):
    """Base error for Internet Archive API client failures."""


class ArchiveHTTPError(ArchiveAPIError, _HTTPErrorMixin):
    """Raised when the API returns a non-success HTTP status code."""


class ArchiveRateLimitError(ArchiveAPIError):
    """Raised when rate limit is exceeded (HTTP 429)."""


class ArchiveNotFoundError(ArchiveAPIError):
    """Raised when an item or file is not found (HTTP 404)."""


class ArchiveChecksumError(ArchiveAPIError):
    """Raised when a downloaded file fails checksum verification."""


class ArchiveTimeoutError(ArchiveAPIError):
    """Raised when a request times out."""


class ArchivePayloadError(ArchiveAPIError):
    """Raised when response payload shape is unexpected or invalid."""


# ────────────────────────────────────────────────────────────────────────────
# Deutsche Welle RSS (dw_rss.py)
# ────────────────────────────────────────────────────────────────────────────


class DWRSSAPIError(RuntimeError):
    """Base error for DW RSS client failures."""


class DWRSSHTTPError(DWRSSAPIError, _HTTPErrorMixin):
    """Raised when an HTTP request fails with non-success status."""


class DWRSSRateLimitError(DWRSSAPIError):
    """Raised when rate limit is exceeded (HTTP 429)."""


class DWRSSTimeoutError(DWRSSAPIError):
    """Raised when an HTTP request times out."""


class DWRSSValidationError(DWRSSAPIError):
    """Raised for invalid method parameters or unknown feed keys."""


class DWRSSParseError(DWRSSAPIError):
    """Raised when XML feed payload cannot be parsed."""


# ────────────────────────────────────────────────────────────────────────────
# Google Books (google_books.py)
# ────────────────────────────────────────────────────────────────────────────


class GoogleBooksAPIError(RuntimeError):
    """Base error for Google Books API client failures."""


class GoogleBooksHTTPError(GoogleBooksAPIError, _HTTPErrorMixin):
    """Raised when the API returns a non-success HTTP status code."""


class GoogleBooksRateLimitError(GoogleBooksAPIError):
    """Raised when rate limit is exceeded (HTTP 429)."""


class GoogleBooksAuthError(GoogleBooksAPIError):
    """Raised when API key is invalid or missing (HTTP 401, 403)."""


class GoogleBooksNotFoundError(GoogleBooksAPIError):
    """Raised when volume or resource is not found (HTTP 404)."""


# ────────────────────────────────────────────────────────────────────────────
# Grants.gov (grants_gov.py)
# ────────────────────────────────────────────────────────────────────────────


class GrantsGovAPIError(RuntimeError):
    """Base error for Grants.gov API client failures."""


class GrantsGovHTTPError(GrantsGovAPIError, _HTTPErrorMixin):
    """Raised when the API returns a non-success HTTP status code."""


class GrantsGovRateLimitError(GrantsGovAPIError):
    """Raised when rate limit is exceeded (HTTP 429)."""


class GrantsGovAuthError(GrantsGovAPIError):
    """Raised when API key is invalid or missing (HTTP 401, 403)."""


class GrantsGovValidationError(GrantsGovAPIError):
    """Raised when request validation fails (HTTP 400)."""


# ────────────────────────────────────────────────────────────────────────────
# NSF (nsf_api.py)
# ────────────────────────────────────────────────────────────────────────────


class NSFAPIError(RuntimeError):
    """Base error for NSF API client failures."""


class NSFHTTPError(NSFAPIError):
    """Raised when API returns non-success HTTP status."""

    def __init__(self, status_code: int, url: str, body: Optional[str] = None):
        self.status_code = status_code
        self.url = url
        self.body = body
        message = f"HTTP {status_code} error for URL: {url}"
        if body:
            message += f"\nResponse: {body}"
        super().__init__(message)


class NSFRateLimitError(NSFAPIError):
    """Raised when rate limit is exceeded."""


class NSFValidationError(NSFAPIError):
    """Raised when request parameters are invalid."""


class NSFMaxRecordsError(NSFAPIError):
    """Raised when query would exceed the 3,000 record limit."""


# ────────────────────────────────────────────────────────────────────────────
# ProPublica Forensics (publica_forensics.py)
# ────────────────────────────────────────────────────────────────────────────


class ProPublicaAPIError(RuntimeError):
    """Base error for ProPublica client failures."""


class ProPublicaHTTPError(ProPublicaAPIError, _HTTPErrorMixin):
    """Raised when the API returns a non-success HTTP response."""


class ProPublicaRateLimitError(ProPublicaAPIError):
    """Raised when API rate limit is exceeded (HTTP 429)."""


class ProPublicaValidationError(ProPublicaAPIError):
    """Raised when request validation fails (HTTP 400/422 or bad input)."""


class ProPublicaPayloadError(ProPublicaAPIError):
    """Raised when response payload shape is unexpected or invalid."""


class ProPublicaTimeoutError(ProPublicaAPIError):
    """Raised when a request times out."""
