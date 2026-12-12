"""OPML import/export endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..session import FeedlySession


class OpmlMixin:
    """Mixin providing OPML import/export API methods."""

    _session: FeedlySession

    def export_opml(self) -> str:
        """Export the user's subscriptions as OPML XML.

        ``GET /v3/opml``
        """
        return self._session.get("/v3/opml")

    def import_opml(self, opml_xml: str) -> None:
        """Import subscriptions from an OPML XML string.

        ``POST /v3/opml``
        """
        self._session.post(
            "/v3/opml",
            content=opml_xml.encode("utf-8"),
            headers={"Content-Type": "text/xml"},
        )
