"""Custom exceptions for NIH API integrations."""

from __future__ import annotations

from typing import Optional


class NIHAPIError(RuntimeError):
    """Base error for all NIH API client failures."""


class NIHHTTPError(NIHAPIError):
    """Raised when an upstream API returns a non-success HTTP status code."""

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


class NIHParseError(NIHAPIError):
    """Raised when upstream HTML/XML content cannot be parsed as expected."""


class NIHRangeError(NIHAPIError):
    """Raised when request arguments violate a documented API constraint."""
