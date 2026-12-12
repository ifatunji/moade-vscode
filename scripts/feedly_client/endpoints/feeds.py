"""Feeds endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..models import Feed

if TYPE_CHECKING:
    from ..session import FeedlySession


class FeedsMixin:
    """Mixin providing feed-related API methods."""

    _session: FeedlySession

    def get_feed(self, feed_id: str) -> Feed:
        """Get metadata for a single feed.

        ``GET /v3/feeds/:feedId``
        """
        data = self._session.get(f"/v3/feeds/{feed_id}")
        return Feed.model_validate(data)

    def get_feeds(self, feed_ids: list[str]) -> list[Feed]:
        """Get metadata for multiple feeds at once.

        ``POST /v3/feeds/.mget``
        """
        data = self._session.post("/v3/feeds/.mget", json=feed_ids)
        return [Feed.model_validate(f) for f in data]
