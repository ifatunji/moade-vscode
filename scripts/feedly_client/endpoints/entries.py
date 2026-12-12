"""Entries endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import Entry

if TYPE_CHECKING:
    from ..session import FeedlySession


class EntriesMixin:
    """Mixin providing entry (article) API methods."""

    _session: FeedlySession

    def get_entry(self, entry_id: str) -> Entry:
        """Get a single entry by ID.

        ``GET /v3/entries/:entryId``
        """
        data = self._session.get(f"/v3/entries/{entry_id}")
        return Entry.model_validate(data)

    def get_entries(self, entry_ids: list[str]) -> list[Entry]:
        """Get multiple entries at once.

        ``POST /v3/entries/.mget``
        """
        data = self._session.post("/v3/entries/.mget", json=entry_ids)
        return [Entry.model_validate(e) for e in data]

    def create_entry(
        self,
        title: str,
        origin_stream_id: str,
        origin_title: str,
        origin_html_url: str,
        content: str | None = None,
        tags: list[dict[str, str]] | None = None,
        alternate_url: str | None = None,
    ) -> None:
        """Create and tag a new entry.

        ``POST /v3/entries``

        Useful to inject entries not coming from a feed into a user's account.
        """
        body: dict[str, Any] = {
            "title": title,
            "origin": {
                "streamId": origin_stream_id,
                "title": origin_title,
                "htmlUrl": origin_html_url,
            },
        }
        if content is not None:
            body["content"] = {"content": content, "direction": "ltr"}
        if tags is not None:
            body["tags"] = tags
        if alternate_url is not None:
            body["alternate"] = [{"href": alternate_url, "type": "text/html"}]
        self._session.post("/v3/entries", json=body)
