"""Mixes (popular/mixed content) endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import MixContents

if TYPE_CHECKING:
    from ..session import FeedlySession


class MixesMixin:
    """Mixin providing mixes (popular/engagement-ranked) API methods."""

    _session: FeedlySession

    def get_mix_contents(
        self,
        stream_id: str,
        *,
        count: int = 10,
        hours: int | None = None,
        newer_than: int | None = None,
        locale: str | None = None,
        unread_only: bool = False,
    ) -> MixContents:
        """Get a mix of popular entries for a stream.

        ``GET /v3/mixes/contents``
        """
        params: dict[str, Any] = {"streamId": stream_id, "count": count}
        if hours is not None:
            params["hours"] = hours
        if newer_than is not None:
            params["newerThan"] = newer_than
        if locale is not None:
            params["locale"] = locale
        if unread_only:
            params["unreadOnly"] = "true"
        data = self._session.get("/v3/mixes/contents", params=params)
        return MixContents.model_validate(data)
