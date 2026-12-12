#!/usr/bin/env python3
"""
Grants.gov API Client

Grants.gov API v1 (https://api.grants.gov/v1/api) — federal funding opportunities:
  POST /search2                           — search all opportunities

Search filters:
  - agency_code: exact code (NSF, HHS-NIH11) or parent alias (NIH, DOE, DOD)
    — short parents that are not exact API codes expand to PREFIX* (e.g. NIH → HHS-NIH*)
  - applicant_type: "99" = universities, "00" = nonprofits
  - opportunity_status: "posted" (active), "forecasted" (upcoming)
  - funding_category: Research, education, etc.

For more info: https://grants.gov/api/common/search2
"""
from __future__ import annotations

import html
import re
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

_HTML_TAG_RE = re.compile(r"<[^>]+>")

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


class GrantsGovClient:
    """Client for interacting with the Grants.gov API v1.

    Provides methods for searching federal funding opportunities, filtering by
    agency, applicant type, and tracking deadlines. No authentication required
    for public search.
    """

    BASE_URL = "https://api.grants.gov/v1/api"
    FILTER_KEY_MAP = {
        "agency_code": "agencies",
        "applicant_type": "eligibilities",
        "opportunity_status": "oppStatuses",
        "funding_category": "fundingCategories",
        "funding_instrument": "fundingInstruments",
        "opportunity_number": "oppNum",
        "aln": "aln",
    }
    # Grants.gov ``agencies`` filter is exact-match unless the value contains ``*``.
    # Parent labels like NIH/HHS/DOE/DOD are NOT valid exact codes (hitCount=0).
    # Static fallback when the live agency catalog is unavailable; prefer
    # ``get_agency_catalog`` / ``coerce_agency_code(..., catalog=...)``.
    AGENCY_ALIASES = {
        "NIH": "HHS-NIH*",
        "HHS": "HHS*",
        "DOE": "DOE*",
        "DOD": "DOD*",
        "USDA": "USDA*",
        "DOS": "DOS*",
        "DOI": "DOI*",
        "DOT": "DOT*",
        "DOC": "DOC*",  # DOC alone works, but DOC* also covers DOC-EDA / DOC-NIST
        "DHS": "DHS*",
        "DOL": "DOL*",
        "HUD": "HUD*",
        "EPA": "EPA*",
        "VA": "VA*",
    }

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        retry_statuses: Tuple[int, ...] = (429, 500, 502, 503, 504),
        rate_limit_per_min: float = 60.0,
        verbose: bool = False,
        expand_parents: bool = True,
        use_agency_catalog: bool = True,
    ):
        """Initialize the Grants.gov API client.

        Args:
            api_key: Grants.gov API key (optional, for future authenticated endpoints)
            timeout: Request timeout in seconds
            max_retries: Maximum number of retry attempts
            backoff_factor: Backoff factor for retries
            retry_statuses: HTTP status codes that trigger retries
            rate_limit_per_min: Rate limit in requests per minute (default 60)
            verbose: Enable verbose logging
            expand_parents: When True (default), parent agencies with sub-agencies
                become ``PREFIX*`` filters. Set False to keep exact top-level codes
                (e.g. ``DOC`` instead of ``DOC*``).
            use_agency_catalog: When True (default), lazily fetch the live
                ``search2`` agency tree to resolve aliases (NIH, ED, …).
        """
        self.api_key = api_key
        self.timeout = timeout
        self.verbose = verbose
        self.expand_parents = expand_parents
        self.use_agency_catalog = use_agency_catalog
        self._agency_catalog: Optional[List[Dict[str, Any]]] = None

        # Setup rate limiter (60 req/min = 1 request per second)
        self._rate_limiter = RateLimiter(60.0 / rate_limit_per_min if rate_limit_per_min > 0 else 0.0)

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
            print(f"[GrantsGov] {message}")

    def _build_headers(self) -> Dict[str, str]:
        """Build request headers with optional API key.

        Returns:
            Dictionary of HTTP headers
        """
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "ifatunji-grants-gov-client/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(
        self,
        method: str,
        endpoint: str,
        json_body: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Make HTTP request to Grants.gov API with rate limiting.

        Args:
            method: HTTP method (GET or POST)
            endpoint: API endpoint path
            json_body: JSON request body for POST requests

        Returns:
            JSON response

        Raises:
            GrantsGovHTTPError: For HTTP errors
            GrantsGovRateLimitError: For rate limit errors (429)
            GrantsGovAuthError: For auth errors (401, 403)
            GrantsGovValidationError: For validation errors (400)
        """
        # Import here to avoid circular import
        try:
            from .exceptions import (
                GrantsGovAPIError,
                GrantsGovHTTPError,
                GrantsGovRateLimitError,
                GrantsGovAuthError,
                GrantsGovValidationError,
            )
        except ImportError:
            from exceptions import (  # type: ignore[no-redef]
                GrantsGovAPIError,
                GrantsGovHTTPError,
                GrantsGovRateLimitError,
                GrantsGovAuthError,
                GrantsGovValidationError,
            )

        # Enforce rate limit
        self._rate_limiter.wait()

        url = f"{self.BASE_URL}{endpoint}"
        headers = self._build_headers()

        self._log(f"{method} {url}")
        if json_body and self.verbose:
            self._log(f"Body: {json_body}")

        try:
            response = self.session.request(
                method=method,
                url=url,
                json=json_body,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise GrantsGovAPIError(f"Request timed out for {url}") from exc
        except requests.RequestException as exc:
            raise GrantsGovAPIError(f"Request failed for {url}: {exc}") from exc

        # Handle specific error cases
        if response.status_code == 429:
            raise GrantsGovRateLimitError("Rate limit exceeded. Please slow down or add an API key.")
        elif response.status_code in (401, 403):
            raise GrantsGovAuthError(f"Authentication error: {response.status_code}. Check your API key.")
        elif response.status_code == 400:
            raise GrantsGovValidationError(f"Validation error: {response.text}")
        elif response.status_code >= 400:
            raise GrantsGovHTTPError(response.status_code, url, response.text)

        try:
            return response.json()
        except requests.JSONDecodeError as exc:
            snippet = (response.text or "")[:200]
            raise GrantsGovAPIError(f"Invalid JSON from {url}: {snippet}") from exc

    def _coerce_filter_value(self, value: Any) -> str:
        """Normalize filter values for the legacy search2 payload."""
        if value is None:
            return ""
        if isinstance(value, (list, tuple, set)):
            return "|".join(str(item).strip() for item in value if str(item).strip())
        return str(value).strip()

    @classmethod
    def _resolve_agency_from_catalog(
        cls,
        code: str,
        catalog: Optional[Sequence[Dict[str, Any]]],
        *,
        expand_parents: bool,
    ) -> Optional[str]:
        """Resolve an agency token against a ``search2`` agencies tree.

        Returns None when the catalog is missing or the token is unknown so
        callers can fall back to ``AGENCY_ALIASES``.
        """
        if not catalog:
            return None
        needle = code.strip().upper()
        if not needle:
            return None

        top_by_value: Dict[str, Dict[str, Any]] = {}
        sub_by_value: Dict[str, Dict[str, Any]] = {}
        label_hits: Dict[str, List[str]] = {}

        for top in catalog:
            if not isinstance(top, dict):
                continue
            top_val = str(top.get("value") or "").strip()
            if top_val:
                top_by_value[top_val.upper()] = top
                label = str(top.get("label") or "").strip().upper()
                if label:
                    label_hits.setdefault(label, []).append(top_val)
            for sub in top.get("subAgencyOptions") or []:
                if not isinstance(sub, dict):
                    continue
                sub_val = str(sub.get("value") or "").strip()
                if not sub_val:
                    continue
                sub_by_value[sub_val.upper()] = sub
                sub_label = str(sub.get("label") or "").strip().upper()
                if sub_label:
                    label_hits.setdefault(sub_label, []).append(sub_val)
                # Tokenize labels so "NIH" matches "National Institutes of Health"
                for token in sub_label.replace("-", " ").split():
                    if len(token) >= 2:
                        label_hits.setdefault(token, []).append(sub_val)

        # Prefer top-level match first: Grants.gov often lists the parent again
        # inside subAgencyOptions (e.g. DOC → DOC), which would otherwise skip
        # PREFIX* expansion.
        if needle in top_by_value:
            top = top_by_value[needle]
            top_val = str(top.get("value") or code)
            child_vals = [
                str(s.get("value") or "")
                for s in (top.get("subAgencyOptions") or [])
                if isinstance(s, dict)
                and str(s.get("value") or "").strip()
                and str(s.get("value") or "").strip().upper() != top_val.upper()
            ]
            if child_vals and expand_parents:
                return f"{top_val}*"
            return top_val

        if needle in sub_by_value:
            exact_val = str(sub_by_value[needle].get("value") or code)
            if expand_parents:
                child_prefix = f"{needle}-"
                if any(k.startswith(child_prefix) for k in sub_by_value):
                    return f"{exact_val}*"
            return exact_val

        # Acronym / label token (e.g. NIH → HHS-NIH11 / HHS-NIH*)
        matches = label_hits.get(needle) or []
        # Also match values that embed the token as a segment (HHS-NIH11)
        if not matches:
            matches = [
                str(sub.get("value") or "")
                for sub in sub_by_value.values()
                if needle in str(sub.get("value") or "").upper()
            ]
        uniq: List[str] = []
        seen = set()
        for m in matches:
            key = m.upper()
            if key and key not in seen:
                seen.add(key)
                uniq.append(m)
        if not uniq:
            return None
        if len(uniq) == 1 and not expand_parents:
            return uniq[0]
        # Common prefix before trailing digits (HHS-NIH11 → HHS-NIH*)
        prefix = uniq[0]
        for other in uniq[1:]:
            while prefix and not other.upper().startswith(prefix.upper()):
                prefix = prefix[:-1]
        prefix = prefix.rstrip("-")
        if expand_parents and prefix and prefix.upper() != uniq[0].upper():
            return f"{prefix}*"
        if expand_parents and len(uniq) > 1:
            return f"{prefix}*" if prefix else uniq[0]
        if expand_parents and any(ch.isdigit() for ch in uniq[0]):
            # Single IC code like HHS-NIH11 — still prefer institute wildcard
            base = "".join(ch for ch in uniq[0] if not ch.isdigit()).rstrip("-")
            if base and base.upper() != uniq[0].upper():
                return f"{base}*"
        return uniq[0]

    @classmethod
    def coerce_agency_code(
        cls,
        code: str,
        *,
        expand_parents: bool = True,
        catalog: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> str:
        """Map human agency labels to Grants.gov ``agencies`` filter values.

        Exact leaf codes (``NSF``, ``HHS-NIH11``, ``DOC-EDA``) pass through.
        Parent aliases that are not valid exact codes (``NIH``, ``HHS``, ``DOE``,
        ``DOD``, …) and intermediate sub-agency parents with hyphenated child
        codes in the catalog (e.g. ``HHS-ACF`` → ``HHS-ACF*``, ``DOD-ONR`` →
        ``DOD-ONR*``) expand to prefix wildcards when ``expand_parents`` is True.
        Pipe-joined values are coerced per segment (``NIH|NSF`` → ``HHS-NIH*|NSF``).
        Already-wildcard segments pass through.

        When ``catalog`` is the live ``search2`` agencies list, resolution uses
        that tree (including ED, DHS, label tokens like NIH). Otherwise falls
        back to ``AGENCY_ALIASES``.
        """
        s = (code or "").strip()
        if not s:
            return s
        if "|" in s:
            parts = [
                cls.coerce_agency_code(
                    part,
                    expand_parents=expand_parents,
                    catalog=catalog,
                )
                for part in s.split("|")
                if part.strip()
            ]
            return "|".join(parts)
        if "*" in s:
            return s

        resolved = cls._resolve_agency_from_catalog(
            s, catalog, expand_parents=expand_parents
        )
        if resolved is not None:
            return resolved

        alias = cls.AGENCY_ALIASES.get(s.upper())
        if alias:
            if (
                not expand_parents
                and alias.endswith("*")
                and alias[:-1].upper() == s.upper()
            ):
                return s
            return alias
        return s

    def get_agency_catalog(self, *, force: bool = False) -> List[Dict[str, Any]]:
        """Return the live Grants.gov agency tree from ``search2`` (cached)."""
        if self._agency_catalog is not None and not force:
            return self._agency_catalog
        payload = self._request("POST", "/search2", json_body={"rows": 1})
        data = payload.get("data") if isinstance(payload, dict) else {}
        agencies = data.get("agencies") if isinstance(data, dict) else None
        self._agency_catalog = list(agencies or [])
        self._log(f"Cached agency catalog ({len(self._agency_catalog)} top-level)")
        return self._agency_catalog

    def _agency_catalog_for_coerce(self) -> Optional[List[Dict[str, Any]]]:
        if not self.use_agency_catalog:
            return None
        if self._agency_catalog is not None:
            return self._agency_catalog
        try:
            return self.get_agency_catalog()
        except Exception as exc:  # pragma: no cover - network soft-fail
            self._log(f"Agency catalog unavailable, using static aliases: {exc}")
            return None

    def _coerce_agency_filter(self, value: Any) -> str:
        """Normalize one or more agency codes (aliases + wildcards)."""
        if value is None:
            return ""
        catalog = self._agency_catalog_for_coerce()
        if isinstance(value, (list, tuple, set)):
            parts = [
                self.coerce_agency_code(
                    str(item),
                    expand_parents=self.expand_parents,
                    catalog=catalog,
                )
                for item in value
                if str(item).strip()
            ]
            return "|".join(p for p in parts if p)
        return self.coerce_agency_code(
            str(value),
            expand_parents=self.expand_parents,
            catalog=catalog,
        )

    def _build_search_body(
        self,
        query: Optional[str],
        filters: Optional[Dict[str, Any]],
        page_offset: int,
        page_size: int,
        sort_by: Optional[str],
        sort_order: str,
    ) -> Dict[str, Any]:
        """Build the official Grants.gov ``search2`` request body."""
        body: Dict[str, Any] = {
            "rows": min(100, max(1, page_size)),
            "startRecordNum": max(0, (max(1, page_offset) - 1) * min(100, max(1, page_size))),
        }

        if query:
            body["keyword"] = query

        if filters:
            for key, value in filters.items():
                mapped_key = self.FILTER_KEY_MAP.get(key, key)
                if mapped_key == "agencies" or key in {"agency_code", "agencies"}:
                    normalized_value = self._coerce_agency_filter(value)
                else:
                    normalized_value = self._coerce_filter_value(value)
                if normalized_value:
                    body[mapped_key] = normalized_value

        if sort_by:
            # Grants.gov exposes ``sortBy`` but the public docs do not define a
            # structured sort payload; we preserve caller intent as a compact string.
            body["sortBy"] = f"{sort_by}:{sort_order}"

        return body

    def _normalize_opportunity(
        self,
        opp: Dict[str, Any],
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Normalize search2 hits into the client's stable response shape."""
        filters = filters or {}
        applicant_type = self._coerce_filter_value(filters.get("applicant_type"))
        funding_category = self._coerce_filter_value(filters.get("funding_category"))
        opportunity_status = self._coerce_filter_value(filters.get("opportunity_status"))

        opp_applicant_types = opp.get("applicant_types") or opp.get("applicantTypes")
        if isinstance(opp_applicant_types, str):
            opp_applicant_types = [opp_applicant_types]
        elif not isinstance(opp_applicant_types, list):
            opp_applicant_types = []
        if applicant_type:
            opp_applicant_types = [applicant_type]

        return {
            "opportunity_id": opp.get("id"),
            "opportunity_number": opp.get("number"),
            "opportunity_title": opp.get("title"),
            "agency": opp.get("agency") or opp.get("agencyName") or opp.get("agencyCode"),
            "agency_code": opp.get("agencyCode"),
            "applicant_types": opp_applicant_types,
            "funding_category": (
                opp.get("fundingCategory")
                or opp.get("funding_category")
                or funding_category
            ),
            "opportunity_status": (
                opp.get("oppStatus")
                or opp.get("opportunity_status")
                or opportunity_status
            ),
            "close_date": opp.get("closeDate"),
            "post_date": opp.get("openDate"),
            "archive_date": opp.get("archiveDate"),
            "award_floor": opp.get("awardFloor"),
            "award_ceiling": opp.get("awardCeiling"),
            "estimated_funding": opp.get("estimatedFunding"),
            "description": opp.get("description"),
            "summary": opp.get("summary"),
            "eligibility_summary": opp.get("eligibilitySummary"),
            "eligibility": opp.get("eligibility") or opp.get("eligibilitySummary"),
            "raw": opp,
        }

    def _normalize_search_response(
        self,
        payload: Dict[str, Any],
        filters: Optional[Dict[str, Any]],
        page_offset: int,
        page_size: int,
    ) -> Dict[str, Any]:
        """Convert the official search2 payload into the client's stable schema."""
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        hits = data.get("oppHits", []) if isinstance(data, dict) else []
        normalized_hits = [self._normalize_opportunity(hit, filters=filters) for hit in hits]
        total = int(data.get("hitCount", 0) or 0)

        return {
            "data": normalized_hits,
            "pagination": {
                "page_offset": max(1, page_offset),
                "page_size": min(100, max(1, page_size)),
                "current_page": max(1, page_offset),
                "total": total,
                "total_items": total,
                "start_record": int(data.get("startRecord", 0) or 0),
            },
            "raw": payload,
        }

    def search_opportunities(
        self,
        query: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        page_offset: int = 1,
        page_size: int = 25,
        sort_by: Optional[str] = None,
        sort_order: str = "desc"
    ) -> Dict[str, Any]:
        """Search funding opportunities with flexible criteria.

        Args:
            query: Free-text search query (optional)
            filters: Dict with agency_code, applicant_type, funding_category,
                     opportunity_status, close_date_from, close_date_to
            page_offset: 1-based page offset (default 1)
            page_size: Results per page (1-100, default 25)
            sort_by: Sort field (post_date, close_date, opportunity_title)
            sort_order: "asc" or "desc" (default "desc")

        Returns:
            Search results with metadata

        Example:
            >>> client = GrantsGovClient()
            >>> results = client.search_opportunities(
            ...     query="artificial intelligence",
            ...     filters={"agency_code": "NSF", "applicant_type": "99"},
            ...     page_size=10
            ... )
            >>> print(f"Found {results.get('pagination', {}).get('total', 0)} opportunities")
        """
        body = self._build_search_body(
            query=query,
            filters=filters,
            page_offset=page_offset,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
        )

        payload = self._request("POST", "/search2", json_body=body)
        return self._normalize_search_response(
            payload,
            filters=filters,
            page_offset=page_offset,
            page_size=page_size,
        )

    def search_by_agency(
        self,
        agency_code: str,
        page_size: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Search opportunities from specific agency.

        Args:
            agency_code: Exact code (``NSF``, ``HHS-NIH11``) or parent alias
                (``NIH``, ``HHS``, ``DOE``, ``DOD``, ``USDA``). Aliases expand
                to Grants.gov prefix wildcards (``HHS-NIH*``, ``DOE*``, …).
                Pipe-joined values are coerced per segment (``NIH|NSF``).
            page_size: Maximum results to return
            **kwargs: Additional parameters for search_opportunities

        Returns:
            Search results with metadata

        Example:
            >>> client = GrantsGovClient()
            >>> nsf_grants = client.search_by_agency("NSF", page_size=10)
            >>> nih_grants = client.search_by_agency("NIH", page_size=10)
        """
        filters = kwargs.pop("filters", {})
        filters["agency_code"] = agency_code
        return self.search_opportunities(filters=filters, page_size=page_size, **kwargs)

    def search_by_applicant_type(
        self,
        applicant_type: str,
        page_size: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Filter by eligibility/applicant type.

        Args:
            applicant_type: Applicant type code (e.g., "99" = universities, "00" = nonprofits)
            page_size: Maximum results to return
            **kwargs: Additional parameters for search_opportunities

        Returns:
            Search results with metadata

        Example:
            >>> client = GrantsGovClient()
            >>> university_grants = client.search_by_applicant_type("99", page_size=10)
        """
        filters = kwargs.pop("filters", {})
        filters["applicant_type"] = applicant_type
        return self.search_opportunities(filters=filters, page_size=page_size, **kwargs)

    def search_by_keywords(
        self,
        keywords: List[str],
        page_size: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Search by multiple keywords (combines with AND logic).

        Args:
            keywords: List of keywords to search for
            page_size: Maximum results to return
            **kwargs: Additional parameters for search_opportunities

        Returns:
            Search results with metadata

        Example:
            >>> client = GrantsGovClient()
            >>> results = client.search_by_keywords(
            ...     ["climate", "sustainability"],
            ...     page_size=10
            ... )
        """
        query = " ".join(keywords)
        return self.search_opportunities(query=query, page_size=page_size, **kwargs)

    def search_active_opportunities(
        self,
        page_size: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Find currently open opportunities (status: posted).

        Args:
            page_size: Maximum results to return
            **kwargs: Additional parameters for search_opportunities

        Returns:
            Search results with metadata

        Example:
            >>> client = GrantsGovClient()
            >>> active = client.search_active_opportunities(page_size=20)
        """
        filters = kwargs.pop("filters", {})
        filters["opportunity_status"] = "posted"
        return self.search_opportunities(filters=filters, page_size=page_size, **kwargs)

    def search_by_funding_category(
        self,
        category: str,
        page_size: int = 25,
        **kwargs
    ) -> Dict[str, Any]:
        """Filter by funding category.

        Args:
            category: Funding category (e.g., "RA" = Research, "ED" = Education)
            page_size: Maximum results to return
            **kwargs: Additional parameters for search_opportunities

        Returns:
            Search results with metadata

        Example:
            >>> client = GrantsGovClient()
            >>> research = client.search_by_funding_category("RA", page_size=10)
        """
        filters = kwargs.pop("filters", {})
        filters["funding_category"] = category
        return self.search_opportunities(filters=filters, page_size=page_size, **kwargs)

    def iter_opportunities(
        self,
        query: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        page_size: int = 100,
        max_total: Optional[int] = None,
        **kwargs
    ) -> Iterator[Dict[str, Any]]:
        """Iterate through paginated search results automatically.

        Args:
            query: Free-text search query
            filters: Search filters dictionary
            page_size: Results per page (max 100)
            max_total: Maximum total results to yield (None for all)
            **kwargs: Additional parameters for search_opportunities

        Yields:
            Individual opportunity items

        Example:
            >>> client = GrantsGovClient()
            >>> for opp in client.iter_opportunities(
            ...     query="health",
            ...     page_size=50,
            ...     max_total=100
            ... ):
            ...     print(opp['opportunity_title'])
        """
        page_offset = 1
        total_yielded = 0
        per_page = min(page_size, 100)

        while True:
            # Check if we've reached the limit
            if max_total and total_yielded >= max_total:
                break

            # Fetch next page
            results = self.search_opportunities(
                query=query,
                filters=filters,
                page_offset=page_offset,
                page_size=per_page,
                **kwargs
            )

            items = results.get("data", [])
            if not items:
                break

            # Yield items
            for item in items:
                if max_total and total_yielded >= max_total:
                    return
                yield item
                total_yielded += 1

            # Check if there are more results
            pagination = results.get("pagination", {})
            total_items = pagination.get("total_items", 0) or pagination.get("total", 0)
            if page_offset * per_page >= total_items:
                break

            page_offset += 1

    @staticmethod
    def _label_list(items: Any) -> List[Dict[str, str]]:
        """Normalize Grants.gov id/description lists to stable dicts."""
        out: List[Dict[str, str]] = []
        if not isinstance(items, list):
            return out
        for item in items:
            if not isinstance(item, dict):
                continue
            out.append(
                {
                    "id": str(item.get("id") or "").strip(),
                    "description": str(item.get("description") or "").strip(),
                }
            )
        return out

    @staticmethod
    def _strip_html(text: Any) -> Optional[str]:
        if text is None:
            return None
        s = html.unescape(str(text))
        s = _HTML_TAG_RE.sub(" ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s or None

    @classmethod
    def normalize_opportunity_detail(cls, detail: Dict[str, Any]) -> Dict[str, Any]:
        """Flatten a ``fetchOpportunity`` payload into a stable record shape.

        ``detail`` may be the inner ``data`` object or a full API envelope with
        a ``data`` key. Attachment *metadata* (folders/files) is kept; binary
        blobs are never present in the public JSON response.
        """
        if not isinstance(detail, dict):
            return {}
        data = detail.get("data") if isinstance(detail.get("data"), dict) else detail
        synopsis = data.get("synopsis") if isinstance(data.get("synopsis"), dict) else {}
        forecast = data.get("forecast") if isinstance(data.get("forecast"), dict) else {}
        agency_details = (
            data.get("agencyDetails")
            if isinstance(data.get("agencyDetails"), dict)
            else {}
        )
        top_agency = (
            data.get("topAgencyDetails")
            if isinstance(data.get("topAgencyDetails"), dict)
            else {}
        )
        opp_id = data.get("id") or synopsis.get("opportunityId")
        opp_number = (
            data.get("opportunityNumber")
            or data.get("number")
            or synopsis.get("opportunityNumber")
        )
        opp_title = data.get("opportunityTitle") or data.get("title") or synopsis.get(
            "opportunityTitle"
        )
        agency_name = (
            synopsis.get("agencyName")
            or agency_details.get("agencyName")
            or top_agency.get("agencyName")
        )
        agency_code = (
            synopsis.get("agencyCode")
            or data.get("owningAgencyCode")
            or agency_details.get("agencyCode")
            or top_agency.get("agencyCode")
        )
        # Posted FOAs use synopsis.*; forecasts often only populate forecast.*
        synopsis_text = cls._strip_html(
            synopsis.get("synopsisDesc") or forecast.get("forecastDesc")
        )
        eligibility_text = cls._strip_html(
            synopsis.get("applicantEligibilityDesc")
            or forecast.get("applicantEligibilityDesc")
        )
        status = data.get("ost") or data.get("oppStatus")
        if isinstance(status, str):
            status = status.strip().lower() or None
        else:
            status = None
        cfda: List[str] = []
        for block in (data.get("cfdas"), data.get("alns"), synopsis.get("alns")):
            if not isinstance(block, list):
                continue
            for item in block:
                if isinstance(item, dict):
                    code = (
                        item.get("alnNumber")
                        or item.get("cfdaNumber")
                        or item.get("number")
                        or item.get("id")
                    )
                    if code:
                        cfda.append(str(code))
                elif item:
                    cfda.append(str(item))
        # Preserve order, drop dupes
        seen_cfda = set()
        cfda_unique: List[str] = []
        for code in cfda:
            if code not in seen_cfda:
                seen_cfda.add(code)
                cfda_unique.append(code)

        folders = data.get("synopsisAttachmentFolders") or []
        attachment_folders: List[Dict[str, Any]] = []
        if isinstance(folders, list):
            for folder in folders:
                if not isinstance(folder, dict):
                    continue
                files = []
                for att in folder.get("synopsisAttachments") or []:
                    if not isinstance(att, dict):
                        continue
                    files.append(
                        {
                            "id": att.get("id"),
                            "file_name": att.get("fileName"),
                            "mime_type": att.get("mimeType"),
                            "file_description": att.get("fileDescription"),
                            "file_size": att.get("fileLobSize"),
                        }
                    )
                attachment_folders.append(
                    {
                        "id": folder.get("id"),
                        "folder_type": folder.get("folderType"),
                        "folder_name": folder.get("folderName"),
                        "attachments": files,
                    }
                )

        detail_url = None
        if opp_number:
            detail_url = (
                f"https://www.grants.gov/search-results-detail/{opp_number}"
            )

        applicant_types = synopsis.get("applicantTypes") or forecast.get(
            "applicantTypes"
        )
        funding_instruments = synopsis.get("fundingInstruments") or forecast.get(
            "fundingInstruments"
        )
        funding_categories = synopsis.get("fundingActivityCategories") or forecast.get(
            "fundingActivityCategories"
        )
        contact_src = synopsis if synopsis.get("agencyContactEmail") else forecast

        return {
            "opportunity_id": str(opp_id) if opp_id is not None else None,
            "opportunity_number": opp_number,
            "opportunity_title": opp_title,
            "agency": agency_name,
            "agency_code": agency_code,
            "opportunity_status": status,
            "close_date": synopsis.get("responseDateStr")
            or synopsis.get("responseDate")
            or forecast.get("estApplicationResponseDateStr")
            or forecast.get("estApplicationResponseDate")
            or synopsis.get("closeDate")
            or data.get("originalDueDate"),
            "post_date": synopsis.get("postingDateStr")
            or synopsis.get("postingDate")
            or forecast.get("postingDateStr")
            or forecast.get("postingDate"),
            "archive_date": synopsis.get("archiveDateStr")
            or synopsis.get("archiveDate")
            or forecast.get("archiveDateStr")
            or forecast.get("archiveDate"),
            "award_floor": synopsis.get("awardFloor") or forecast.get("awardFloor"),
            "award_ceiling": synopsis.get("awardCeiling")
            or forecast.get("awardCeiling"),
            "estimated_funding": synopsis.get("estimatedFunding")
            or forecast.get("estimatedFunding"),
            "number_of_awards": synopsis.get("numberOfAwards")
            or forecast.get("numberOfAwards"),
            "cost_sharing": synopsis.get("costSharing")
            if synopsis.get("costSharing") is not None
            else forecast.get("costSharing"),
            "synopsis": synopsis_text,
            "eligibility": eligibility_text,
            "applicant_types": cls._label_list(applicant_types),
            "funding_instruments": cls._label_list(funding_instruments),
            "funding_categories": cls._label_list(funding_categories),
            "cfda": cfda_unique,
            "agency_contact": {
                "name": contact_src.get("agencyContactName"),
                "email": contact_src.get("agencyContactEmail"),
                "phone": contact_src.get("agencyContactPhone")
                or contact_src.get("agencyPhone"),
                "description": contact_src.get("agencyContactDesc"),
            },
            "url": detail_url,
            "assist_url": data.get("assistURL"),
            "attachment_folders": attachment_folders,
            "detail": data,
        }

    def fetch_opportunity(self, opportunity_id: Any) -> Dict[str, Any]:
        """Fetch full opportunity details via ``POST /fetchOpportunity``.

        Args:
            opportunity_id: Grants.gov numeric opportunity id (from search2 hits)

        Returns:
            Normalized detail record (see ``normalize_opportunity_detail``).
            The raw ``data`` object is under ``detail``.

        Raises:
            GrantsGovValidationError: when opportunity_id is empty
            GrantsGovAPIError / HTTP variants: on request failure
        """
        if opportunity_id is None or str(opportunity_id).strip() == "":
            try:
                from .exceptions import GrantsGovValidationError
            except ImportError:
                from exceptions import GrantsGovValidationError  # type: ignore[no-redef]
            raise GrantsGovValidationError("opportunity_id is required")

        try:
            oid: Any = int(str(opportunity_id).strip())
        except ValueError:
            oid = str(opportunity_id).strip()

        payload = self._request(
            "POST",
            "/fetchOpportunity",
            json_body={"opportunityId": oid},
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return self.normalize_opportunity_detail(payload if isinstance(payload, dict) else {})
        return self.normalize_opportunity_detail(data)

    def parse_opportunity(self, opp: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize key opportunity information.

        Args:
            opp: Raw opportunity data from API

        Returns:
            Normalized opportunity information with keys:
            - opportunity_id, opportunity_number, opportunity_title
            - agency, applicant_types, funding_category
            - close_date, post_date, archive_date
            - award_floor, award_ceiling, estimated_funding
            - description, summary, eligibility_summary

        Example:
            >>> client = GrantsGovClient()
            >>> results = client.search_by_agency("NSF", page_size=1)
            >>> if results.get('data'):
            ...     parsed = client.parse_opportunity(results['data'][0])
            ...     print(f"{parsed['opportunity_title']} closes {parsed['close_date']}")
        """
        return {
            "opportunity_id": opp.get("opportunity_id") or opp.get("id"),
            "opportunity_number": opp.get("opportunity_number") or opp.get("number"),
            "opportunity_title": opp.get("opportunity_title") or opp.get("title"),
            "agency": opp.get("agency") or opp.get("agencyName") or opp.get("agencyCode"),
            "applicant_types": opp.get("applicant_types", []),
            "funding_category": opp.get("funding_category") or opp.get("fundingCategory"),
            "opportunity_status": opp.get("opportunity_status") or opp.get("oppStatus"),
            "close_date": opp.get("close_date") or opp.get("closeDate"),
            "post_date": opp.get("post_date") or opp.get("openDate"),
            "archive_date": opp.get("archive_date") or opp.get("archiveDate"),
            "award_floor": opp.get("award_floor") or opp.get("awardFloor"),
            "award_ceiling": opp.get("award_ceiling") or opp.get("awardCeiling"),
            "estimated_funding": opp.get("estimated_funding") or opp.get("estimatedFunding"),
            "description": opp.get("description"),
            "summary": opp.get("summary"),
            "eligibility_summary": opp.get("eligibility_summary"),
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
    client = GrantsGovClient(verbose=True)

    # Search for grants
    results = client.search_opportunities("artificial intelligence", page_size=3)
    print(f"\nFound {results.get('pagination', {}).get('total', 0)} opportunities")

    # Agency-specific search
    nsf_grants = client.search_by_agency("NSF", page_size=2)
    print(f"\nNSF grants: {len(nsf_grants.get('data', []))}")

    # University-eligible grants
    university = client.search_by_applicant_type("99", page_size=2)
    print(f"\nUniversity-eligible: {len(university.get('data', []))}")

    # Active opportunities
    active = client.search_active_opportunities(page_size=2)
    if active.get("data"):
        for opp in active["data"]:
            parsed = client.parse_opportunity(opp)
            print(f"\n- {parsed['opportunity_title']}")
            print(f"  Agency: {parsed['agency']}")
            print(f"  Close: {parsed['close_date']}")


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(GrantsGovClient, source_name="grants_gov")
