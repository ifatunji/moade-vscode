"""Main FeedlyClient class that composes all endpoint mixins."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv

from .endpoints.categories import CategoriesMixin
from .endpoints.collections import CollectionsMixin
from .endpoints.entries import EntriesMixin
from .endpoints.feeds import FeedsMixin
from .endpoints.markers import MarkersMixin
from .endpoints.mixes import MixesMixin
from .endpoints.opml import OpmlMixin
from .endpoints.preferences import PreferencesMixin
from .endpoints.profile import ProfileMixin
from .endpoints.search import SearchMixin
from .endpoints.streams import StreamsMixin
from .endpoints.subscriptions import SubscriptionsMixin
from .endpoints.tags import TagsMixin
from .endpoints.webhooks import WebhooksMixin
from .session import BASE_URL, FeedlySession


class FeedlyClient(
    ProfileMixin,
    FeedsMixin,
    SubscriptionsMixin,
    CollectionsMixin,
    CategoriesMixin,
    EntriesMixin,
    StreamsMixin,
    MarkersMixin,
    TagsMixin,
    SearchMixin,
    OpmlMixin,
    PreferencesMixin,
    MixesMixin,
    WebhooksMixin,
):
    """Full-featured client for the Feedly REST API (v3).

    Usage::

        client = FeedlyClient(access_token="YOUR_TOKEN")
        profile = client.get_profile()

    Or load credentials from a ``.env`` file::

        client = FeedlyClient.from_env()
    """

    def __init__(
        self,
        access_token: str = "",
        *,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._session = FeedlySession(
            access_token=access_token,
            base_url=base_url,
            timeout=timeout,
        )

    @classmethod
    def from_env(
        cls,
        *,
        dotenv_path: str | None = None,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
    ) -> FeedlyClient:
        """Create a client using the ``FEEDLY_ACCESS_TOKEN`` env variable.

        Automatically loads a ``.env`` file if present.
        """
        load_dotenv(dotenv_path)
        token = os.environ.get("FEEDLY_ACCESS_TOKEN")
        if not token:
            raise ValueError(
                "FEEDLY_ACCESS_TOKEN environment variable is not set. "
                "Create a .env file or export the variable."
            )
        return cls(access_token=token, base_url=base_url, timeout=timeout)

    @property
    def rate_limit_count(self) -> int | None:
        """Number of API requests made (from last response header)."""
        return self._session.rate_limit_count

    @property
    def rate_limit_reset(self) -> int | None:
        """Seconds until rate-limit counter resets (from last response header)."""
        return self._session.rate_limit_reset

    def close(self) -> None:
        """Close the underlying HTTP session."""
        self._session.close()

    def __enter__(self) -> FeedlyClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"<FeedlyClient base_url={self._session.base_url!r}>"


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(FeedlyClient, source_name="feedly", timeout_getter=lambda _: 30.0)
