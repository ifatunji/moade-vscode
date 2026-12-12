#!/usr/bin/env python3
"""
Inciteful API Client

Inciteful API — no auth required. Default academic host:
  https://api.inciteful.xyz

  GET  /paper/{id}                  — single paper by OpenAlex/DOI/PubMed ID
  GET  /paper?ids[]=...             — multiple papers (live bulk cap ~50)
  GET  /paper/search?q={query}      — paper search (live ~10 hits)
  POST /query/{id}                  — SQL query on paper's citation graph
  POST /query?ids[]=...             — SQL query on multi-paper graph
  GET  /connector?from={id}&to={id} — citation path between two papers
  GET  /export/bib?ids[]=...        — BibTeX export (chunk ids ≤50)
  GET  /export/ris?ids[]=...        — RIS export (chunk ids ≤50)

Graph ``papers`` columns (verified 2026-08 against live API):
  paper_id, title, doi, authors, journal, published_year, num_citing,
  num_cited_by, num_authors, distance, page_rank, adamic_adar, cocite.

Full ``/paper/{id}`` also returns citing[], cited_by[], pdf_urls[].
No abstracts. Graph SELECT pages are ~50 rows; COUNT(*) sees the full
seed-centered graph. This is a graph microscope, not a bulk dump of the
global index.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional, Union
from urllib.parse import quote, urlencode, urlsplit

import requests

# ``example.py`` is the executable demo. Delegating direct file execution to
# it keeps this module a normal package module and avoids ambiguous flat-module
# imports such as a process-global ``exceptions`` module.
if __name__ == "__main__" and not __package__:  # pragma: no cover - subprocess tested
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from inciteful.example import main

    main()
    raise SystemExit(0)

try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session

from .exceptions import (
    IncitefulAPIError,
    IncitefulHTTPError,
    IncitefulNotFoundError,
    IncitefulParseError,
    IncitefulRateLimitError,
)
from .export import export_corpus as _export_corpus
from .models import (
    BULK_ID_CAP,
    EXPORT_ID_CAP,
    HOSTS,
    BulkFetchReport,
    ConnectorResult,
    HarvestRecord,
    HarvestResult,
    Paper,
    canonicalize_paper_id,
    coerce_rows,
    iter_chunks,
    match_returned_ids,
    merge_graph_row,
    normalize_connector,
    normalize_paper,
    normalize_paper_ids,
    normalize_papers,
    normalize_search_hit,
    paper_dicts,
)
from .sql import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    PAPERS_SORT_COLUMNS,
    clamp_limit,
    cocite_sql,
    count_papers_sql,
    distance_histogram_sql,
    distance_sql,
    harvest_queries,
    important_sql,
    metadata_sql,
    papers_sql,
    recent_important_sql,
    schema_sql,
    similar_sql,
    title_search_sql,
    top_authors_sql,
)

# Server/transient only — 429 is mapped to IncitefulRateLimitError (no urllib3 retry).
DEFAULT_RETRY_STATUSES: tuple[int, ...] = (500, 502, 503, 504)

# Re-export helpers historically imported from this module.
__all__ = [
    "IncitefulClient",
    "PAPERS_SORT_COLUMNS",
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "DEFAULT_RETRY_STATUSES",
    "clamp_limit",
    "papers_sql",
    "canonicalize_paper_id",
]


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Parse Retry-After seconds or an HTTP date into delay seconds."""
    if not value:
        return None
    try:
        seconds = float(str(value).strip())
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except (TypeError, ValueError):
        try:
            target = parsedate_to_datetime(str(value).strip())
            if target.tzinfo is None:
                return None
            delay = target.timestamp() - datetime.now(timezone.utc).timestamp()
            return max(0.0, delay)
        except (TypeError, ValueError, OverflowError):
            return None


def _positive_float(value: Any, *, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number > 0")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number > 0") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number


def _nonnegative_float(value: Any, *, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number >= 0")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number >= 0") from exc
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{name} must be a finite number >= 0")
    return number


def _nonnegative_int(value: Any, *, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer >= 0")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be an integer >= 0")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer >= 0") from exc
    if number < 0:
        raise ValueError(f"{name} must be >= 0")
    return number


def _positive_int(value: Any, *, name: str) -> int:
    number = _nonnegative_int(value, name=name)
    if number < 1:
        raise ValueError(f"{name} must be >= 1")
    return number


def _required_text(value: Any, *, name: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        raise ValueError(f"{name} must be non-empty")
    return text


def _required_paper_id(value: Any, *, name: str = "paper_id") -> str:
    paper_id = canonicalize_paper_id(value)
    if not paper_id:
        raise ValueError(f"{name} must be a non-empty identifier or a supported identifier URL")
    return paper_id


def _validate_base_url(value: Any) -> str:
    base_url = str(value).strip().rstrip("/")
    parsed = urlsplit(base_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("base_url must be an absolute http(s) URL")
    if parsed.query or parsed.fragment:
        raise ValueError("base_url must not contain a query or fragment")
    return base_url


def _paper_lookup_key(value: Any) -> str:
    paper_id = canonicalize_paper_id(value)
    return paper_id.casefold() if paper_id.lower().startswith("10.") else paper_id


def _scalar_n(rows: list[dict[str, Any]], key: str = "n") -> Optional[int]:
    if not rows:
        return None
    row = rows[0]
    for k in (key, "c", "count", "COUNT(*)"):
        if k in row and row[k] is not None:
            try:
                return int(row[k])
            except (TypeError, ValueError):
                continue
    for v in row.values():
        try:
            return int(v)
        except (TypeError, ValueError):
            continue
    return None


class IncitefulClient:
    """Client for the Inciteful citation-graph API (no authentication)."""

    BASE_URL = HOSTS["academic"]

    def __init__(
        self,
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        retry_statuses: tuple[int, ...] = DEFAULT_RETRY_STATUSES,
        rate_limit_per_sec: float = 2.0,
        verbose: bool = False,
        base_url: Optional[str] = None,
        host: Optional[str] = None,
    ):
        """Initialize the Inciteful API client.

        Args:
            timeout: Request timeout in seconds
            max_retries: Maximum number of retry attempts for transient 5xx
            backoff_factor: Backoff factor for retries
            retry_statuses: HTTP status codes that trigger urllib3 retries.
                Default excludes 429 so :class:`IncitefulRateLimitError` surfaces
                immediately after the client-side :class:`RateLimiter` pace.
            rate_limit_per_sec: Client-side rate limit (default 2.0)
            verbose: Enable verbose logging
            base_url: Explicit API base URL override
            host: Named host key: ``academic`` (default), ``openalex``, or
                ``medical``. Ignored when *base_url* is set. Medical uses
                ``pmid:`` id dialect; academic/openalex use OpenAlex ``W*``.
        """
        timeout_value = _positive_float(timeout, name="timeout")
        retries = _nonnegative_int(max_retries, name="max_retries")
        backoff = _nonnegative_float(backoff_factor, name="backoff_factor")
        rate = _nonnegative_float(rate_limit_per_sec, name="rate_limit_per_sec")
        statuses: list[int] = []
        for status in retry_statuses:
            code = _nonnegative_int(status, name="retry status")
            if code < 100 or code > 599:
                raise ValueError("retry statuses must be valid HTTP status codes")
            if code == 429:
                raise ValueError(
                    "retry_statuses must not include 429; rate limits surface "
                    "as IncitefulRateLimitError"
                )
            if code not in statuses:
                statuses.append(code)

        if base_url is not None:
            self.base_url = _validate_base_url(base_url)
        elif host:
            key = str(host).strip().lower()
            if key not in HOSTS:
                allowed = ", ".join(sorted(HOSTS))
                raise ValueError(f"unknown host {host!r}; choose one of: {allowed}")
            self.base_url = _validate_base_url(HOSTS[key])
        else:
            self.base_url = _validate_base_url(self.BASE_URL)

        self.timeout = timeout_value
        self.verbose = bool(verbose)
        self._closed = False
        # Populated by get_papers() — requested/returned/missing id diagnostics.
        self.last_bulk: BulkFetchReport = BulkFetchReport()

        self._rate_limiter = RateLimiter(1.0 / rate if rate > 0 else 0.0)

        # raise_on_status=False so 4xx/5xx reach our status mapping (not MaxRetryError).
        self.session = build_retrying_session(
            max_retries=retries,
            backoff_factor=backoff,
            status_forcelist=tuple(statuses),
            allowed_methods=["GET", "POST"],
            raise_on_status=False,
        )

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has released this client's HTTP session."""
        return self._closed

    def close(self) -> None:
        """Close the HTTP session. Safe to call more than once."""
        if self._closed:
            return
        self.session.close()
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise IncitefulAPIError("IncitefulClient is closed")

    def _log(self, message: str) -> None:
        if self.verbose:
            print(f"[Inciteful] {message}")

    def _request(
        self,
        method: str,
        endpoint: str,
        data: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
        raw_response: bool = False,
    ) -> Union[dict[str, Any], list[Any], str]:
        self._ensure_open()
        self._rate_limiter.wait()

        url = f"{self.base_url}{endpoint}"
        self._log(f"{method} {url}")

        request_headers = dict(headers or {})

        try:
            response = self.session.request(
                method=method,
                url=url,
                data=data,
                headers=request_headers,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise IncitefulAPIError(f"Request timed out for {url}") from exc
        except requests.RequestException as exc:
            raise IncitefulAPIError(f"Request failed for {url}: {exc}") from exc

        if response.status_code == 404:
            raise IncitefulNotFoundError(url, response.text[:1000] if response.text else None)
        if response.status_code == 429:
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            msg = "Rate limit exceeded. Please slow down."
            if retry_after is not None:
                msg = f"{msg} Retry-After={retry_after}s"
            raise IncitefulRateLimitError(msg, retry_after=retry_after)
        if response.status_code >= 400:
            raise IncitefulHTTPError(
                response.status_code, url, response.text[:1000] if response.text else None
            )

        if raw_response:
            return response.text

        try:
            return response.json()
        except requests.JSONDecodeError as exc:
            snippet = (response.text or "")[:200]
            raise IncitefulParseError(f"Invalid JSON from {url}: {snippet}") from exc

    def get_paper(self, paper_id: str, *, as_dict: bool = True) -> Union[dict[str, Any], Paper]:
        """Get one paper by a recognized or opaque service-supported ID."""
        pid = _required_paper_id(paper_id)
        encoded_id = quote(pid, safe="")
        raw = self._request("GET", f"/paper/{encoded_id}")
        if not isinstance(raw, Mapping):
            raise IncitefulParseError(
                f"Expected a paper object from /paper/{encoded_id}; received {type(raw).__name__}"
            )
        paper = normalize_paper(raw)
        return paper.to_dict() if as_dict else paper

    def get_papers(
        self,
        paper_ids: Sequence[str],
        condensed: bool = False,
        *,
        as_dict: bool = True,
        return_report: bool = False,
    ) -> Any:
        """Get multiple papers by IDs.

        Automatically chunks requests to the live bulk cap (~50). Returns ``[]``
        when *paper_ids* is empty.

        The server may return fewer records than requested. After each call,
        :attr:`last_bulk` holds a :class:`BulkFetchReport` with ``requested``,
        ``returned_ids``, and ``missing``. Pass ``return_report=True`` to get
        ``(papers, report)`` instead of only the paper list.
        """
        ids = normalize_paper_ids(paper_ids)
        if not ids:
            self.last_bulk = BulkFetchReport()
            empty: list[Any] = []
            return (empty, self.last_bulk) if return_report else empty
        collected: list[Paper] = []
        seen: set[str] = set()
        for chunk in iter_chunks(ids, BULK_ID_CAP):
            params = [f"ids[]={quote(pid, safe='')}" for pid in chunk]
            params.append(f"condensed={'true' if condensed else 'false'}")
            query_string = "&".join(params)
            result = self._request("GET", f"/paper?{query_string}")
            for paper in normalize_papers(result):
                raw_key = paper.paper_id or paper.id or paper.doi or ""
                key = canonicalize_paper_id(raw_key) or raw_key
                if key.lower().startswith("10."):
                    key = key.casefold()
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                collected.append(paper)
        report = match_returned_ids(ids, collected)
        self.last_bulk = report
        if report.missing:
            self._log(
                f"bulk fetch missing {report.count_missing}/"
                f"{report.count_requested} id(s): {report.missing[:8]}"
            )
        papers_out: list[Any] = paper_dicts(collected) if as_dict else collected
        if return_report:
            return papers_out, report
        return papers_out

    def search_papers(self, query: str, *, as_dict: bool = True) -> list[Any]:
        """Search papers by query string (live page ~10; limit params ignored)."""
        search_query = _required_text(query, name="query")
        params = urlencode({"q": search_query})
        result = self._request("GET", f"/paper/search?{params}")
        hits = [normalize_search_hit(item) for item in coerce_rows(result)]
        if as_dict:
            return [h.to_dict() for h in hits]
        return hits

    def query_graph(
        self,
        paper_id: str,
        sql: str,
        prune: Optional[int] = None,
    ) -> Union[dict[str, Any], list[dict[str, Any]]]:
        """Query a paper's citation graph with SQL."""
        pid = _required_paper_id(paper_id)
        query = _required_text(sql, name="sql")
        encoded_id = quote(pid, safe="")
        endpoint = f"/query/{encoded_id}"
        if prune is not None:
            endpoint += f"?prune={_nonnegative_int(prune, name='prune')}"

        return self._request(
            "POST",
            endpoint,
            data=query,
            headers={"Content-Type": "text/plain"},
        )

    def query_multi_graph(
        self,
        paper_ids: Sequence[str],
        sql: str,
        prune: Optional[int] = None,
    ) -> Union[dict[str, Any], list[dict[str, Any]]]:
        """Query a multi-paper graph (for literature reviews)."""
        ids = normalize_paper_ids(paper_ids)
        if not ids:
            raise ValueError("paper_ids must be non-empty for query_multi_graph")
        query = _required_text(sql, name="sql")
        params = [f"ids[]={quote(pid, safe='')}" for pid in ids]
        if prune is not None:
            params.append(f"prune={_nonnegative_int(prune, name='prune')}")
        query_string = "&".join(params)

        return self._request(
            "POST",
            f"/query?{query_string}",
            data=query,
            headers={"Content-Type": "text/plain"},
        )

    def _query_seeds(
        self,
        seeds: Sequence[str],
        sql: str,
        prune: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        clean = normalize_paper_ids(seeds)
        if not clean:
            raise ValueError("seeds must be non-empty")
        if len(clean) == 1:
            raw = self.query_graph(clean[0], sql, prune=prune)
        else:
            raw = self.query_multi_graph(list(clean), sql, prune=prune)
        return coerce_rows(raw)

    def get_similar_papers(
        self,
        paper_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> list[dict[str, Any]]:
        """Get papers most similar to a seed (Adamic/Adar / bibliographic coupling)."""
        return coerce_rows(self.query_graph(paper_id, similar_sql(limit)))

    def get_important_papers(
        self,
        paper_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> list[dict[str, Any]]:
        """Get the most important papers (by ``page_rank``) in a seed paper's network."""
        return coerce_rows(self.query_graph(paper_id, important_sql(limit)))

    def get_recent_papers(
        self,
        paper_id: str,
        limit: int = DEFAULT_LIMIT,
        *,
        years: int = 5,
    ) -> list[dict[str, Any]]:
        """Recent important papers in the seed graph."""
        return coerce_rows(self.query_graph(paper_id, recent_important_sql(limit, years=years)))

    def get_cocite_papers(
        self,
        paper_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> list[dict[str, Any]]:
        """Top co-citation papers in the seed graph."""
        return coerce_rows(self.query_graph(paper_id, cocite_sql(limit)))

    def get_distance_papers(
        self,
        paper_id: str,
        distance: int = 1,
        limit: int = DEFAULT_LIMIT,
        *,
        order_by: str = "num_cited_by",
    ) -> list[dict[str, Any]]:
        return coerce_rows(
            self.query_graph(paper_id, distance_sql(distance, order_by=order_by, limit=limit))
        )

    def search_in_graph(
        self,
        paper_id: str,
        title_query: str,
        limit: int = DEFAULT_LIMIT,
    ) -> list[dict[str, Any]]:
        """Search titles within a paper's citation network."""
        return coerce_rows(self.query_graph(paper_id, title_search_sql(title_query, limit)))

    def get_top_authors(
        self,
        paper_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> list[dict[str, Any]]:
        """Top authors in a seed graph by summed partial page rank."""
        return coerce_rows(self.query_graph(paper_id, top_authors_sql(limit)))

    def graph_schema(self, paper_id: str) -> dict[str, Any]:
        """Return sqlite_master DDL + metadata for a seed graph."""
        tables = coerce_rows(self.query_graph(paper_id, schema_sql()))
        meta = coerce_rows(self.query_graph(paper_id, metadata_sql()))
        return {"tables": tables, "metadata": meta}

    def graph_stats(self, seeds: Sequence[str], prune: Optional[int] = None) -> dict[str, Any]:
        """COUNT + distance histogram diagnostics for a seed graph."""
        clean_seeds = normalize_paper_ids(seeds)
        if not clean_seeds:
            raise ValueError("seeds must be non-empty")
        count_rows = self._query_seeds(clean_seeds, count_papers_sql(), prune=prune)
        hist_rows = self._query_seeds(clean_seeds, distance_histogram_sql(), prune=prune)
        meta_rows = self._query_seeds(clean_seeds, metadata_sql(), prune=prune)
        return {
            "paper_count": _scalar_n(count_rows),
            "distance_histogram": hist_rows,
            "metadata": meta_rows[0] if meta_rows else {},
            "seeds": clean_seeds,
        }

    def get_citing_ids(self, paper_id: str) -> list[str]:
        """Return outbound citation ids from the full paper record."""
        paper = self.get_paper(paper_id, as_dict=False)
        assert isinstance(paper, Paper)
        return list(paper.citing)

    def get_cited_by_ids(self, paper_id: str) -> list[str]:
        """Return inbound citation ids from the full paper record."""
        paper = self.get_paper(paper_id, as_dict=False)
        assert isinstance(paper, Paper)
        return list(paper.cited_by)

    def get_citing_papers(
        self,
        paper_id: str,
        *,
        hydrate: bool = True,
        condensed: bool = True,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        ids = self.get_citing_ids(paper_id)
        if limit is not None:
            ids = ids[: _nonnegative_int(limit, name="limit")]
        if not hydrate:
            return [{"id": i, "paper_id": i} for i in ids]
        return self.get_papers(ids, condensed=condensed)

    def get_cited_by_papers(
        self,
        paper_id: str,
        *,
        hydrate: bool = True,
        condensed: bool = True,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        ids = self.get_cited_by_ids(paper_id)
        if limit is not None:
            ids = ids[: _nonnegative_int(limit, name="limit")]
        if not hydrate:
            return [{"id": i, "paper_id": i} for i in ids]
        return self.get_papers(ids, condensed=condensed)

    def get_pdf_urls(self, paper_id: str) -> list[str]:
        """Return ``pdf_urls`` from the full paper record (may be empty)."""
        paper = self.get_paper(paper_id, as_dict=False)
        assert isinstance(paper, Paper)
        return list(paper.pdf_urls)

    def find_connector(
        self,
        from_id: str,
        to_id: str,
        extend: int = 0,
        *,
        as_dict: bool = True,
    ) -> Union[dict[str, Any], ConnectorResult]:
        """Find citation path between two papers."""
        src = _required_paper_id(from_id, name="from_id")
        dst = _required_paper_id(to_id, name="to_id")
        extension = _nonnegative_int(extend, name="extend")
        params = urlencode({"from": src, "to": dst, "extend": extension})
        result = self._request("GET", f"/connector?{params}")
        if not isinstance(result, dict):
            result = {"data": result}
        conn = normalize_connector(result)
        return conn.to_dict() if as_dict else conn

    def connect_papers(
        self,
        from_id: str,
        to_id: str,
        *,
        extended: bool = False,
        as_dict: bool = True,
    ) -> Union[dict[str, Any], ConnectorResult]:
        """Literature connector; ``extended=True`` sets extend=5 like the official web UI."""
        return self.find_connector(from_id, to_id, extend=5 if extended else 0, as_dict=as_dict)

    def export_bibtex(self, paper_ids: Sequence[str]) -> str:
        """Export papers as BibTeX. Chunks ids to the live export cap (~50)."""
        ids = normalize_paper_ids(paper_ids)
        if not ids:
            return ""
        parts: list[str] = []
        for chunk in iter_chunks(ids, EXPORT_ID_CAP):
            params = "&".join([f"ids[]={quote(pid, safe='')}" for pid in chunk])
            result = self._request("GET", f"/export/bib?{params}", raw_response=True)
            text = result if isinstance(result, str) else str(result)
            if text.strip():
                parts.append(text.strip())
        return "\n\n".join(parts) + ("\n" if parts else "")

    def export_ris(self, paper_ids: Sequence[str]) -> str:
        """Export papers as RIS. Chunks ids to the live export cap (~50)."""
        ids = normalize_paper_ids(paper_ids)
        if not ids:
            return ""
        parts: list[str] = []
        for chunk in iter_chunks(ids, EXPORT_ID_CAP):
            params = "&".join([f"ids[]={quote(pid, safe='')}" for pid in chunk])
            result = self._request("GET", f"/export/ris?{params}", raw_response=True)
            text = result if isinstance(result, str) else str(result)
            if text.strip():
                parts.append(text.strip())
        return "\n\n".join(parts) + ("\n" if parts else "")

    def export_corpus(
        self,
        paper_ids: Iterable[str] | str,
        directory: Union[str, Path],
        *,
        formats: Iterable[str] | str = ("jsonl", "bib", "ris", "csv"),
        basename: str = "inciteful_corpus",
        hydrate: Optional[bool] = None,
        condensed: bool = False,
    ) -> dict[str, Any]:
        """Write a multi-format corpus for *paper_ids* under *directory*.

        ``hydrate=None`` (default) fetches paper records only for json/jsonl/csv.
        Bib/RIS-only exports skip bulk hydrate. See :func:`export.export_corpus`.
        """
        return _export_corpus(
            self,
            paper_ids,
            directory,
            formats=formats,
            basename=basename,
            hydrate=hydrate,
            condensed=condensed,
        )

    def harvest_graph(
        self,
        seeds: Sequence[str],
        *,
        strategies: Optional[Iterable[str] | str] = None,
        limit: int = 50,
        recent_years: int = 5,
        title_terms: Optional[Iterable[str] | str] = None,
        year_bins: Optional[Iterable[tuple[int, int]]] = None,
        prune: Optional[int] = None,
        hydrate: bool = False,
        condensed: bool = True,
        expand_depth: int = 0,
        expand_cap: int = 100,
        max_records: Optional[int] = None,
        include_authors: bool = True,
        as_dict: bool = True,
    ) -> Union[dict[str, Any], HarvestResult]:
        """Multi-strategy neighborhood harvest around one or more seeds.

        Works around the ~50-row SELECT page by unioning filtered slices
        (similar / important / recent / cocite / distance / FTS / year bins)
        and optionally expanding via each paper's citing/cited_by lists.

        This maximizes **reachable neighborhood information**, not the global DB.
        """
        clean_seeds = normalize_paper_ids(seeds)
        if not clean_seeds:
            raise ValueError("seeds must be non-empty")
        query_limit = _positive_int(limit, name="limit")
        if prune is not None:
            prune = _nonnegative_int(prune, name="prune")
        depth = _nonnegative_int(expand_depth, name="expand_depth")
        cap = _nonnegative_int(expand_cap, name="expand_cap")
        record_cap = (
            _nonnegative_int(max_records, name="max_records") if max_records is not None else None
        )

        # Build and validate every local query before any graph request. Invalid
        # strategy/window/term inputs must fail without three graph_stats calls.
        queries = harvest_queries(
            strategies,
            limit=query_limit,
            recent_years=recent_years,
            title_terms=title_terms,
            year_bins=year_bins,
        )
        if include_authors:
            if not any(name == "authors" for name, _ in queries):
                queries.append(("authors", top_authors_sql(query_limit)))
        else:
            queries = [(name, sql) for name, sql in queries if name != "authors"]

        result = HarvestResult(diagnostics={}, errors=[])
        try:
            result.diagnostics["stats"] = self.graph_stats(clean_seeds, prune=prune)
        except Exception as exc:  # noqa: BLE001 — diagnostics are best-effort
            result.errors.append({"stage": "stats", "error": str(exc)[:300]})
            result.diagnostics["stats"] = {}

        agg: dict[str, HarvestRecord] = {}
        author_rows: list[dict[str, Any]] = []

        for strategy, sql in queries:
            try:
                rows = self._query_seeds(clean_seeds, sql, prune=prune)
            except Exception as exc:  # noqa: BLE001 — continue other strategies
                result.errors.append(
                    {"stage": "query", "strategy": strategy, "error": str(exc)[:300]}
                )
                continue
            if strategy == "authors":
                author_rows.extend(rows)
                continue
            for row in rows:
                merge_graph_row(agg, row, strategy=strategy, seeds=clean_seeds)

        expanded_fetches = 0
        if depth > 0 and cap > 0:
            # BFS starts at the explicit seeds. The previous implementation
            # filled its entire cap with already-harvested rows, leaving no
            # budget for neighbors when a graph query returned >= cap rows.
            frontier = list(clean_seeds[:cap])
            seen_expand = set(frontier)
            for level in range(1, depth + 1):
                next_frontier: list[str] = []
                for pid in frontier:
                    try:
                        paper = self.get_paper(pid, as_dict=False)
                        expanded_fetches += 1
                    except Exception as exc:  # noqa: BLE001
                        result.errors.append(
                            {
                                "stage": "expand",
                                "paper_id": pid,
                                "depth": level,
                                "error": str(exc)[:300],
                            }
                        )
                        continue
                    assert isinstance(paper, Paper)
                    merge_graph_row(
                        agg,
                        paper.to_dict(),
                        strategy=f"expand_d{level}",
                        seeds=clean_seeds,
                    )
                    for nb in list(paper.citing) + list(paper.cited_by):
                        nb_id = canonicalize_paper_id(nb)
                        if not nb_id or nb_id in seen_expand:
                            continue
                        if len(seen_expand) >= cap:
                            break
                        seen_expand.add(nb_id)
                        next_frontier.append(nb_id)
                        merge_graph_row(
                            agg,
                            {"paper_id": nb_id, "id": nb_id},
                            strategy=f"expand_d{level}_neighbor",
                            seeds=clean_seeds,
                        )
                frontier = next_frontier
                if not frontier:
                    break

        records = sorted(
            agg.values(),
            key=lambda r: (-r.score, -(r.num_cited_by or 0), r.paper_id),
        )
        records_before_limit = len(records)
        if record_cap is not None:
            records = records[:record_cap]

        if hydrate and records:
            ids = [r.paper_id for r in records]
            try:
                papers, bulk = self.get_papers(ids, condensed=condensed, return_report=True)
                hydrated: dict[str, dict[str, Any]] = {}
                for p in papers:
                    for candidate in (p.get("paper_id"), p.get("id"), p.get("doi")):
                        key = _paper_lookup_key(candidate)
                        if key:
                            hydrated.setdefault(key, p)
                for rec in records:
                    payload = hydrated.get(_paper_lookup_key(rec.paper_id))
                    if payload is None and rec.doi:
                        payload = hydrated.get(_paper_lookup_key(rec.doi))
                    if payload:
                        rec.hydrated = payload
                        if not rec.doi:
                            rec.doi = payload.get("doi")
                        if not rec.title:
                            rec.title = str(payload.get("title") or "")
                        if not rec.journal:
                            rec.journal = payload.get("journal")
                        if not rec.published_year and payload.get("published_year") is not None:
                            try:
                                rec.published_year = int(payload["published_year"])
                            except (TypeError, ValueError):
                                pass
                result.diagnostics["hydrate_bulk"] = bulk.to_dict()
                if bulk.missing:
                    result.errors.append(
                        {
                            "stage": "hydrate",
                            "error": (
                                f"missing {bulk.count_missing}/{bulk.count_requested} bulk id(s)"
                            ),
                            "missing": list(bulk.missing),
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                result.errors.append({"stage": "hydrate", "error": str(exc)[:300]})

        result.records = records
        result.authors = author_rows
        result.diagnostics.update(
            {
                "strategies": [name for name, _ in queries],
                "unique_papers": len(records),
                "records_before_limit": records_before_limit,
                "author_rows": len(author_rows),
                "expand_depth": depth,
                "expand_cap": cap,
                "expanded_fetches": expanded_fetches,
                "note": (
                    "Harvest unions filtered ~50-row graph pages; it does not "
                    "download the global Inciteful index."
                ),
            }
        )
        return result.to_dict() if as_dict else result

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


def _inciteful_pdf_timeout(client: IncitefulClient) -> float:
    return float(getattr(client, "timeout", 15.0) or 15.0)


attach_pdf_finder_api(
    IncitefulClient,
    source_name="inciteful",
    timeout_getter=_inciteful_pdf_timeout,
)

_orig_find_pdf_candidates = getattr(IncitefulClient, "find_pdf_candidates", None)
if callable(_orig_find_pdf_candidates):

    def find_pdf_candidates(self, metadata=None, max_candidates=20, allowed_sources=None, **kwargs):  # type: ignore[no-redef]
        meta = dict(metadata or {})
        paper_key = (
            meta.get("id")
            or meta.get("paper_id")
            or meta.get("doi")
            or kwargs.get("id")
            or kwargs.get("doi")
        )
        native: list[str] = []
        if paper_key:
            try:
                native = list(self.get_pdf_urls(str(paper_key)))
            except Exception:
                native = []
        if native:
            meta.setdefault("pdf_urls", native)
            kwargs.setdefault("pdf_urls", native)
        return _orig_find_pdf_candidates(
            self,
            metadata=meta,
            max_candidates=max_candidates,
            allowed_sources=allowed_sources,
            **kwargs,
        )

    IncitefulClient.find_pdf_candidates = find_pdf_candidates  # type: ignore[method-assign]
