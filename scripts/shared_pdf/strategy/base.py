"""Base class for client-specific PDF resolution strategies.

A ``CitationResolverStrategy`` is plugged into ``attach_pdf_finder_api`` via the
``strategy_factory`` argument. It is consulted before the generic
``PDFFinder`` walk and may take full ownership of resolution or download, or
contribute extra candidates to the generic candidate pool.

Default behavior is non-overriding: every method returns either ``None`` or an
empty list, so the generic finder runs unchanged.
"""

from __future__ import annotations

from typing import List, Optional

from ..finder import PDFCandidate, PDFResolution, PDFSearchRecord


class CitationResolverStrategy:
    """Optional client-specific resolver consulted by ``attach_pdf_finder_api``."""

    def find_pdf_candidates(
        self,
        record: PDFSearchRecord,
        *,
        timeout: float,
    ) -> List[PDFCandidate]:
        """Contribute extra candidates to the generic candidate pool.

        Returned candidates are merged with those from the generic finder,
        de-duplicated by URL, then ranked by score. Override to surface
        client-specific URLs (e.g. campus catalog hits, ezproxy resolvers)
        without taking over full resolution.
        """
        return []

    def find_pdf(
        self,
        record: PDFSearchRecord,
        *,
        timeout: float,
    ) -> Optional[PDFResolution]:
        """Resolve a PDF using the strategy's own pipeline.

        Return ``None`` to defer to the generic finder. Return a
        ``PDFResolution`` to short-circuit the generic walk entirely.
        """
        return None

    def download_pdf(
        self,
        record: PDFSearchRecord,
        *,
        dest_path: Optional[str],
        filename: Optional[str],
        overwrite: bool,
        timeout: float,
    ) -> Optional[PDFResolution]:
        """Download a PDF using the strategy's own pipeline.

        Return ``None`` to defer to the generic finder's download path.
        Override when downloads need client-specific authentication or
        session state that the generic ``PDFFinder.session`` does not carry.
        """
        return None
