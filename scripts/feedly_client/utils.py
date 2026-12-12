"""Utility helpers for the Feedly API client."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.parse import quote


def epoch_ms(dt: datetime | None = None) -> int:
    """Convert a datetime to millisecond epoch timestamp. Uses now(UTC) if *dt* is None."""
    if dt is None:
        dt = datetime.now(timezone.utc)
    return int(dt.timestamp() * 1000)


def ms_to_datetime(ms: int) -> datetime:
    """Convert a millisecond epoch timestamp to a UTC datetime."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def encode_stream_id(stream_id: str) -> str:
    """URL-encode a stream ID for use in query parameters."""
    return quote(stream_id, safe="")


def feed_id_from_url(url: str) -> str:
    """Build a Feedly feed ID from a URL.  e.g. 'feed/https://example.com/rss'."""
    if url.startswith("feed/"):
        return url
    return f"feed/{url}"


def current_epoch_ms() -> int:
    """Return the current time as millisecond epoch."""
    return int(time.time() * 1000)
