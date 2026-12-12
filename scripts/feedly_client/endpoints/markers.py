"""Markers endpoint for read/unread/saved state management."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import UnreadCounts

if TYPE_CHECKING:
    from ..session import FeedlySession


class MarkersMixin:
    """Mixin providing marker (read/unread/saved) API methods."""

    _session: FeedlySession

    def get_unread_counts(
        self,
        *,
        autorefresh: bool | None = None,
        newer_than: int | None = None,
        stream_id: str | None = None,
    ) -> UnreadCounts:
        """Get unread counts for feeds and categories.

        ``GET /v3/markers/counts``
        """
        params: dict[str, Any] = {}
        if autorefresh is not None:
            params["autorefresh"] = str(autorefresh).lower()
        if newer_than is not None:
            params["newerThan"] = newer_than
        if stream_id is not None:
            params["streamId"] = stream_id
        data = self._session.get("/v3/markers/counts", params=params or None)
        return UnreadCounts.model_validate(data)

    def _mark(self, action: str, type_: str, ids: list[str]) -> None:
        """Internal helper for marker actions."""
        if type_ == "entries":
            key = "entryIds"
        elif type_ == "feeds":
            key = "feedIds"
        elif type_ == "categories":
            key = "categoryIds"
        else:
            key = f"{type_}Ids"
        self._session.post("/v3/markers", json={"action": action, "type": type_, key: ids})

    def mark_entries_read(self, entry_ids: list[str]) -> None:
        """Mark entries as read.

        ``POST /v3/markers``
        """
        self._mark("markAsRead", "entries", entry_ids)

    def mark_entries_unread(self, entry_ids: list[str]) -> None:
        """Keep entries as unread.

        ``POST /v3/markers``
        """
        self._mark("keepUnread", "entries", entry_ids)

    def mark_entries_saved(self, entry_ids: list[str]) -> None:
        """Save entries for later.

        ``POST /v3/markers``
        """
        self._mark("markAsSaved", "entries", entry_ids)

    def mark_entries_unsaved(self, entry_ids: list[str]) -> None:
        """Unsave entries.

        ``POST /v3/markers``
        """
        self._mark("markAsUnsaved", "entries", entry_ids)

    def mark_feed_read(self, feed_ids: list[str]) -> None:
        """Mark all articles in feed(s) as read.

        ``POST /v3/markers``
        """
        self._mark("markAsRead", "feeds", feed_ids)

    def mark_category_read(self, category_ids: list[str]) -> None:
        """Mark all articles in category/categories as read.

        ``POST /v3/markers``
        """
        self._mark("markAsRead", "categories", category_ids)

    def get_latest_read(self, *, newer_than: int | None = None) -> Any:
        """Get the latest read operations (for syncing local cache).

        ``GET /v3/markers/reads``
        """
        params: dict[str, Any] = {}
        if newer_than is not None:
            params["newerThan"] = newer_than
        return self._session.get("/v3/markers/reads", params=params or None)
