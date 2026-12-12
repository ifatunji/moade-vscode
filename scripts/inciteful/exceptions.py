"""Custom exceptions for Inciteful API client."""

from __future__ import annotations

from typing import Optional


class IncitefulAPIError(RuntimeError):
    """Base error for all Inciteful API client failures."""


class IncitefulHTTPError(IncitefulAPIError):
    """Raised when the API returns a non-success HTTP status code."""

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


class IncitefulRateLimitError(IncitefulAPIError):
    """Raised when rate limit is exceeded (HTTP 429)."""

    def __init__(
        self,
        message: str = "Rate limit exceeded. Please slow down.",
        *,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.retry_after = retry_after


class IncitefulNotFoundError(IncitefulHTTPError):
    """Raised when a paper or resource is not found (HTTP 404)."""

    def __init__(self, url: str, body: Optional[str] = None):
        super().__init__(404, url, body)


class IncitefulParseError(IncitefulAPIError):
    """Raised when the API returns a non-JSON body where JSON was expected."""
