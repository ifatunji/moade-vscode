#!/usr/bin/env python3
"""
OpenAlex API Client

OpenAlex API (https://api.openalex.org) — free/open, no auth required:
  GET  /works?filter=title.search:{q}    — title search
  GET  /works?search={q}                 — full-text search
  GET  /autocomplete/works?q={q}         — autocomplete
  GET  /works/{id}                       — single work
  GET  /works?filter=openalex:{id1}|...  — multiple works

For more info: https://docs.openalex.org/
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session


class OpenAlexClient:
    """Client for interacting with the OpenAlex API.

    Provides methods for searching and retrieving scholarly works metadata.
    No authentication required, but mailto parameter is recommended for polite pool.
    """

    BASE_URL = "https://api.openalex.org"

    def __init__(
        self,
        mailto: Optional[str] = None,
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        retry_statuses: tuple[int, ...] = (429, 500, 502, 503, 504),
        rate_limit_per_sec: float = 10.0,
        verbose: bool = False,
    ):
        """Initialize the OpenAlex API client.

        Args:
            mailto: Email for polite pool access (recommended for better rate limits)
            timeout: Request timeout in seconds
            max_retries: Maximum number of retry attempts
            backoff_factor: Backoff factor for retries
            retry_statuses: HTTP status codes that trigger retries
            rate_limit_per_sec: Rate limit in requests per second (default 10.0 for polite pool)
            verbose: Enable verbose logging
        """
        self.mailto = mailto
        self.timeout = timeout
        self.verbose = verbose

        # Setup rate limiter (polite pool allows ~10 req/sec)
        self._rate_limiter = RateLimiter(1.0 / rate_limit_per_sec if rate_limit_per_sec > 0 else 0.0)

        # Setup session with retry logic
        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=retry_statuses,
            allowed_methods=["GET", "POST"],
        )

    def _log(self, message: str) -> None:
        """Log message if verbose mode is enabled."""
        if self.verbose:
            print(f"[OpenAlex] {message}")

    def _build_url(self, endpoint: str) -> str:
        """Build URL, appending mailto parameter for polite pool when set.

        Args:
            endpoint: API endpoint with query parameters

        Returns:
            Complete URL, with mailto appended if configured
        """
        url = f"{self.BASE_URL}{endpoint}"
        if self.mailto:
            separator = "&" if "?" in endpoint else "?"
            url += f"{separator}mailto={self.mailto}"
        return url

    def _request(
        self,
        endpoint: str,
        method: str = "GET",
    ) -> Dict[str, Any]:
        """Make HTTP request to OpenAlex API.

        Args:
            endpoint: API endpoint path with query parameters
            method: HTTP method

        Returns:
            JSON response
        """
        # Enforce rate limit
        self._rate_limiter.wait()

        url = self._build_url(endpoint)
        self._log(f"{method} {url}")

        response = self.session.request(
            method=method,
            url=url,
            timeout=self.timeout,
        )
        response.raise_for_status()

        return response.json()

    def title_search(
        self,
        query: str,
        per_page: int = 25,
        page: int = 1,
    ) -> Dict[str, Any]:
        """Search papers by title.

        Args:
            query: Search query for title matching
            per_page: Results per page (max 200)
            page: Page number

        Returns:
            Search results with metadata
        """
        encoded_query = quote(query, safe='')
        endpoint = f"/works?filter=title.search:{encoded_query}&per-page={per_page}&page={page}"
        return self._request(endpoint)

    def search(
        self,
        query: str,
        per_page: int = 25,
        page: int = 1,
    ) -> Dict[str, Any]:
        """Full-text search across works.

        Args:
            query: Search query
            per_page: Results per page (max 200)
            page: Page number

        Returns:
            Search results with metadata
        """
        params = urlencode({"search": query, "per-page": per_page, "page": page})
        endpoint = f"/works?{params}"
        return self._request(endpoint)

    def autocomplete(
        self,
        query: str,
    ) -> Dict[str, Any]:
        """Autocomplete works search.

        Useful for quick suggestions and type-ahead functionality.

        Args:
            query: Partial query for autocomplete

        Returns:
            Autocomplete suggestions
        """
        params = urlencode({"q": query})
        endpoint = f"/autocomplete/works?{params}"
        return self._request(endpoint)

    def get_work(self, work_id: str) -> Dict[str, Any]:
        """Get a single work by OpenAlex ID or DOI.

        Args:
            work_id: OpenAlex ID (e.g., "W2741809807") or DOI

        Returns:
            Work metadata
        """
        encoded_id = quote(work_id, safe='')
        endpoint = f"/works/{encoded_id}"
        return self._request(endpoint)

    def get_works(
        self,
        work_ids: List[str],
        per_page: int = 50,
    ) -> Dict[str, Any]:
        """Get multiple works by OpenAlex IDs.

        Args:
            work_ids: List of OpenAlex IDs
            per_page: Results per page (max 200)

        Returns:
            Works metadata
        """
        # Join IDs with pipe separator
        ids_filter = "|".join([quote(wid, safe='') for wid in work_ids])
        endpoint = f"/works?filter=openalex:{ids_filter}&per-page={per_page}"
        return self._request(endpoint)

    def filter_works(
        self,
        filters: Dict[str, Any],
        per_page: int = 25,
        page: int = 1,
        sort: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Advanced filtering of works.

        Args:
            filters: Dictionary of filter parameters
                    Example: {"publication_year": "2020-2023", "type": "article"}
            per_page: Results per page (max 200)
            page: Page number
            sort: Sort field (e.g., "cited_by_count:desc", "publication_date:desc")

        Returns:
            Filtered works with metadata
        """
        filter_parts = [f"{k}:{v}" for k, v in filters.items()]
        filter_string = ",".join(filter_parts)

        params = {"filter": filter_string, "per-page": per_page, "page": page}
        if sort:
            params["sort"] = sort

        query_string = urlencode(params)
        endpoint = f"/works?{query_string}"
        return self._request(endpoint)

    def get_author(self, author_id: str) -> Dict[str, Any]:
        """Get author information.

        Args:
            author_id: OpenAlex author ID (e.g., "A2208157607")

        Returns:
            Author metadata
        """
        encoded_id = quote(author_id, safe='')
        endpoint = f"/authors/{encoded_id}"
        return self._request(endpoint)

    def search_authors(
        self,
        query: str,
        per_page: int = 25,
        page: int = 1,
    ) -> Dict[str, Any]:
        """Search for authors.

        Args:
            query: Search query for author names
            per_page: Results per page
            page: Page number

        Returns:
            Author search results
        """
        params = urlencode({"search": query, "per-page": per_page, "page": page})
        endpoint = f"/authors?{params}"
        return self._request(endpoint)

    def get_institution(self, institution_id: str) -> Dict[str, Any]:
        """Get institution information.

        Args:
            institution_id: OpenAlex institution ID (e.g., "I33213144")

        Returns:
            Institution metadata
        """
        encoded_id = quote(institution_id, safe='')
        endpoint = f"/institutions/{encoded_id}"
        return self._request(endpoint)

    def get_concept(self, concept_id: str) -> Dict[str, Any]:
        """Get concept/topic information.

        Args:
            concept_id: OpenAlex concept ID (e.g., "C2778793908")

        Returns:
            Concept metadata
        """
        encoded_id = quote(concept_id, safe='')
        endpoint = f"/concepts/{encoded_id}"
        return self._request(endpoint)

    def get_works_by_author(
        self,
        author_id: str,
        per_page: int = 25,
        page: int = 1,
    ) -> Dict[str, Any]:
        """Get all works by a specific author.

        Args:
            author_id: OpenAlex author ID
            per_page: Results per page
            page: Page number

        Returns:
            Author's works
        """
        endpoint = f"/works?filter=author.id:{author_id}&per-page={per_page}&page={page}"
        return self._request(endpoint)

    def get_cited_by(
        self,
        work_id: str,
        per_page: int = 25,
        page: int = 1,
    ) -> Dict[str, Any]:
        """Get works that cite a specific work.

        Args:
            work_id: OpenAlex work ID
            per_page: Results per page
            page: Page number

        Returns:
            Citing works
        """
        endpoint = f"/works?filter=cites:{work_id}&per-page={per_page}&page={page}"
        return self._request(endpoint)

    def get_references(
        self,
        work_id: str,
        per_page: int = 25,
        page: int = 1,
    ) -> Dict[str, Any]:
        """Get works referenced by a specific work.

        Args:
            work_id: OpenAlex work ID
            per_page: Results per page
            page: Page number

        Returns:
            Referenced works
        """
        endpoint = f"/works?filter=cited_by:{work_id}&per-page={per_page}&page={page}"
        return self._request(endpoint)

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        self.session.close()


# Example usage
if __name__ == "__main__":
    # Initialize client
    client = OpenAlexClient(mailto="your.email@example.com", verbose=True)

    # Search for papers
    results = client.search("racial capitalism", per_page=5)
    print(f"Found {results.get('meta', {}).get('count', 0)} papers")
    print(f"Results: {len(results.get('results', []))}")

    # Title search
    title_results = client.title_search("theories of the state", per_page=5)
    print(f"\nTitle search: {len(title_results.get('results', []))} results")

    if title_results.get('results'):
        work = title_results['results'][0]
        work_id = work.get('id', '').split('/')[-1]

        # Get full work details
        full_work = client.get_work(work_id)
        print(f"\nWork title: {full_work.get('title')}")
        print(f"Citations: {full_work.get('cited_by_count')}")

        # Get works that cite this work
        citations = client.get_cited_by(work_id, per_page=3)
        print(f"\nWorks citing this: {len(citations.get('results', []))}")


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(OpenAlexClient, source_name="openalex")
