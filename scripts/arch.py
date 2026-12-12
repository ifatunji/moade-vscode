#!/usr/bin/env python3
"""
Internet Archive API Client

Comprehensive client for the Internet Archive (archive.org) APIs including:
  - Metadata API      – Fetch item metadata (full and partial reads)
  - Search API        – Query items via Advanced Search (Lucene syntax)
  - Scrape API        – Cursor-based deep pagination across all items
  - Download API      – Download files with pattern matching and checksum
  - Wayback Machine   – Check URL availability and get snapshots
  - CDX Server API    – Query Wayback capture index data

For more info: https://archive.org/developers/

Environment Variables (optional):
  IA_ACCESS_KEY - Internet Archive S3 access key
  IA_SECRET_KEY - Internet Archive S3 secret key
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union
from urllib.parse import quote, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

try:
    from .exceptions import (
        ArchiveAPIError,
        ArchiveChecksumError,
        ArchiveHTTPError,
        ArchiveNotFoundError,
        ArchiveRateLimitError,
        ArchiveTimeoutError,
    )
except ImportError:
    from exceptions import (  # type: ignore[no-redef]
        ArchiveAPIError,
        ArchiveChecksumError,
        ArchiveHTTPError,
        ArchiveNotFoundError,
        ArchiveRateLimitError,
        ArchiveTimeoutError,
    )


# ---------------------------------------------------------------------------
# Rate limiter (thread-safe)
# ---------------------------------------------------------------------------

try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

class InternetArchiveClient:
    """Client for interacting with Internet Archive APIs.

    Provides methods for searching, downloading, metadata operations,
    and Wayback Machine access with automatic retry logic and rate limiting.
    """

    BASE_URL = "https://archive.org"
    METADATA_URL = "https://archive.org/metadata"
    SEARCH_URL = "https://archive.org/advancedsearch.php"
    SCRAPE_URL = "https://archive.org/services/search/v1/scrape"
    WAYBACK_AVAILABLE_URL = "https://archive.org/wayback/available"
    WAYBACK_URL = "https://web.archive.org"
    CDX_URL = "https://web.archive.org/cdx/search/cdx"
    RETRY_STATUSES: Tuple[int, ...] = (429, 500, 502, 503, 504)

    def __init__(
        self,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_factor: float = 1.0,
        retry_statuses: Optional[tuple[int, ...]] = None,
        rate_limit_per_sec: float = 1.0,
        verbose: bool = False,
    ):
        """Initialize the Internet Archive API client.

        Args:
            access_key: IA-S3 access key (optional, for authenticated operations)
            secret_key: IA-S3 secret key (optional, for authenticated operations)
            timeout: Request timeout in seconds
            max_retries: Maximum number of retry attempts
            backoff_factor: Backoff factor for retries (1.0 = 1s, 2s, 4s, ...)
            retry_statuses: HTTP status codes that trigger retries
            rate_limit_per_sec: Max requests per second (default: 1.0)
            verbose: Enable verbose logging
        """
        self.access_key = access_key
        self.secret_key = secret_key
        self.timeout = timeout
        self.verbose = verbose

        statuses = retry_statuses or self.RETRY_STATUSES
        self._rate_limiter = RateLimiter(
            1.0 / rate_limit_per_sec if rate_limit_per_sec > 0 else 0.0
        )

        # Setup session with retry logic
        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=statuses,
            allowed_methods=["GET", "HEAD"],
            raise_on_status=False,
        )

        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": "moade-internet-archive/0.1.0",
        })

    @classmethod
    def from_env(cls, **kwargs: Any) -> "InternetArchiveClient":
        """Build client from environment defaults.

        Environment keys:
          - IA_ACCESS_KEY
          - IA_SECRET_KEY
        """
        if kwargs.get("access_key") is None:
            kwargs["access_key"] = (os.getenv("IA_ACCESS_KEY") or "").strip() or None
        if kwargs.get("secret_key") is None:
            kwargs["secret_key"] = (os.getenv("IA_SECRET_KEY") or "").strip() or None
        return cls(**kwargs)

    def _log(self, message: str) -> None:
        """Log message if verbose mode is enabled."""
        if self.verbose:
            print(f"[InternetArchive] {message}")

    def _request(
        self,
        method: str,
        url: str,
        **kwargs,
    ) -> requests.Response:
        """Make HTTP request with rate limiting and exception mapping.

        Args:
            method: HTTP method
            url: Request URL
            **kwargs: Additional arguments for requests

        Returns:
            Response object

        Raises:
            ArchiveRateLimitError: On HTTP 429
            ArchiveNotFoundError: On HTTP 404
            ArchiveTimeoutError: On request timeout
            ArchiveHTTPError: On any other non-success status
            ArchiveAPIError: On transport-level failures
        """
        self._rate_limiter.wait()
        self._log(f"{method} {url}")

        if "timeout" not in kwargs:
            kwargs["timeout"] = self.timeout

        try:
            response = self.session.request(method, url, **kwargs)
        except requests.Timeout as exc:
            raise ArchiveTimeoutError(f"Request timed out for {url}") from exc
        except requests.RequestException as exc:
            raise ArchiveAPIError(f"Request failed for {url}: {exc}") from exc

        if response.status_code == 429:
            raise ArchiveRateLimitError(
                "Rate limit exceeded while calling Internet Archive API."
            )
        if response.status_code == 404:
            raise ArchiveNotFoundError(f"Not found: {url}")
        if response.status_code >= 400:
            raise ArchiveHTTPError(response.status_code, url, response.text)

        return response

    def writer(self, **kwargs):
        """Return a confirmation-gated authenticated writer."""
        from .write import ArchiveWriter
        return ArchiveWriter(self, **kwargs)

    # ────────────────────────────────────────────────────────────────────────
    # Metadata API
    # ────────────────────────────────────────────────────────────────────────

    def get_metadata(self, identifier: str) -> Dict[str, Any]:
        """Get full metadata for an item.

        Args:
            identifier: Item identifier

        Returns:
            Item metadata as dictionary (top-level keys: metadata, files,
            created, d1, d2, dir, server, files_count, item_size, etc.)
        """
        url = f"{self.METADATA_URL}/{identifier}"
        response = self._request("GET", url)
        data = response.json()
        if data == {} or data == []:
            raise ArchiveNotFoundError(f"Item not found: {identifier}")
        if not isinstance(data, dict) or not isinstance(data.get("metadata"), dict):
            raise ArchiveAPIError(f"Item metadata is unavailable: {identifier}")
        return data

    def identifier_available(self, identifier: str) -> bool:
        """Check the provider's identifier reservation service; reject ambiguous responses."""
        try:
            from .write import _identifier
        except ImportError:
            raise ArchiveAPIError("Identifier availability requires the arch package") from None
        _identifier(identifier)
        response = self._request("GET", self.BASE_URL + "/services/check_identifier.php",
                                 params={"identifier": identifier, "output": "json"})
        try:
            result = response.json()
        except ValueError as exc:
            raise ArchiveAPIError("Identifier availability response is invalid") from exc
        if not isinstance(result, dict) or result.get("code") not in {"available", "not_available"}:
            raise ArchiveAPIError("Identifier availability is unknown")
        return result["code"] == "available"

    def get_metadata_field(
        self,
        identifier: str,
        field: str,
        start: Optional[int] = None,
        count: Optional[int] = None,
    ) -> Any:
        """Fetch a single metadata field (partial read).

        Supports JSON-Pointer style sub-fields (e.g. ``metadata/title``,
        ``files/0/name``) and optional array slicing via *start*/*count*.

        Args:
            identifier: Item identifier
            field: Field path (e.g. ``metadata``, ``files``, ``server``)
            start: Start index for array slicing
            count: Number of elements to return

        Returns:
            The field value (wrapped in ``{"result": ...}`` for partial reads)
        """
        url = f"{self.METADATA_URL}/{identifier}/{field}"
        params: Dict[str, Any] = {}
        if start is not None:
            params["start"] = start
        if count is not None:
            params["count"] = count

        response = self._request("GET", url, params=params or None)
        return response.json()

    def get_files(self, identifier: str) -> List[Dict[str, Any]]:
        """Get list of files for an item.

        Args:
            identifier: Item identifier

        Returns:
            List of file metadata dictionaries
        """
        metadata = self.get_metadata(identifier)
        return metadata.get("files", [])

    def get_item_info(self, identifier: str) -> Dict[str, Any]:
        """Get comprehensive item information including metadata and files.

        Args:
            identifier: Item identifier

        Returns:
            Dictionary with top-level keys from the metadata record
        """
        data = self.get_metadata(identifier)
        return {
            "metadata": data.get("metadata", {}),
            "files": data.get("files", []),
            "created": data.get("created"),
            "d1": data.get("d1"),
            "d2": data.get("d2"),
            "dir": data.get("dir"),
            "server": data.get("server"),
            "files_count": data.get("files_count"),
            "item_size": data.get("item_size"),
        }

    # ────────────────────────────────────────────────────────────────────────
    # Search API (Advanced Search)
    # ────────────────────────────────────────────────────────────────────────

    def search(
        self,
        query: str,
        fields: Optional[List[str]] = None,
        sort: Optional[str] = None,
        rows: int = 50,
        page: int = 1,
        output: str = "json",
    ) -> Dict[str, Any]:
        """Search Internet Archive items via Advanced Search.

        Limited to the first 10,000 sorted results.  For deeper traversal
        use :meth:`scrape` or :meth:`scrape_iter`.

        Args:
            query: Search query (supports Lucene syntax)
            fields: List of fields to return (default: all)
            sort: Sort field (e.g., "downloads desc", "date asc")
            rows: Number of results per page (max: 10000)
            page: Page number (1-indexed)
            output: Output format ("json" or "xml")

        Returns:
            Search results with metadata
        """
        params: Dict[str, Any] = {
            "q": query,
            "output": output,
            "rows": rows,
            "page": page,
        }

        if fields:
            params["fl[]"] = fields

        if sort:
            params["sort[]"] = sort

        response = self._request("GET", self.SEARCH_URL, params=params)
        return response.json()

    def search_items(
        self,
        query: str,
        fields: Optional[List[str]] = None,
        sort: Optional[str] = None,
        rows: int = 50,
        max_items: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Iterate through search results with automatic pagination.

        Args:
            query: Search query
            fields: List of fields to return
            sort: Sort field
            rows: Results per page
            max_items: Maximum total items to return (None = unlimited)

        Yields:
            Individual item dictionaries
        """
        page = 1
        total_retrieved = 0

        while True:
            results = self.search(query, fields=fields, sort=sort, rows=rows, page=page)
            response = results.get("response", {})
            docs = response.get("docs", [])

            if not docs:
                break

            for doc in docs:
                yield doc
                total_retrieved += 1
                if max_items and total_retrieved >= max_items:
                    return

            num_found = response.get("numFound", 0)
            if total_retrieved >= num_found:
                break

            page += 1

    def search_by_collection(
        self,
        collection: str,
        mediatype: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Search items in a specific collection.

        Args:
            collection: Collection identifier
            mediatype: Media type filter (e.g., "texts", "movies", "audio")
            **kwargs: Additional search parameters

        Returns:
            Search results
        """
        query = f"collection:{collection}"
        if mediatype:
            query += f" AND mediatype:{mediatype}"
        return self.search(query, **kwargs)

    def search_by_creator(self, creator: str, **kwargs) -> Dict[str, Any]:
        """Search items by creator.

        Args:
            creator: Creator name
            **kwargs: Additional search parameters

        Returns:
            Search results
        """
        return self.search(f"creator:{creator}", **kwargs)

    def search_by_subject(self, subject: str, **kwargs) -> Dict[str, Any]:
        """Search items by subject.

        Args:
            subject: Subject keyword
            **kwargs: Additional search parameters

        Returns:
            Search results
        """
        return self.search(f"subject:{subject}", **kwargs)

    # ────────────────────────────────────────────────────────────────────────
    # Scrape API (cursor-based deep pagination)
    # ────────────────────────────────────────────────────────────────────────

    def scrape(
        self,
        query: str,
        fields: Optional[str] = None,
        sorts: Optional[str] = None,
        count: int = 100,
        cursor: Optional[str] = None,
        total_only: bool = False,
    ) -> Dict[str, Any]:
        """Single-page call to the Scraping API.

        The Scraping API at ``/services/search/v1/scrape`` supports
        cursor-based pagination with no 10,000-result ceiling.

        Args:
            query: Lucene-style query string
            fields: Comma-delimited metadata fields to return
            sorts: Comma-delimited sort fields
            count: Number of results per page (minimum 100)
            cursor: Cursor from a previous response (omit for first page)
            total_only: If True, only the total count is returned

        Returns:
            Dictionary with ``items``, ``total``, ``count``, and ``cursor``
        """
        params: Dict[str, Any] = {"q": query, "count": count}
        if fields:
            params["fields"] = fields
        if sorts:
            params["sorts"] = sorts
        if cursor:
            params["cursor"] = cursor
        if total_only:
            params["total_only"] = "true"

        response = self._request("GET", self.SCRAPE_URL, params=params)
        return response.json()

    def scrape_iter(
        self,
        query: str,
        fields: Optional[str] = None,
        sorts: Optional[str] = None,
        count: int = 100,
        max_items: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Iterate through all scrape results following cursors automatically.

        Args:
            query: Lucene-style query string
            fields: Comma-delimited metadata fields to return
            sorts: Comma-delimited sort fields
            count: Results per page
            max_items: Stop after this many items (None = unlimited)

        Yields:
            Individual item dictionaries
        """
        cursor: Optional[str] = None
        total_yielded = 0

        while True:
            page = self.scrape(
                query, fields=fields, sorts=sorts, count=count, cursor=cursor
            )
            items = page.get("items", [])
            if not items:
                break

            for item in items:
                yield item
                total_yielded += 1
                if max_items and total_yielded >= max_items:
                    return

            cursor = page.get("cursor")
            if not cursor:
                break

    # ────────────────────────────────────────────────────────────────────────
    # Download API
    # ────────────────────────────────────────────────────────────────────────

    def get_download_url(self, identifier: str, filename: str) -> str:
        """Get direct download URL for a file.

        Args:
            identifier: Item identifier
            filename: File name

        Returns:
            Direct download URL
        """
        return f"{self.BASE_URL}/download/{identifier}/{quote(filename)}"

    def download_file(
        self,
        identifier: str,
        filename: str,
        dest_path: str,
        checksum: bool = False,
        overwrite: bool = False,
    ) -> None:
        """Download a single file from an item.

        Args:
            identifier: Item identifier
            filename: File name to download
            dest_path: Destination file path
            checksum: Verify MD5 checksum after download

        Raises:
            ArchiveChecksumError: If checksum verification fails
        """
        try:
            from .download_guard import check_destination
        except ImportError:
            from download_guard import check_destination
        if not isinstance(overwrite, bool):
            raise ArchiveAPIError("overwrite must be a boolean")
        destination = Path(dest_path).expanduser().absolute()
        check_destination(destination)
        if not overwrite and os.path.lexists(destination):
            raise ArchiveAPIError("Download destination exists; explicit overwrite required")
        url = self.get_download_url(identifier, filename)
        expected_md5 = None
        if checksum:
            file_info = next((f for f in self.get_files(identifier) if f.get("name") == filename), None)
            expected_md5 = (file_info or {}).get("md5")
            if not expected_md5:
                raise ArchiveChecksumError("Provider did not supply a checksum for this file")
        response = self._request("GET", url, stream=True)
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".arch-download-", delete=False) as temp:
                tmp_path = temp.name
                digest = hashlib.md5()
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        temp.write(chunk)
                        digest.update(chunk)
            if checksum and digest.hexdigest().lower() != str(expected_md5).lower():
                raise ArchiveChecksumError(f"Checksum mismatch for {filename}")
            check_destination(destination)
            if overwrite:
                os.replace(tmp_path, destination)
                tmp_path = None
            else:
                try:
                    os.link(tmp_path, destination)
                except FileExistsError as exc:
                    raise ArchiveAPIError("Download destination exists; explicit overwrite required") from exc
                os.unlink(tmp_path)
                tmp_path = None
        finally:
            response.close()
            if tmp_path is not None:
                os.unlink(tmp_path)

    def list_files(
        self,
        identifier: str,
        glob_pattern: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """List files in an item with optional pattern matching.

        Args:
            identifier: Item identifier
            glob_pattern: Glob pattern to filter files (e.g., "*.pdf", "*.mp4")

        Returns:
            List of file metadata dictionaries
        """
        files = self.get_files(identifier)

        if glob_pattern:
            import fnmatch
            files = [f for f in files if fnmatch.fnmatch(f.get("name", ""), glob_pattern)]

        return files

    # ────────────────────────────────────────────────────────────────────────
    # Wayback Machine API
    # ────────────────────────────────────────────────────────────────────────

    def wayback_availability(
        self,
        url: str,
        timestamp: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Check if a URL is available in the Wayback Machine.

        Args:
            url: URL to check
            timestamp: Optional timestamp (YYYYMMDDHHMMSS format)

        Returns:
            Availability information with closest snapshot
        """
        params: Dict[str, str] = {"url": url}
        if timestamp:
            params["timestamp"] = timestamp

        response = self._request("GET", self.WAYBACK_AVAILABLE_URL, params=params)
        return response.json()

    def wayback_snapshot_url(
        self,
        url: str,
        timestamp: Optional[str] = None,
    ) -> Optional[str]:
        """Get Wayback Machine snapshot URL for a given URL.

        Args:
            url: Original URL
            timestamp: Optional timestamp for specific snapshot

        Returns:
            Wayback Machine URL or None if not available
        """
        availability = self.wayback_availability(url, timestamp)
        closest = availability.get("archived_snapshots", {}).get("closest", {})
        if closest.get("available"):
            return closest["url"]
        return None

    def cdx_search(
        self,
        url: str,
        match_type: str = "exact",
        limit: Optional[int] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        filter_params: Optional[List[str]] = None,
        collapse: Optional[str] = None,
        output: str = "json",
    ) -> Union[List[Any], str]:
        """Search CDX server for URL captures.

        Args:
            url: URL to search
            match_type: Match type ("exact", "prefix", "host", "domain")
            limit: Maximum results to return
            from_date: Start date (YYYYMMDD or YYYYMMDDHHMMSS)
            to_date: End date (YYYYMMDD or YYYYMMDDHHMMSS)
            filter_params: List of filter expressions (e.g., ["statuscode:200"])
            collapse: Field to collapse on (e.g., "timestamp:10" for yearly)
            output: Output format ("json" or "text")

        Returns:
            List of captures (JSON) or raw text
        """
        params: Dict[str, Any] = {
            "url": url,
            "matchType": match_type,
            "output": output,
        }

        if limit:
            params["limit"] = limit
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date
        if filter_params:
            params["filter"] = filter_params
        if collapse:
            params["collapse"] = collapse

        response = self._request("GET", self.CDX_URL, params=params)

        if output == "json":
            return response.json()
        return response.text

    # ────────────────────────────────────────────────────────────────────────
    # Utility Methods
    # ────────────────────────────────────────────────────────────────────────

    def get_item_url(self, identifier: str) -> str:
        """Get web URL for an item.

        Args:
            identifier: Item identifier

        Returns:
            Item details page URL
        """
        return f"{self.BASE_URL}/details/{identifier}"

    def parse_identifier_from_url(self, url: str) -> Optional[str]:
        """Extract item identifier from an archive.org URL.

        Args:
            url: Archive.org URL

        Returns:
            Item identifier or None
        """
        parsed = urlparse(url)

        if "archive.org" not in parsed.netloc:
            return None

        path_parts = parsed.path.strip("/").split("/")

        if len(path_parts) >= 2 and path_parts[0] in ["details", "download", "metadata"]:
            return path_parts[1]

        return None

    def close(self) -> None:
        """Close the underlying HTTP session."""
        self.session.close()

    def __enter__(self) -> "InternetArchiveClient":
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit."""
        self.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Internet Archive API client")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # search
    p_search = subparsers.add_parser("search", help="Advanced Search")
    p_search.add_argument("query")
    p_search.add_argument("--rows", type=int, default=10)
    p_search.add_argument("--page", type=int, default=1)
    p_search.add_argument("--sort", default=None)
    p_search.add_argument("--fields", nargs="*", default=None)

    # scrape
    p_scrape = subparsers.add_parser("scrape", help="Scraping API (cursor-based)")
    p_scrape.add_argument("query")
    p_scrape.add_argument("--fields", default=None, help="Comma-delimited fields")
    p_scrape.add_argument("--count", type=int, default=100)
    p_scrape.add_argument("--total-only", action="store_true")

    # metadata
    p_meta = subparsers.add_parser("metadata", help="Fetch item metadata")
    p_meta.add_argument("identifier")
    p_meta.add_argument("--field", default=None, help="Partial field path (e.g. metadata/title)")

    # files
    p_files = subparsers.add_parser("files", help="List item files")
    p_files.add_argument("identifier")
    p_files.add_argument("--glob", default=None, help="Glob pattern (e.g. *.pdf)")

    # wayback
    p_wb = subparsers.add_parser("wayback", help="Check Wayback Machine availability")
    p_wb.add_argument("url")
    p_wb.add_argument("--timestamp", default=None)

    # cdx
    p_cdx = subparsers.add_parser("cdx", help="CDX capture search")
    p_cdx.add_argument("url")
    p_cdx.add_argument("--match-type", default="exact", choices=["exact", "prefix", "host", "domain"])
    p_cdx.add_argument("--limit", type=int, default=None)
    p_cdx.add_argument("--from-date", default=None)
    p_cdx.add_argument("--to-date", default=None)
    p_cdx.add_argument("--collapse", default=None)

    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()

    try:
        with InternetArchiveClient.from_env(verbose=True) as client:
            if args.command == "search":
                result = client.search(
                    args.query, fields=args.fields, sort=args.sort,
                    rows=args.rows, page=args.page,
                )
            elif args.command == "scrape":
                result = client.scrape(
                    args.query, fields=args.fields, count=args.count,
                    total_only=args.total_only,
                )
            elif args.command == "metadata":
                if args.field:
                    result = client.get_metadata_field(args.identifier, args.field)
                else:
                    result = client.get_metadata(args.identifier)
            elif args.command == "files":
                result = client.list_files(args.identifier, glob_pattern=args.glob)
            elif args.command == "wayback":
                result = client.wayback_availability(args.url, timestamp=args.timestamp)
            elif args.command == "cdx":
                result = client.cdx_search(
                    args.url,
                    match_type=args.match_type,
                    limit=args.limit,
                    from_date=args.from_date,
                    to_date=args.to_date,
                    collapse=args.collapse,
                )
            else:
                parser.error(f"Unknown command: {args.command}")

        if isinstance(result, (dict, list)):
            print(json.dumps(result, indent=2, default=str))
        else:
            print(str(result))
        return 0

    except ArchiveAPIError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr, flush=True)
        return 1


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys as _sys

    _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(InternetArchiveClient, source_name="arch")


if __name__ == "__main__":
    raise SystemExit(main())
