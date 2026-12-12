"""Tags (Boards) endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..models import Tag

if TYPE_CHECKING:
    from ..session import FeedlySession


class TagsMixin:
    """Mixin providing tag/board-related API methods."""

    _session: FeedlySession

    def get_tags(self) -> list[Tag]:
        """List all tags (boards) for the authenticated user.

        ``GET /v3/tags``
        """
        data = self._session.get("/v3/tags")
        return [Tag.model_validate(t) for t in data]

    def tag_entries(self, tag_id: str, entry_ids: list[str]) -> None:
        """Tag (save) one or more entries to a board.

        ``PUT /v3/tags/:tagId``
        """
        self._session.put(f"/v3/tags/{tag_id}", json={"entryIds": entry_ids})

    def untag_entries(self, tag_id: str, entry_ids: list[str]) -> None:
        """Remove tag from entries.

        ``DELETE /v3/tags/:tagId/:entryId,...``
        """
        ids_str = ",".join(entry_ids)
        self._session.delete(f"/v3/tags/{tag_id}/{ids_str}")

    def rename_tag(self, tag_id: str, label: str) -> None:
        """Rename a tag/board.

        ``POST /v3/tags/:tagId``
        """
        self._session.post(f"/v3/tags/{tag_id}", json={"label": label})

    def delete_tag(self, tag_id: str) -> None:
        """Delete a tag/board.

        ``DELETE /v3/tags/:tagId``
        """
        self._session.delete(f"/v3/tags/{tag_id}")
