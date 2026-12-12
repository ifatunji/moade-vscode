"""HTTP session wrapper with rate-limit handling and error mapping."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from .exceptions import (
    FeedlyAPIError,
    FeedlyAuthError,
    FeedlyForbiddenError,
    FeedlyNotFoundError,
    FeedlyRateLimitError,
    FeedlyServerError,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://api.feedly.com"


class FeedlySession:
    """Thin wrapper around ``httpx.Client`` that handles auth headers,
    rate-limit tracking, and automatic error raising."""

    def __init__(
        self,
        access_token: str = "",
        base_url: str = BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._token = access_token
        self.base_url = base_url.rstrip("/")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # Only send an Authorization header when we actually have a token.
        # Some catalog-search endpoints work unauthenticated; an empty
        # "Bearer " header is worse than no header at all.
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        self._http = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
        )
        # Rate-limit tracking
        self.rate_limit_count: int | None = None
        self.rate_limit_reset: int | None = None

    # -- internal helpers ----------------------------------------------------

    def _update_rate_limits(self, response: httpx.Response) -> None:
        count = response.headers.get("X-Ratelimit-Count")
        reset = response.headers.get("X-Ratelimit-Reset")
        if count is not None:
            self.rate_limit_count = int(count)
        if reset is not None:
            self.rate_limit_reset = int(reset)

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status < 400:
            return

        try:
            body = response.json()
            message = body.get("errorMessage") or body.get("message") or response.text
        except Exception:
            message = response.text

        if status == 401:
            raise FeedlyAuthError(f"Authentication failed: {message}")
        if status == 403:
            raise FeedlyForbiddenError(f"Forbidden: {message}")
        if status == 404:
            raise FeedlyNotFoundError(f"Not found: {message}")
        if status == 429:
            raise FeedlyRateLimitError(
                f"Rate limit exceeded: {message}",
                reset_seconds=self.rate_limit_reset,
            )
        if 500 <= status < 600:
            raise FeedlyServerError(f"Server error ({status}): {message}")
        raise FeedlyAPIError(f"API error ({status}): {message}", status_code=status)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        data: Any | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        logger.debug("%s %s params=%s", method, path, params)
        response = self._http.request(
            method,
            path,
            params=params,
            json=json,
            content=content,
            data=data,
            headers=headers,
        )
        self._update_rate_limits(response)
        self._raise_for_status(response)
        return response

    # -- public convenience methods ------------------------------------------

    def get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        resp = self._request("GET", path, params=params)
        if resp.headers.get("content-type", "").startswith("application/json"):
            return resp.json()
        return resp.text

    def post(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        data: Any | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        resp = self._request(
            "POST", path, params=params, json=json, data=data, content=content, headers=headers,
        )
        ct = resp.headers.get("content-type", "")
        if ct.startswith("application/json"):
            return resp.json()
        return resp.text

    def put(self, path: str, *, json: Any | None = None) -> Any:
        resp = self._request("PUT", path, json=json)
        ct = resp.headers.get("content-type", "")
        if ct.startswith("application/json"):
            return resp.json()
        return resp.text

    def delete(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        resp = self._request("DELETE", path, params=params)
        ct = resp.headers.get("content-type", "")
        if resp.status_code == 204 or not resp.content:
            return None
        if ct.startswith("application/json"):
            return resp.json()
        return resp.text

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> FeedlySession:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
