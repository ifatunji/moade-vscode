"""Shared HTTP pacing for the vendored clients.

``RateLimiter`` was copy-pasted into ~11 client modules with only cosmetic
differences (attribute names, docstrings) plus one behavioural outlier (nsf
paced off a wall clock). This is the single canonical implementation; clients
import it via the flat ``clients/`` sys.path — the same pattern ``shared_pdf``
uses.

It exposes both ``min_interval_seconds`` (canonical) and ``min_interval`` (a
read-only alias) because different clients and their tests referenced each
name.

``build_retrying_session`` consolidates the identical ``requests.Session`` +
``Retry`` + ``HTTPAdapter`` + ``mount`` boilerplate every client carried; each
client passes its own retry args (status list, allowed methods, backoff,
raise_on_status) so behaviour is unchanged.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

__all__ = ["RateLimiter", "build_retrying_session", "DEFAULT_RETRY_STATUSES"]

DEFAULT_RETRY_STATUSES: tuple[int, ...] = (429, 500, 502, 503, 504)


class RateLimiter:
    """Thread-safe minimum-interval rate limiter (process-local)."""

    def __init__(self, min_interval_seconds: float):
        self.min_interval_seconds = max(0.0, float(min_interval_seconds))
        self._lock = threading.Lock()
        self._last_request_ts = 0.0

    @property
    def min_interval(self) -> float:
        """Back-compat alias for ``min_interval_seconds`` (arch used this name)."""
        return self.min_interval_seconds

    def wait(self) -> None:
        """Block until ``min_interval_seconds`` has elapsed since the previous
        call. No-op when the interval is zero or negative.

        Uses ``time.monotonic()`` (immune to wall-clock adjustments); nsf's old
        copy used ``time.time()`` — the switch is behaviour-preserving for the
        positive intervals every caller uses.
        """
        if self.min_interval_seconds <= 0:
            return
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self.min_interval_seconds:
                time.sleep(self.min_interval_seconds - elapsed)
            self._last_request_ts = time.monotonic()


def build_retrying_session(
    *,
    max_retries: int = 3,
    backoff_factor: float = 0.5,
    status_forcelist: Iterable[int] = DEFAULT_RETRY_STATUSES,
    allowed_methods: Iterable[str] | None = None,
    raise_on_status: bool = True,
    respect_retry_after_header: bool = True,
) -> requests.Session:
    """Return a ``requests.Session`` with a urllib3 ``Retry`` adapter mounted on
    both http:// and https://.

    Consolidates the identical Session + Retry + HTTPAdapter + mount boilerplate
    each client carried. Defaults mirror urllib3's; callers pass their own retry
    args. ``allowed_methods=None`` leaves urllib3's default (idempotent methods
    only) in place — pass an explicit list to also retry POST/PUT/etc.
    """
    session = requests.Session()
    retry_kwargs: dict[str, object] = {
        "total": max_retries,
        "backoff_factor": backoff_factor,
        "status_forcelist": list(status_forcelist),
        "raise_on_status": raise_on_status,
        "respect_retry_after_header": respect_retry_after_header,
    }
    if allowed_methods is not None:
        retry_kwargs["allowed_methods"] = list(allowed_methods)
    adapter = HTTPAdapter(max_retries=Retry(**retry_kwargs))
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session
