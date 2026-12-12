"""Shared PDF discovery and retrieval helpers for API clients."""

try:
    from .finder import (
        PDFCandidate,
        PDFFinder,
        PDFResolution,
        PDFSearchRecord,
        attach_pdf_finder_api,
    )
    from .strategy import CitationResolverStrategy
except ModuleNotFoundError as exc:
    if exc.name != "requests":
        raise

    _missing_dependency_error = exc

    class _MissingSharedPDFDependency:
        """Placeholder that fails lazily when the optional PDF helper is used."""

        def __init__(self, *_args, **_kwargs):
            raise ModuleNotFoundError(
                "The shared PDF helper requires the optional 'requests' dependency.",
            ) from _missing_dependency_error

    PDFCandidate = _MissingSharedPDFDependency
    PDFFinder = _MissingSharedPDFDependency
    PDFResolution = _MissingSharedPDFDependency
    PDFSearchRecord = _MissingSharedPDFDependency
    CitationResolverStrategy = _MissingSharedPDFDependency

    def attach_pdf_finder_api(*_args, **_kwargs) -> None:
        """No-op when optional PDF helper dependencies are unavailable."""
        return None

# quote_pages is imported from shared_pdf.quote_pages (not re-exported here)
# so `python -m shared_pdf.quote_pages` does not double-load via package init.

__all__ = [
    "CitationResolverStrategy",
    "PDFCandidate",
    "PDFFinder",
    "PDFResolution",
    "PDFSearchRecord",
    "attach_pdf_finder_api",
]
