#!/usr/bin/env python3
"""
Google Books API Client

Google Books API v1 (https://www.googleapis.com/books/v1) — public book data:
  GET  /volumes?q={query}                    — general search
  GET  /volumes?q=intitle:{title}            — title search
  GET  /volumes?q=inauthor:{author}          — author search
  GET  /volumes?q=isbn:{isbn}                — ISBN lookup
  GET  /volumes?q=subject:{subject}          — subject search
  GET  /volumes/{volumeId}                   — get specific volume

For more info: https://developers.google.com/books/docs/v1/using
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Iterator, Optional, Tuple
from urllib.parse import urlencode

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


class GoogleBooksClient:
    """Client for interacting with the Google Books API v1.

    Provides methods for searching books, retrieving metadata, and ISBN lookups.
    Supports optional API key for higher rate limits.
    """

    BASE_URL = "https://www.googleapis.com/books/v1"

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        retry_statuses: Tuple[int, ...] = (429, 500, 502, 503, 504),
        rate_limit_per_sec: float = 1.0,
        verbose: bool = False,
    ):
        """Initialize the Google Books API client.

        Args:
            api_key: Google Books API key (optional, for higher rate limits)
            timeout: Request timeout in seconds
            max_retries: Maximum number of retry attempts
            backoff_factor: Backoff factor for retries
            retry_statuses: HTTP status codes that trigger retries
            rate_limit_per_sec: Rate limit in requests per second (default 1.0)
            verbose: Enable verbose logging
        """
        self.api_key = api_key
        self.timeout = timeout
        self.verbose = verbose

        # Setup rate limiter (1 request per second by default)
        self._rate_limiter = RateLimiter(1.0 / rate_limit_per_sec if rate_limit_per_sec > 0 else 0.0)

        # Setup session with retry logic
        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=retry_statuses,
            allowed_methods=["GET", "POST"],
            raise_on_status=False,
        )

    def _log(self, message: str) -> None:
        """Log message if verbose mode is enabled."""
        if self.verbose:
            print(f"[GoogleBooks] {message}")

    def _build_url(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> str:
        """Build URL with API key if configured.

        Args:
            endpoint: API endpoint path
            params: Query parameters

        Returns:
            Complete URL with parameters and API key if set
        """
        url = f"{self.BASE_URL}{endpoint}"
        if params:
            url += f"?{urlencode(params)}"

        # Add API key if provided
        if self.api_key:
            separator = "&" if "?" in url else "?"
            url += f"{separator}key={self.api_key}"

        return url

    def _request(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Make HTTP request to Google Books API with rate limiting.

        Args:
            endpoint: API endpoint path
            params: Query parameters

        Returns:
            JSON response

        Raises:
            GoogleBooksHTTPError: For HTTP errors
            GoogleBooksRateLimitError: For rate limit errors (429)
            GoogleBooksAuthError: For auth errors (401, 403)
            GoogleBooksNotFoundError: For not found errors (404)
        """
        # Import here to avoid circular import
        try:
            from .exceptions import (
                GoogleBooksHTTPError,
                GoogleBooksRateLimitError,
                GoogleBooksAuthError,
                GoogleBooksNotFoundError,
            )
        except ImportError:
            from exceptions import (  # type: ignore[no-redef]
                GoogleBooksHTTPError,
                GoogleBooksRateLimitError,
                GoogleBooksAuthError,
                GoogleBooksNotFoundError,
            )

        # Enforce rate limit
        self._rate_limiter.wait()

        url = self._build_url(endpoint, params)
        self._log(f"GET {url}")

        response = self.session.get(url, timeout=self.timeout)

        # Handle specific error cases
        if response.status_code == 429:
            raise GoogleBooksRateLimitError("Rate limit exceeded. Please slow down or add an API key.")
        elif response.status_code in (401, 403):
            raise GoogleBooksAuthError(f"Authentication error: {response.status_code}. Check your API key.")
        elif response.status_code == 404:
            raise GoogleBooksNotFoundError(f"Resource not found: {url}")
        elif response.status_code >= 400:
            raise GoogleBooksHTTPError(response.status_code, url, response.text)

        response.raise_for_status()
        return response.json()

    def search_volumes(
        self,
        query: str,
        max_results: int = 10,
        start_index: int = 0,
        order_by: Optional[str] = None,
        projection: str = "lite",
        filter_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search for books by general query.

        Args:
            query: Search query (supports special keywords like intitle:, inauthor:, isbn:)
            max_results: Results per page (default 10, max 40)
            start_index: Starting index for pagination (0-indexed)
            order_by: Sort order ("relevance" or "newest")
            projection: "lite" (default, faster) or "full" (detailed metadata)
            filter_type: Filter by type ("ebooks", "free-ebooks", "full", "paid-ebooks", "partial")

        Returns:
            Search results with metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.search_volumes("python programming", max_results=5)
            >>> print(f"Found {results['totalItems']} books")
        """
        params = {
            "q": query,
            "maxResults": min(max_results, 40),  # API max is 40
            "startIndex": start_index,
            "projection": projection,
        }

        if order_by:
            params["orderBy"] = order_by
        if filter_type:
            params["filter"] = filter_type

        return self._request("/volumes", params)

    def search_by_title(
        self,
        title: str,
        max_results: int = 10,
        **kwargs
    ) -> Dict[str, Any]:
        """Search books by title using intitle: operator.

        Args:
            title: Book title to search for
            max_results: Maximum results to return (max 40)
            **kwargs: Additional parameters for search_volumes

        Returns:
            Search results with metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.search_by_title("Clean Code")
        """
        query = f"intitle:{title}"
        return self.search_volumes(query, max_results=max_results, **kwargs)

    def search_by_author(
        self,
        author: str,
        max_results: int = 10,
        **kwargs
    ) -> Dict[str, Any]:
        """Search books by author using inauthor: operator.

        Args:
            author: Author name to search for
            max_results: Maximum results to return (max 40)
            **kwargs: Additional parameters for search_volumes

        Returns:
            Search results with metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.search_by_author("Robert Martin")
        """
        query = f"inauthor:{author}"
        return self.search_volumes(query, max_results=max_results, **kwargs)

    def search_by_isbn(self, isbn: str) -> Dict[str, Any]:
        """Search book by ISBN-10 or ISBN-13.

        Args:
            isbn: ISBN-10 or ISBN-13 number (with or without hyphens)

        Returns:
            Search results (typically 1 item if found)

        Example:
            >>> client = GoogleBooksClient()
            >>> result = client.search_by_isbn("9780134494166")
            >>> if result.get('items'):
            ...     book = result['items'][0]
            ...     print(book['volumeInfo']['title'])
        """
        # Remove hyphens and spaces from ISBN
        clean_isbn = isbn.replace("-", "").replace(" ", "")
        query = f"isbn:{clean_isbn}"
        return self.search_volumes(query, max_results=1, projection="full")

    def search_by_subject(
        self,
        subject: str,
        max_results: int = 10,
        **kwargs
    ) -> Dict[str, Any]:
        """Search books by subject using subject: operator.

        Args:
            subject: Subject/category to search for
            max_results: Maximum results to return (max 40)
            **kwargs: Additional parameters for search_volumes

        Returns:
            Search results with metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.search_by_subject("sociology")
        """
        query = f"subject:{subject}"
        return self.search_volumes(query, max_results=max_results, **kwargs)

    def search_by_publisher(
        self,
        publisher: str,
        max_results: int = 10,
        **kwargs
    ) -> Dict[str, Any]:
        """Search books by publisher using inpublisher: operator.

        Args:
            publisher: Publisher name to search for
            max_results: Maximum results to return (max 40)
            **kwargs: Additional parameters for search_volumes

        Returns:
            Search results with metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.search_by_publisher("O'Reilly")
        """
        query = f"inpublisher:{publisher}"
        return self.search_volumes(query, max_results=max_results, **kwargs)

    def get_volume(self, volume_id: str, projection: str = "full") -> Dict[str, Any]:
        """Get detailed information about a specific volume.

        Args:
            volume_id: Google Books volume ID
            projection: "lite" or "full" (default "full" for detailed metadata)

        Returns:
            Volume metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> volume = client.get_volume("9KJJYFIss_wC")
            >>> print(volume['volumeInfo']['title'])
        """
        params = {"projection": projection}
        return self._request(f"/volumes/{volume_id}", params)

    def advanced_search(
        self,
        title: Optional[str] = None,
        author: Optional[str] = None,
        publisher: Optional[str] = None,
        subject: Optional[str] = None,
        isbn: Optional[str] = None,
        max_results: int = 10,
        **kwargs
    ) -> Dict[str, Any]:
        """Build complex search queries from multiple criteria.

        Combines multiple search operators for precise results.

        Args:
            title: Title keyword(s)
            author: Author name
            publisher: Publisher name
            subject: Subject/category
            isbn: ISBN number
            max_results: Maximum results to return (max 40)
            **kwargs: Additional parameters for search_volumes

        Returns:
            Search results with metadata

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.advanced_search(
            ...     author="Bourdieu",
            ...     subject="sociology",
            ...     max_results=5
            ... )
        """
        query_parts = []

        if title:
            query_parts.append(f"intitle:{title}")
        if author:
            query_parts.append(f"inauthor:{author}")
        if publisher:
            query_parts.append(f"inpublisher:{publisher}")
        if subject:
            query_parts.append(f"subject:{subject}")
        if isbn:
            clean_isbn = isbn.replace("-", "").replace(" ", "")
            query_parts.append(f"isbn:{clean_isbn}")

        if not query_parts:
            raise ValueError("At least one search criterion must be provided")

        query = "+".join(query_parts)
        return self.search_volumes(query, max_results=max_results, **kwargs)

    def iter_search_results(
        self,
        query: str,
        max_results_per_page: int = 40,
        max_total_results: Optional[int] = None,
        **kwargs
    ) -> Iterator[Dict[str, Any]]:
        """Iterate through paginated search results.

        Handles pagination automatically using startIndex.

        Args:
            query: Search query
            max_results_per_page: Results per page (max 40)
            max_total_results: Maximum total results to yield (None for all)
            **kwargs: Additional parameters for search_volumes

        Yields:
            Individual volume items

        Example:
            >>> client = GoogleBooksClient()
            >>> for volume in client.iter_search_results("python", max_total_results=50):
            ...     print(volume['volumeInfo']['title'])
        """
        start_index = 0
        total_yielded = 0
        per_page = min(max_results_per_page, 40)

        while True:
            # Check if we've reached the limit
            if max_total_results and total_yielded >= max_total_results:
                break

            # Fetch next page
            results = self.search_volumes(
                query,
                max_results=per_page,
                start_index=start_index,
                **kwargs
            )

            items = results.get("items", [])
            if not items:
                break

            # Yield items
            for item in items:
                if max_total_results and total_yielded >= max_total_results:
                    return
                yield item
                total_yielded += 1

            # Check if there are more results.  Google Books may return
            # totalItems as null, 0, or omit it while still paging.
            raw_total = results.get("totalItems")
            try:
                total_items = int(raw_total) if raw_total is not None else 0
            except (TypeError, ValueError):
                total_items = 0
            if total_items > 0 and start_index + len(items) >= total_items:
                break
            if len(items) < per_page:
                break

            start_index += len(items)

    def parse_volume_info(self, volume: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize key volume information.

        Returns standardized structure with common fields.

        Args:
            volume: Raw volume data from API

        Returns:
            Normalized volume information with keys:
            - title, subtitle, authors, publisher, published_date
            - isbn_10, isbn_13, page_count, categories
            - description, preview_link, thumbnail

        Example:
            >>> client = GoogleBooksClient()
            >>> results = client.search_by_isbn("9780134494166")
            >>> if results.get('items'):
            ...     parsed = client.parse_volume_info(results['items'][0])
            ...     print(f"{parsed['title']} by {', '.join(parsed['authors'])}")
        """
        volume_info = volume.get("volumeInfo", {})

        # Extract ISBNs
        isbn_10 = None
        isbn_13 = None
        for identifier in volume_info.get("industryIdentifiers", []):
            if identifier.get("type") == "ISBN_10":
                isbn_10 = identifier.get("identifier")
            elif identifier.get("type") == "ISBN_13":
                isbn_13 = identifier.get("identifier")

        # Extract image links
        image_links = volume_info.get("imageLinks", {})
        thumbnail = image_links.get("thumbnail") or image_links.get("smallThumbnail")

        return {
            "volume_id": volume.get("id"),
            "title": volume_info.get("title"),
            "subtitle": volume_info.get("subtitle"),
            "authors": volume_info.get("authors", []),
            "publisher": volume_info.get("publisher"),
            "published_date": volume_info.get("publishedDate"),
            "isbn_10": isbn_10,
            "isbn_13": isbn_13,
            "page_count": volume_info.get("pageCount"),
            "categories": volume_info.get("categories", []),
            "description": volume_info.get("description"),
            "language": volume_info.get("language"),
            "preview_link": volume_info.get("previewLink"),
            "info_link": volume_info.get("infoLink"),
            "thumbnail": thumbnail,
            "ebook_available": volume.get("saleInfo", {}).get("isEbook", False),
        }

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        self.session.close()


# Example usage
if __name__ == "__main__":
    # Initialize client
    client = GoogleBooksClient(verbose=True)

    # Search for books
    results = client.search_volumes("python programming", max_results=3)
    print(f"\nFound {results.get('totalItems', 0)} books")

    # Title search
    title_results = client.search_by_title("Clean Code", max_results=2)
    print(f"\nTitle search: {len(title_results.get('items', []))} results")

    # ISBN lookup
    isbn_result = client.search_by_isbn("9780226458113")
    if isbn_result.get("items"):
        book = isbn_result["items"][0]
        parsed = client.parse_volume_info(book)
        print(f"\nISBN lookup: {parsed['title']}")
        print(f"Authors: {', '.join(parsed['authors'])}")
        print(f"Published: {parsed['published_date']}")

    # Advanced search
    advanced = client.advanced_search(author="Bourdieu", subject="sociology", max_results=2)
    print(f"\nAdvanced search: {len(advanced.get('items', []))} results")


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(GoogleBooksClient, source_name="google_books")
