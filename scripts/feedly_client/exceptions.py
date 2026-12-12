"""Custom exceptions for the Feedly API client."""

from __future__ import annotations


class FeedlyError(Exception):
    """Base exception for all Feedly client errors."""


class FeedlyAuthError(FeedlyError):
    """Raised when authentication fails (401)."""


class FeedlyForbiddenError(FeedlyError):
    """Raised when access is denied (403)."""


class FeedlyNotFoundError(FeedlyError):
    """Raised when a resource is not found (404)."""


class FeedlyRateLimitError(FeedlyError):
    """Raised when the API rate limit is exceeded (429)."""

    def __init__(self, message: str, reset_seconds: int | None = None) -> None:
        super().__init__(message)
        self.reset_seconds = reset_seconds


class FeedlyServerError(FeedlyError):
    """Raised on 5xx server errors."""


class FeedlyAPIError(FeedlyError):
    """Raised on any other unexpected API error."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code
