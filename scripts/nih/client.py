"""High-level NIH API facade client."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .http_client import HTTPConfig
from .ods import ODSAPIClient
from .reporter import NIHReporterClient


@dataclass
class NIHClientConfig:
    reporter: HTTPConfig = field(default_factory=lambda: HTTPConfig(min_interval_seconds=1.0))
    ods: HTTPConfig = field(default_factory=lambda: HTTPConfig(min_interval_seconds=0.2))


class NIHClient:
    """Aggregates RePORTER and ODS clients under one interface."""

    def __init__(self, config: Optional[NIHClientConfig] = None):
        cfg = config or NIHClientConfig()
        self.reporter = NIHReporterClient(config=cfg.reporter)
        self.ods = ODSAPIClient(config=cfg.ods)

    def close(self) -> None:
        self.reporter.close()
        self.ods.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


# Attach the shared PDF-finder API to the NIHClient *facade* (a plain
# aggregator, not a BaseAPIClient subclass). The reporter/ods sub-clients
# get it separately via the BaseAPIClient attach in http_client.py — both
# are intentional: the facade and the sub-clients each expose the finder.
attach_pdf_finder_api(NIHClient, source_name="nih", timeout_getter=lambda client: client.reporter.config.timeout)
