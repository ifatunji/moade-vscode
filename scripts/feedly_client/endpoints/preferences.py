"""Preferences endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import Preferences

if TYPE_CHECKING:
    from ..session import FeedlySession

DELETE_SENTINEL = "==DELETE=="


class PreferencesMixin:
    """Mixin providing user preference API methods."""

    _session: FeedlySession

    def get_preferences(self) -> Preferences:
        """Get user preferences.

        ``GET /v3/preferences``
        """
        data = self._session.get("/v3/preferences")
        return Preferences.from_api(data)

    def update_preferences(self, prefs: dict[str, Any]) -> Preferences:
        """Update user preferences.

        ``POST /v3/preferences``

        To delete a preference, set its value to ``"==DELETE=="``.
        """
        data = self._session.post("/v3/preferences", json=prefs)
        return Preferences.from_api(data)
