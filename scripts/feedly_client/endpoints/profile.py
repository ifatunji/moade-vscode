"""Profile endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..models import Profile

if TYPE_CHECKING:
    from ..session import FeedlySession


class ProfileMixin:
    """Mixin providing profile-related API methods."""

    _session: FeedlySession

    def get_profile(self) -> Profile:
        """Fetch the authenticated user's profile.

        ``GET /v3/profile``
        """
        data = self._session.get("/v3/profile")
        return Profile.model_validate(data)
