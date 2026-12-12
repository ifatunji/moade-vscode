"""Streams endpoint with automatic pagination."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

from ..models import Entry, StreamContents, StreamIds

if TYPE_CHECKING:
    from ..session import FeedlySession


class StreamsMixin:
    """Mixin providing stream-related API methods."""

    _session: FeedlySession

    def get_stream_contents(
        self,
        stream_id: str,
        *,
        count: int = 20,
        ranked: str | None = None,
        unread_only: bool = False,
        newer_than: int | None = None,
        continuation: str | None = None,
    ) -> StreamContents:
        """Fetch a single page of stream contents.

        ``GET /v3/streams/contents``
        """
        params: dict[str, Any] = {"streamId": stream_id, "count": count}
        if ranked is not None:
            params["ranked"] = ranked
        if unread_only:
            params["unreadOnly"] = "true"
        if newer_than is not None:
            params["newerThan"] = newer_than
        if continuation is not None:
            params["continuation"] = continuation
        data = self._session.get("/v3/streams/contents", params=params)
        return StreamContents.model_validate(data)

    def stream_contents(
        self,
        stream_id: str,
        *,
        count: int = 100,
        ranked: str | None = None,
        unread_only: bool = False,
        newer_than: int | None = None,
        max_items: int | None = None,
    ) -> Iterator[Entry]:
        """Iterate over *all* entries in a stream, auto-paginating.

        Yields ``Entry`` objects.  Set *max_items* to limit total results.
        """
        continuation: str | None = None
        yielded = 0
        while True:
            page = self.get_stream_contents(
                stream_id,
                count=count,
                ranked=ranked,
                unread_only=unread_only,
                newer_than=newer_than,
                continuation=continuation,
            )
            for entry in page.items:
                yield entry
                yielded += 1
                if max_items is not None and yielded >= max_items:
                    return
            continuation = page.continuation
            if not continuation:
                return

    def get_stream_ids(
        self,
        stream_id: str,
        *,
        count: int = 20,
        ranked: str | None = None,
        unread_only: bool = False,
        newer_than: int | None = None,
        continuation: str | None = None,
    ) -> StreamIds:
        """Fetch a single page of entry IDs for a stream.

        ``GET /v3/streams/ids``
        """
        params: dict[str, Any] = {"streamId": stream_id, "count": count}
        if ranked is not None:
            params["ranked"] = ranked
        if unread_only:
            params["unreadOnly"] = "true"
        if newer_than is not None:
            params["newerThan"] = newer_than
        if continuation is not None:
            params["continuation"] = continuation
        data = self._session.get("/v3/streams/ids", params=params)
        return StreamIds.model_validate(data)

    def stream_ids(
        self,
        stream_id: str,
        *,
        count: int = 100,
        ranked: str | None = None,
        unread_only: bool = False,
        newer_than: int | None = None,
        max_items: int | None = None,
    ) -> Iterator[str]:
        """Iterate over *all* entry IDs in a stream, auto-paginating."""
        continuation: str | None = None
        yielded = 0
        while True:
            page = self.get_stream_ids(
                stream_id,
                count=count,
                ranked=ranked,
                unread_only=unread_only,
                newer_than=newer_than,
                continuation=continuation,
            )
            for eid in page.ids:
                yield eid
                yielded += 1
                if max_items is not None and yielded >= max_items:
                    return
            continuation = page.continuation
            if not continuation:
                return
