"""Canvas LMS API Client Package

Python client for the Canvas LMS REST API. Supports courses, assignments,
submissions, users, modules, discussions, enrollments, files, and pages.
"""

from .auth import resolve_auth
from .canvas import CanvasClient
from .exceptions import (
    CanvasAPIError,
    CanvasAuthenticationError,
    CanvasHTTPError,
    CanvasNotFoundError,
    CanvasRateLimitError,
    CanvasValidationError,
)

__version__ = "0.1.0"
__all__ = [
    "CanvasClient",
    "resolve_auth",
    "CanvasAPIError",
    "CanvasAuthenticationError",
    "CanvasHTTPError",
    "CanvasNotFoundError",
    "CanvasRateLimitError",
    "CanvasValidationError",
]
