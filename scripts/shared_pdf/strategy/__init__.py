"""Strategy interface for client-specific PDF resolution pipelines."""

from .base import CitationResolverStrategy
from .chrome import fetch_pdf_via_chrome

__all__ = ["CitationResolverStrategy", "fetch_pdf_via_chrome"]
