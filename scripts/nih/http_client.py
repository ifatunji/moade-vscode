"""Shared HTTP helpers for NIH API clients."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import urljoin

import requests

from .exceptions import NIHHTTPError, NIHParseError

logger = logging.getLogger(__name__)

DEFAULT_RETRY_STATUSES: Tuple[int, ...] = (429, 500, 502, 503, 504)
DEFAULT_USER_AGENT = "ifatunji-nih-client/0.1"
RequestTimeout = Union[float, Tuple[Optional[float], Optional[float]]]


@dataclass
class HTTPConfig:
    timeout: RequestTimeout = 30.0
    max_retries: int = 3
    backoff_factor: float = 0.5
    retry_statuses: Sequence[int] = DEFAULT_RETRY_STATUSES
    min_interval_seconds: float = 0.0
    user_agent: str = DEFAULT_USER_AGENT


try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session


class BaseAPIClient:
    """Base HTTP client with retries, timeouts, and optional pacing."""

    def __init__(self, base_url: str, config: Optional[HTTPConfig] = None):
        self.base_url = base_url.rstrip("/")
        self.config = config or HTTPConfig()
        self._rate_limiter = RateLimiter(self.config.min_interval_seconds)
        self.session = build_retrying_session(
            max_retries=self.config.max_retries,
            backoff_factor=self.config.backoff_factor,
            status_forcelist=self.config.retry_statuses,
            allowed_methods=("HEAD", "GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"),
            raise_on_status=False,
        )
        self.session.headers["User-Agent"] = self.config.user_agent

    def close(self) -> None:
        self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Optional[Mapping[str, Any]] = None,
        data: Optional[Union[str, Mapping[str, Any]]] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[RequestTimeout] = None,
        allow_redirects: bool = True,
    ) -> requests.Response:
        self._rate_limiter.wait()
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            url = path_or_url
        else:
            url = urljoin(self.base_url + "/", path_or_url.lstrip("/"))

        response = self.session.request(
            method=method.upper(),
            url=url,
            params=params,
            json=json_body,
            data=data,
            headers=dict(headers or {}),
            timeout=self.config.timeout if timeout is None else timeout,
            allow_redirects=allow_redirects,
        )
        if response.status_code >= 400:
            raise NIHHTTPError(response.status_code, url, response.text)
        return response

    def get_json(
        self,
        method: str,
        path_or_url: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Optional[Mapping[str, Any]] = None,
        data: Optional[Union[str, Mapping[str, Any]]] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[RequestTimeout] = None,
    ) -> Dict[str, Any]:
        response = self.request(
            method,
            path_or_url,
            params=params,
            json_body=json_body,
            data=data,
            headers=headers,
            timeout=timeout,
        )
        try:
            return response.json()
        except requests.exceptions.JSONDecodeError as e:
            logger.error(f"Invalid JSON response from {path_or_url}: {response.text[:200]}")
            raise NIHParseError(f"Invalid JSON response from {path_or_url}") from e


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


# Attach the shared PDF-finder API to BaseAPIClient so every sub-client
# (NIHReporterClient, ODSAPIClient) inherits it. The NIHClient facade is
# attached separately in client.py — see the note there.
attach_pdf_finder_api(BaseAPIClient, source_name="nih", timeout_getter=lambda client: client.config.timeout)
