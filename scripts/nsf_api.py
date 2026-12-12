#!/usr/bin/env python3
"""NSF.gov API Client

Python client for searching NSF awards, tracking PIs and institutions,
and accessing project outcomes through the NSF Award Search Web API.

API Documentation: https://resources.research.gov/common/webapi/awardapisearch-v1.htm
"""

from __future__ import annotations

import time
import threading
from typing import Dict, Any, Optional, List, Iterator, Union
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


class NSFClient:
    """Client for NSF.gov Award Search API v1.

    Provides methods for searching NSF awards by PI, institution, keywords,
    date ranges, and funding amounts. Supports project outcomes retrieval.

    Example:
        >>> with NSFClient(verbose=True) as client:
        ...     awards = client.search_by_pi("Smith, John", rpp=5)
        ...     for award in awards.get('response', {}).get('award', []):
        ...         print(f"{award['title']} - ${award['fundsObligatedAmt']}")
    """

    BASE_URL = "https://api.nsf.gov/services/v1"

    def __init__(
        self,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        rate_limit_per_sec: float = 1.0,
        verbose: bool = False
    ):
        """Initialize NSF API client.

        Args:
            timeout: Request timeout in seconds
            max_retries: Maximum retry attempts for failed requests
            backoff_factor: Exponential backoff factor for retries
            rate_limit_per_sec: Rate limit (requests per second)
            verbose: Enable verbose logging
        """
        self.base_url = self.BASE_URL
        self.timeout = timeout
        self.verbose = verbose

        # Rate limiting
        self.rate_limiter = RateLimiter(1.0 / rate_limit_per_sec)

        # HTTP session with retry logic
        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET"],
        )

    @staticmethod
    def _coerce_amount(value: Any) -> int | float:
        """Convert NSF amount fields into numeric values when possible."""
        if value in (None, ""):
            return 0
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            normalized = value.replace(",", "").strip()
            if not normalized:
                return 0
            try:
                numeric = float(normalized)
            except ValueError:
                return 0
            return int(numeric) if numeric.is_integer() else numeric
        return 0

    def search_awards(
        self,
        keyword: Optional[str] = None,
        awardee_name: Optional[str] = None,
        pd_pi_name: Optional[str] = None,
        co_pd_pi: Optional[str] = None,
        start_date_start: Optional[str] = None,
        start_date_end: Optional[str] = None,
        exp_date_start: Optional[str] = None,
        exp_date_end: Optional[str] = None,
        award_amount_low: Optional[int] = None,
        award_amount_high: Optional[int] = None,
        agency: Optional[str] = None,
        state: Optional[str] = None,
        rpp: int = 25,
        offset: int = 1,
        print_fields: Optional[str] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Search NSF awards with flexible criteria.

        Args:
            keyword: Free-text keyword search (supports Boolean operators: AND, OR, NOT)
            awardee_name: Institution/organization name
            pd_pi_name: Principal Investigator name
            co_pd_pi: Co-PI name
            start_date_start: Award start date begin (MM/DD/YYYY or YYYY-MM-DD)
            start_date_end: Award start date end
            exp_date_start: Award expiration date begin
            exp_date_end: Award expiration date end
            award_amount_low: Minimum award amount
            award_amount_high: Maximum award amount
            agency: Agency code (e.g., "NSF")
            state: State code (e.g., "WI")
            rpp: Results per page (1-25, default: 25)
            offset: Starting position (1-based, default: 1)
            print_fields: Comma-separated list of fields to return
            **kwargs: Additional query parameters

        Returns:
            JSON response with award data and pagination info

        Example:
            >>> awards = client.search_awards(
            ...     keyword="artificial intelligence",
            ...     start_date_start="01/01/2020",
            ...     start_date_end="12/31/2023",
            ...     rpp=25
            ... )
        """
        params = self._build_params(
            keyword=keyword,
            awardeeName=awardee_name,
            pdPIName=pd_pi_name,
            coPDPI=co_pd_pi,
            startDateStart=self._format_date(start_date_start) if start_date_start else None,
            startDateEnd=self._format_date(start_date_end) if start_date_end else None,
            expDateStart=self._format_date(exp_date_start) if exp_date_start else None,
            expDateEnd=self._format_date(exp_date_end) if exp_date_end else None,
            fundsObligatedAmtFrom=award_amount_low,
            fundsObligatedAmtTo=award_amount_high,
            agency=agency,
            awardeeStateCode=state,
            rpp=rpp,
            offset=offset,
            printFields=print_fields,
            **kwargs
        )

        return self._request("/awards.json", params)

    def search_by_pi(
        self,
        pi_name: str,
        rpp: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Search awards by principal investigator name.

        Args:
            pi_name: Full or partial PI name (e.g., "Smith, John" or "Smith")
            rpp: Results per page (1-25)
            **kwargs: Additional search parameters

        Returns:
            JSON response with matching awards
        """
        return self.search_awards(pd_pi_name=pi_name, rpp=rpp, **kwargs)

    def search_by_institution(
        self,
        institution_name: str,
        rpp: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Search awards by awardee/institution name.

        Args:
            institution_name: Full or partial institution name
            rpp: Results per page (1-25)
            **kwargs: Additional search parameters

        Returns:
            JSON response with matching awards
        """
        return self.search_awards(awardee_name=institution_name, rpp=rpp, **kwargs)

    def search_by_keywords(
        self,
        keywords: Union[str, List[str]],
        boolean_operator: str = "AND",
        rpp: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Search awards by keywords with Boolean operators.

        Args:
            keywords: Single keyword or list of keywords
            boolean_operator: "AND", "OR", or "NOT" (case-sensitive)
            rpp: Results per page (1-25)
            **kwargs: Additional search parameters

        Returns:
            JSON response with matching awards

        Example:
            >>> # Search for awards with all keywords
            >>> client.search_by_keywords(["climate", "change"], "AND")

            >>> # Search for awards with any keyword
            >>> client.search_by_keywords(["sociology", "anthropology"], "OR")
        """
        if isinstance(keywords, list):
            keyword_str = f" {boolean_operator} ".join(keywords)
        else:
            keyword_str = keywords

        return self.search_awards(keyword=keyword_str, rpp=rpp, **kwargs)

    def search_by_date_range(
        self,
        start_date: str,
        end_date: str,
        date_type: str = "start",
        rpp: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Search awards by date range.

        Args:
            start_date: Start of date range (YYYY-MM-DD or MM/DD/YYYY)
            end_date: End of date range
            date_type: "start" for award start date or "exp" for expiration date
            rpp: Results per page (1-25)
            **kwargs: Additional search parameters

        Returns:
            JSON response with matching awards
        """
        if date_type == "start":
            return self.search_awards(
                start_date_start=start_date,
                start_date_end=end_date,
                rpp=rpp,
                **kwargs
            )
        elif date_type == "exp":
            return self.search_awards(
                exp_date_start=start_date,
                exp_date_end=end_date,
                rpp=rpp,
                **kwargs
            )
        else:
            raise ValueError(f"Invalid date_type: {date_type}. Must be 'start' or 'exp'")

    def get_award(
        self,
        award_id: str,
        print_fields: Optional[str] = None
    ) -> Dict[str, Any]:
        """Get specific award by ID.

        Args:
            award_id: NSF award ID (e.g., "1945095")
            print_fields: Comma-separated list of fields to return

        Returns:
            JSON response with award details
        """
        params = self._build_params(
            id=award_id,
            printFields=print_fields
        )

        return self._request("/awards.json", params)

    def get_project_outcomes(
        self,
        award_id: str
    ) -> Dict[str, Any]:
        """Get project outcomes for a specific award.

        Args:
            award_id: NSF award ID

        Returns:
            JSON response with project outcomes

        Note:
            Not all awards have project outcomes. Check for empty response.
        """
        endpoint = f"/awards/{award_id}/projectoutcomes.json"
        return self._request(endpoint, {})

    def iter_awards(
        self,
        max_total: Optional[int] = None,
        page_size: int = 25,
        **search_kwargs
    ) -> Iterator[Dict[str, Any]]:
        """Iterate through paginated award results.

        Handles NSF's 3,000 record limit gracefully by stopping at that point.

        Args:
            max_total: Maximum total awards to yield (None for all available)
            page_size: Results per page (1-25)
            **search_kwargs: Arguments passed to search_awards()

        Yields:
            Individual award dictionaries

        Example:
            >>> for award in client.iter_awards(
            ...     keyword="sociology",
            ...     max_total=100,
            ...     page_size=25
            ... ):
            ...     print(award['title'])
        """
        offset = 1
        total_yielded = 0
        max_records = 3000  # NSF API limit

        while True:
            # Check if we've reached limits
            if max_total and total_yielded >= max_total:
                break
            if offset > max_records:
                self._log(f"Reached NSF API maximum of {max_records} records")
                break

            # Fetch page
            results = self.search_awards(rpp=page_size, offset=offset, **search_kwargs)
            awards = results.get('response', {}).get('award', [])

            if not awards:
                break

            # Yield awards
            for award in awards:
                if max_total and total_yielded >= max_total:
                    return
                yield award
                total_yielded += 1

            # Move to next page
            offset += page_size

            # Check if we've retrieved all available results
            if len(awards) < page_size:
                break

    def parse_award(
        self,
        award: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Extract and normalize key award information.

        Args:
            award: Raw award dictionary from API response

        Returns:
            Normalized award data with standardized keys
        """
        return {
            # Identifiers
            'id': award.get('id', ''),
            'award_number': award.get('awardNumber', ''),

            # Title and abstract
            'title': award.get('title', ''),
            'abstract_text': award.get('abstractText', ''),

            # People
            'pi_name': award.get('pdPIName', ''),
            'co_pi_name': award.get('coPDPI', ''),
            'program_officer': award.get('programOfficer', {}).get('name', '') if isinstance(award.get('programOfficer'), dict) else '',

            # Institution
            'awardee_name': award.get('awardeeName', ''),
            'awardee_city': award.get('awardeeCity', ''),
            'awardee_state': award.get('awardeeStateCode', ''),
            'awardee_zip': award.get('awardeeZipCode', ''),
            'awardee_country': award.get('awardeeCountryCode', ''),

            # Dates
            'start_date': award.get('startDate', ''),
            'end_date': award.get('endDate', ''),
            'expiration_date': award.get('expDate', ''),
            'date': award.get('date', ''),

            # Funding
            'award_amount': self._coerce_amount(award.get('fundsObligatedAmt', 0)),
            'awarded_amount_to_date': self._coerce_amount(award.get('awardedAmountToDate', 0)),

            # Agency and program
            'agency': award.get('agency', 'NSF'),
            'award_agency_code': award.get('awardAgencyCode', ''),
            'nsf_directorate': award.get('nsfDirectorate', {}).get('longName', '') if isinstance(award.get('nsfDirectorate'), dict) else '',
            'nsf_organization': award.get('nsfOrganization', {}).get('longName', '') if isinstance(award.get('nsfOrganization'), dict) else '',
            'program_element': award.get('programElement', []),
            'program_reference': award.get('programReference', []),
            'fund_program_name': award.get('fundProgramName', ''),

            # Misc
            'award_instrument': award.get('awardInstrument', {}).get('longName', '') if isinstance(award.get('awardInstrument'), dict) else '',
            'public_access_mandate': award.get('publicAccessMandate', ''),
            'transaction_type': award.get('transType', ''),
        }

    def _build_params(self, **kwargs) -> Dict[str, str]:
        """Build query parameters, filtering out None values.

        Args:
            **kwargs: Parameter name-value pairs

        Returns:
            Dictionary of non-None parameters as strings
        """
        return {
            k: str(v) for k, v in kwargs.items()
            if v is not None
        }

    def _request(
        self,
        endpoint: str,
        params: Dict[str, str]
    ) -> Dict[str, Any]:
        """Make GET request to NSF API with rate limiting and error handling.

        Args:
            endpoint: API endpoint (e.g., "/awards.json")
            params: Query parameters

        Returns:
            Parsed JSON response

        Raises:
            NSFHTTPError: For HTTP errors
            NSFRateLimitError: For rate limit errors (429)
        """
        try:
            from .exceptions import NSFHTTPError, NSFRateLimitError
        except ImportError:
            from exceptions import NSFHTTPError, NSFRateLimitError  # type: ignore[no-redef]

        # Enforce rate limit
        self.rate_limiter.wait()

        # Build URL
        url = f"{self.base_url}{endpoint}"
        if params:
            query_string = urlencode(params)
            url = f"{url}?{query_string}"

        self._log(f"GET {url}")

        response = self.session.get(
            url,
            timeout=self.timeout
        )

        # Handle specific error cases
        if response.status_code == 429:
            raise NSFRateLimitError("NSF API rate limit exceeded. Please slow down.")
        elif response.status_code >= 400:
            raise NSFHTTPError(response.status_code, url, response.text)

        return response.json()

    def _format_date(self, date_str: Optional[str]) -> Optional[str]:
        """Format date to MM/DD/YYYY format expected by NSF API.

        Args:
            date_str: Date string (YYYY-MM-DD or MM/DD/YYYY)

        Returns:
            Date in MM/DD/YYYY format
        """
        if not date_str:
            return date_str

        # If already in MM/DD/YYYY format, return as-is
        if '/' in date_str:
            return date_str

        # Convert from YYYY-MM-DD to MM/DD/YYYY
        if '-' in date_str:
            parts = date_str.split('-')
            if len(parts) == 3:
                return f"{parts[1]}/{parts[2]}/{parts[0]}"

        return date_str

    def _log(self, message: str) -> None:
        """Log message if verbose mode enabled.

        Args:
            message: Message to log
        """
        if self.verbose:
            print(f"[NSF] {message}")

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        if self.session:
            self.session.close()
        return False


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(NSFClient, source_name="nsf")
