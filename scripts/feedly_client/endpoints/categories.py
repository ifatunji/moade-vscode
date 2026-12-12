"""Categories endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..models import Category

if TYPE_CHECKING:
    from ..session import FeedlySession


class CategoriesMixin:
    """Mixin providing category-related API methods."""

    _session: FeedlySession

    def get_categories(self) -> list[Category]:
        """List all categories for the authenticated user.

        ``GET /v3/categories``
        """
        data = self._session.get("/v3/categories")
        return [Category.model_validate(c) for c in data]

    def rename_category(self, category_id: str, label: str) -> None:
        """Rename a category.

        ``POST /v3/categories/:categoryId``
        """
        self._session.post(f"/v3/categories/{category_id}", json={"label": label})

    def delete_category(self, category_id: str) -> None:
        """Delete a category.

        ``DELETE /v3/categories/:categoryId``
        """
        self._session.delete(f"/v3/categories/{category_id}")
