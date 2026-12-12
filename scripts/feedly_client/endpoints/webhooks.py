"""Webhooks endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import Webhook

if TYPE_CHECKING:
    from ..session import FeedlySession


class WebhooksMixin:
    """Mixin providing webhook CRUD API methods."""

    _session: FeedlySession

    def get_webhooks(self) -> list[Webhook]:
        """List all webhooks.

        ``GET /v3/webhooks``
        """
        data = self._session.get("/v3/webhooks")
        return [Webhook.model_validate(w) for w in data]

    def create_webhook(
        self,
        event: str,
        url: str,
        resource_id: str,
        *,
        authorization: str | None = None,
    ) -> Webhook:
        """Create or update a webhook.

        ``POST /v3/webhooks``

        Args:
            event: Event type (e.g. ``NewEntrySaved``, ``NewWebAlertEntry``,
                   ``NewEntryPrioritized``).
            url: HTTPS webhook URL.
            resource_id: The stream/tag ID to monitor.
            authorization: Optional auth header value sent with webhook calls.
        """
        body: dict[str, Any] = {
            "event": event,
            "url": url,
            "resourceId": resource_id,
        }
        if authorization is not None:
            body["authorization"] = authorization
        data = self._session.post("/v3/webhooks", json=body)
        return Webhook.model_validate(data)

    def delete_webhook(self, webhook_id: str) -> None:
        """Delete a webhook.

        ``DELETE /v3/webhooks/:webhookId``
        """
        self._session.delete(f"/v3/webhooks/{webhook_id}")
