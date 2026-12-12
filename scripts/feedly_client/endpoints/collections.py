"""Collections endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..models import Collection

if TYPE_CHECKING:
    from ..session import FeedlySession


class CollectionsMixin:
    """Mixin providing collection-related API methods."""

    _session: FeedlySession

    def get_collections(self) -> list[Collection]:
        """List all collections (feed groups).

        ``GET /v3/collections``
        """
        data = self._session.get("/v3/collections")
        return [Collection.model_validate(c) for c in data]

    def get_collection(self, collection_id: str) -> Collection:
        """Get a single collection by ID.

        ``GET /v3/collections/:collectionId``
        """
        data = self._session.get(f"/v3/collections/{collection_id}")
        return Collection.model_validate(data)
