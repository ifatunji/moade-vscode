"""Search endpoint for feeds and content."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import ContentSearchResults, FeedSearchResult, FeedSearchResults

if TYPE_CHECKING:
    from ..session import FeedlySession


class SearchMixin:
    """Mixin providing search-related API methods."""

    _session: FeedlySession

    def search_feeds(
        self,
        query: str,
        *,
        count: int = 20,
        locale: str | None = None,
    ) -> list[FeedSearchResult]:
        """Search for feeds by keyword, URL, or #topic.

        ``GET /v3/search/feeds``
        """
        params: dict[str, Any] = {"query": query, "count": count}
        if locale is not None:
            params["locale"] = locale
        data = self._session.get("/v3/search/feeds", params=params)
        results = FeedSearchResults.model_validate(data)
        return results.results

    def search_contents(
        self,
        query: str,
        *,
        stream_id: str | None = None,
        count: int = 20,
        newer_than: int | None = None,
        fields: str | None = None,
        embedded: str | None = None,
        engagement: str | None = None,
        locale: str | None = None,
        continuation: str | None = None,
    ) -> ContentSearchResults:
        """Search for articles matching a query.

        ``POST /v3/search/contents`` (also supports GET with query params)
        """
        params: dict[str, Any] = {"query": query, "count": count}
        if stream_id is not None:
            params["streamId"] = stream_id
        if newer_than is not None:
            params["newerThan"] = newer_than
        if fields is not None:
            params["fields"] = fields
        if embedded is not None:
            params["embedded"] = embedded
        if engagement is not None:
            params["engagement"] = engagement
        if locale is not None:
            params["locale"] = locale
        if continuation is not None:
            params["continuation"] = continuation
        data = self._session.get("/v3/search/contents", params=params)
        return ContentSearchResults.model_validate(data)
