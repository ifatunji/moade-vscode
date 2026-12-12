"""Subscriptions endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import Subscription

if TYPE_CHECKING:
    from ..session import FeedlySession


class SubscriptionsMixin:
    """Mixin providing subscription-related API methods."""

    _session: FeedlySession

    def get_subscriptions(self) -> list[Subscription]:
        """List all subscriptions for the authenticated user.

        ``GET /v3/subscriptions``
        """
        data = self._session.get("/v3/subscriptions")
        return [Subscription.model_validate(s) for s in data]

    def subscribe(
        self,
        feed_id: str,
        title: str | None = None,
        categories: list[dict[str, str]] | None = None,
    ) -> None:
        """Subscribe to a feed.

        ``POST /v3/subscriptions``

        Args:
            feed_id: The feed ID (e.g. ``feed/http://example.com/rss``).
            title: Optional custom title for the subscription.
            categories: Optional list of category dicts ``{"id": "...", "label": "..."}``.
        """
        body: dict[str, Any] = {"id": feed_id}
        if title is not None:
            body["title"] = title
        if categories is not None:
            body["categories"] = categories
        self._session.post("/v3/subscriptions", json=body)

    def unsubscribe(self, feed_id: str) -> None:
        """Unsubscribe from a feed.

        ``DELETE /v3/subscriptions/:feedId``
        """
        self._session.delete(f"/v3/subscriptions/{feed_id}")

    def update_subscription(
        self,
        feed_id: str,
        title: str | None = None,
        categories: list[dict[str, str]] | None = None,
    ) -> None:
        """Update a subscription (title or categories).

        ``POST /v3/subscriptions``
        """
        body: dict[str, Any] = {"id": feed_id}
        if title is not None:
            body["title"] = title
        if categories is not None:
            body["categories"] = categories
        self._session.post("/v3/subscriptions", json=body)
