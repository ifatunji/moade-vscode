"""Custom exceptions for Canvas LMS API client."""

from __future__ import annotations

from typing import Optional


class CanvasAPIError(RuntimeError):
    """Base error for all Canvas API client failures."""
    pass


class CanvasHTTPError(CanvasAPIError):
    """Raised when API returns non-success HTTP status."""

    def __init__(self, status_code: int, url: str, body: Optional[str] = None):
        """Initialize HTTP error.

        Args:
            status_code: HTTP status code
            url: Request URL
            body: Response body (optional)
        """
        self.status_code = status_code
        self.url = url
        self.body = body

        message = f"HTTP {status_code} error for URL: {url}"
        if body:
            message += f"\nResponse: {body}"

        super().__init__(message)


class CanvasRateLimitError(CanvasAPIError):
    """Raised when rate limit is exceeded (403 with 'Rate Limit Exceeded').

    Canvas uses a leaky bucket algorithm. Check X-Rate-Limit-Remaining
    header to monitor remaining quota.
    """

    def __init__(self, message: str = "Canvas API rate limit exceeded.", remaining: Optional[float] = None):
        self.remaining = remaining
        if remaining is not None:
            message += f" (X-Rate-Limit-Remaining: {remaining})"
        super().__init__(message)


class CanvasAuthenticationError(CanvasAPIError):
    """Raised when authentication fails (401 Unauthorized)."""
    pass


class CanvasNotFoundError(CanvasAPIError):
    """Raised when a requested resource is not found (404)."""
    pass


class CanvasValidationError(CanvasAPIError):
    """Raised when request parameters are invalid."""
    pass
