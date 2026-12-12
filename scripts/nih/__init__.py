"""NIH API package: RePORTER and ODS integrations."""

from .client import NIHClient, NIHClientConfig
from .exceptions import NIHAPIError, NIHHTTPError, NIHParseError, NIHRangeError
from .http_client import HTTPConfig
from .ods import ODSAPIClient
from .reporter import (
    NIHReporterClient,
    assert_snake_case_keys,
    normalize_reporter_search_url,
)

__all__ = [
    "HTTPConfig",
    "NIHAPIError",
    "NIHHTTPError",
    "NIHParseError",
    "NIHRangeError",
    "NIHClient",
    "NIHClientConfig",
    "NIHReporterClient",
    "ODSAPIClient",
    "assert_snake_case_keys",
    "normalize_reporter_search_url",
]
