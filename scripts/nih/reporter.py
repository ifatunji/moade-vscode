"""Client wrapper for NIH RePORTER v2 API."""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from .exceptions import NIHRangeError
from .http_client import BaseAPIClient, HTTPConfig

REPORTER_DEFAULT_BASE_URL = "https://api.reporter.nih.gov"
PROJECTS_LIMIT_MAX = 500
PROJECTS_OFFSET_MAX = 14999
PUBLICATIONS_LIMIT_MAX = 500
PUBLICATIONS_OFFSET_MAX = 9999


def _validate_limit_offset(limit: int, offset: int, *, max_limit: int, max_offset: int, endpoint: str) -> None:
    if limit < 1 or limit > max_limit:
        raise NIHRangeError(f"{endpoint}: limit must be between 1 and {max_limit} (received {limit}).")
    if offset < 0 or offset > max_offset:
        raise NIHRangeError(f"{endpoint}: offset must be between 0 and {max_offset} (received {offset}).")


def assert_snake_case_keys(value: Any, *, path: str = "payload") -> None:
    """Reject camelCase / PascalCase keys in RePORTER request trees.

    RePORTER v2 silently ignores non-snake_case criteria keys and returns the
    unfiltered corpus (~3M projects). Catch that footgun before the request.
    """
    if isinstance(value, Mapping):
        for key, child in value.items():
            key_s = str(key)
            if any(ch.isupper() for ch in key_s):
                raise NIHRangeError(
                    f"{path}.{key_s}: RePORTER v2 requires snake_case keys; "
                    "camelCase is ignored and returns the unfiltered corpus."
                )
            assert_snake_case_keys(child, path=f"{path}.{key_s}")
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            assert_snake_case_keys(child, path=f"{path}[{idx}]")


def _payload_limit_offset(
    payload: Mapping[str, Any],
    *,
    default_limit: int,
    default_offset: int,
) -> Tuple[int, int]:
    try:
        limit = int(payload["limit"]) if "limit" in payload else default_limit
        offset = int(payload["offset"]) if "offset" in payload else default_offset
    except (TypeError, ValueError) as exc:
        raise NIHRangeError(f"payload limit/offset must be integers ({exc}).") from exc
    return limit, offset


def normalize_reporter_search_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return url
    if url.startswith("https:/") and not url.startswith("https://"):
        return url.replace("https:/", "https://", 1)
    return url


class NIHReporterClient(BaseAPIClient):
    """Python interface for NIH RePORTER's project/publication search endpoints."""

    def __init__(self, config: Optional[HTTPConfig] = None, base_url: str = REPORTER_DEFAULT_BASE_URL):
        # RePORTER explicitly recommends <= 1 request/sec for quality-of-service.
        config = config or HTTPConfig(min_interval_seconds=1.0)
        super().__init__(base_url=base_url, config=config)

    def search_projects(
        self,
        *,
        criteria: Optional[Mapping[str, Any]] = None,
        search_id: Optional[str] = None,
        include_fields: Optional[List[str]] = None,
        exclude_fields: Optional[List[str]] = None,
        offset: int = 0,
        limit: int = 50,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
        raw_payload: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        # RePORTER v2 expects snake_case request keys (fiscal_years, pi_names,
        # advanced_text_search, …). CamelCase is silently ignored and returns
        # the unfiltered corpus (~3M projects) — do not rewrite keys.
        if raw_payload is not None:
            payload = dict(raw_payload)
            limit, offset = _payload_limit_offset(
                payload, default_limit=limit, default_offset=offset
            )
        else:
            if search_id and criteria:
                raise NIHRangeError("Provide either search_id or criteria for projects search, not both.")
            payload = {"offset": offset, "limit": limit}
            if search_id:
                payload["search_id"] = search_id
            else:
                payload["criteria"] = dict(criteria or {})
            if include_fields is not None:
                payload["include_fields"] = include_fields
            if exclude_fields is not None:
                payload["exclude_fields"] = exclude_fields
            if sort_field is not None:
                payload["sort_field"] = sort_field
            if sort_order is not None:
                payload["sort_order"] = sort_order

        _validate_limit_offset(
            limit,
            offset,
            max_limit=PROJECTS_LIMIT_MAX,
            max_offset=PROJECTS_OFFSET_MAX,
            endpoint="/v2/projects/search",
        )
        assert_snake_case_keys(payload)
        return self.get_json("POST", "/v2/projects/search", json_body=payload)

    def search_publications(
        self,
        *,
        criteria: Optional[Mapping[str, Any]] = None,
        offset: int = 0,
        limit: int = 50,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
        raw_payload: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        if raw_payload is not None:
            payload = dict(raw_payload)
            limit, offset = _payload_limit_offset(
                payload, default_limit=limit, default_offset=offset
            )
        else:
            payload = {"criteria": dict(criteria or {}), "offset": offset, "limit": limit}
            if sort_field is not None:
                payload["sort_field"] = sort_field
            if sort_order is not None:
                payload["sort_order"] = sort_order

        _validate_limit_offset(
            limit,
            offset,
            max_limit=PUBLICATIONS_LIMIT_MAX,
            max_offset=PUBLICATIONS_OFFSET_MAX,
            endpoint="/v2/publications/search",
        )
        assert_snake_case_keys(payload)
        return self.get_json("POST", "/v2/publications/search", json_body=payload)

    def iter_projects(
        self,
        *,
        criteria: Mapping[str, Any],
        page_size: int = PROJECTS_LIMIT_MAX,
        start_offset: int = 0,
        include_fields: Optional[List[str]] = None,
        exclude_fields: Optional[List[str]] = None,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
        max_records: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        _validate_limit_offset(
            page_size,
            start_offset,
            max_limit=PROJECTS_LIMIT_MAX,
            max_offset=PROJECTS_OFFSET_MAX,
            endpoint="/v2/projects/search",
        )
        yielded = 0
        offset = start_offset

        while True:
            response = self.search_projects(
                criteria=criteria,
                include_fields=include_fields,
                exclude_fields=exclude_fields,
                offset=offset,
                limit=page_size,
                sort_field=sort_field,
                sort_order=sort_order,
            )
            results = response.get("results") or []
            meta = response.get("meta") or {}
            total = int(meta.get("total") or 0)

            for item in results:
                yield item
                yielded += 1
                if max_records is not None and yielded >= max_records:
                    return

            if not results:
                return

            offset += len(results)
            if total and offset >= total:
                return
            if offset > PROJECTS_OFFSET_MAX:
                raise NIHRangeError(
                    "Projects pagination exceeded offset 14,999. "
                    "Use NIH ExPORTER bulk files for larger extracts."
                )

    def iter_publications(
        self,
        *,
        criteria: Mapping[str, Any],
        page_size: int = PUBLICATIONS_LIMIT_MAX,
        start_offset: int = 0,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
        max_records: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        _validate_limit_offset(
            page_size,
            start_offset,
            max_limit=PUBLICATIONS_LIMIT_MAX,
            max_offset=PUBLICATIONS_OFFSET_MAX,
            endpoint="/v2/publications/search",
        )
        yielded = 0
        offset = start_offset

        while True:
            response = self.search_publications(
                criteria=criteria,
                offset=offset,
                limit=page_size,
                sort_field=sort_field,
                sort_order=sort_order,
            )
            results = response.get("results") or []
            meta = response.get("meta") or {}
            total = int(meta.get("total") or 0)

            for item in results:
                yield item
                yielded += 1
                if max_records is not None and yielded >= max_records:
                    return

            if not results:
                return

            offset += len(results)
            if total and offset >= total:
                return
            if offset > PUBLICATIONS_OFFSET_MAX:
                raise NIHRangeError(
                    "Publications pagination exceeded offset 9,999. "
                    "Narrow criteria or split by date/year."
                )

    def search_by_pi_name(
        self,
        *,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        any_name: Optional[str] = None,
        fiscal_years: Optional[List[int]] = None,
        include_fields: Optional[List[str]] = None,
        exclude_fields: Optional[List[str]] = None,
        offset: int = 0,
        limit: int = 50,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search projects by Principal Investigator name.

        Args:
            first_name: PI first name (partial match supported)
            last_name: PI last name (partial match supported)
            any_name: Search across all PI name fields
            fiscal_years: Optional list of fiscal years to filter
            include_fields: Fields to include in response
            exclude_fields: Fields to exclude from response
            offset: Starting offset for pagination
            limit: Number of results per page (max 500)
            sort_field: Field to sort by
            sort_order: Sort order ("asc" or "desc")

        Returns:
            Dict containing search results and metadata
        """
        pi_names = {}
        if first_name:
            pi_names["first_name"] = first_name
        if last_name:
            pi_names["last_name"] = last_name
        if any_name:
            pi_names["any_name"] = any_name

        if not pi_names:
            raise NIHRangeError("At least one of first_name, last_name, or any_name must be provided.")

        criteria: Dict[str, Any] = {"pi_names": [pi_names]}
        if fiscal_years:
            criteria["fiscal_years"] = fiscal_years

        return self.search_projects(
            criteria=criteria,
            include_fields=include_fields,
            exclude_fields=exclude_fields,
            offset=offset,
            limit=limit,
            sort_field=sort_field,
            sort_order=sort_order,
        )

    def search_by_organization(
        self,
        *,
        org_name: str,
        exact_match: bool = False,
        fiscal_years: Optional[List[int]] = None,
        include_active_projects: Optional[bool] = None,
        include_fields: Optional[List[str]] = None,
        exclude_fields: Optional[List[str]] = None,
        offset: int = 0,
        limit: int = 50,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search projects by organization name.

        Args:
            org_name: Organization name to search
            exact_match: If True, require exact match; otherwise fuzzy match
            fiscal_years: Optional list of fiscal years to filter
            include_active_projects: If True, only return active projects
            include_fields: Fields to include in response
            exclude_fields: Fields to exclude from response
            offset: Starting offset for pagination
            limit: Number of results per page (max 500)
            sort_field: Field to sort by
            sort_order: Sort order ("asc" or "desc")

        Returns:
            Dict containing search results and metadata
        """
        criteria: Dict[str, Any] = {}
        if exact_match:
            criteria["org_names_exact_match"] = [org_name]
        else:
            criteria["org_names"] = [org_name]

        if fiscal_years:
            criteria["fiscal_years"] = fiscal_years
        if include_active_projects is not None:
            criteria["include_active_projects"] = include_active_projects

        return self.search_projects(
            criteria=criteria,
            include_fields=include_fields,
            exclude_fields=exclude_fields,
            offset=offset,
            limit=limit,
            sort_field=sort_field,
            sort_order=sort_order,
        )

    def search_by_text(
        self,
        *,
        query: str,
        search_field: str = "projecttitle",
        operator: str = "advanced",
        fiscal_years: Optional[List[int]] = None,
        include_fields: Optional[List[str]] = None,
        exclude_fields: Optional[List[str]] = None,
        offset: int = 0,
        limit: int = 50,
        sort_field: Optional[str] = None,
        sort_order: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search projects using advanced text search.

        Args:
            query: Search text/keywords
            search_field: Field to search in ("projecttitle", "abstracttext", "terms")
            operator: Search operator (default "advanced")
            fiscal_years: Optional list of fiscal years to filter
            include_fields: Fields to include in response
            exclude_fields: Fields to exclude from response
            offset: Starting offset for pagination
            limit: Number of results per page (max 500)
            sort_field: Field to sort by
            sort_order: Sort order ("asc" or "desc")

        Returns:
            Dict containing search results and metadata
        """
        valid_fields = {"projecttitle", "abstracttext", "terms"}
        if search_field not in valid_fields:
            raise NIHRangeError(
                f"search_field must be one of {valid_fields}, got '{search_field}'"
            )

        criteria: Dict[str, Any] = {
            "advanced_text_search": {
                "operator": operator,
                "search_field": search_field,
                "search_text": query,
            }
        }

        if fiscal_years:
            criteria["fiscal_years"] = fiscal_years

        return self.search_projects(
            criteria=criteria,
            include_fields=include_fields,
            exclude_fields=exclude_fields,
            offset=offset,
            limit=limit,
            sort_field=sort_field,
            sort_order=sort_order,
        )

    def search_by_project_numbers(
        self,
        *,
        project_numbers: List[str],
        include_fields: Optional[List[str]] = None,
        exclude_fields: Optional[List[str]] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """Search projects by specific project numbers.

        Args:
            project_numbers: List of project numbers (e.g., ["1R01CA123456-01"])
            include_fields: Fields to include in response
            exclude_fields: Fields to exclude from response
            offset: Starting offset for pagination
            limit: Number of results per page (max 500)

        Returns:
            Dict containing search results and metadata
        """
        if not project_numbers:
            raise NIHRangeError("project_numbers list cannot be empty.")

        criteria = {"project_nums": project_numbers}

        return self.search_projects(
            criteria=criteria,
            include_fields=include_fields,
            exclude_fields=exclude_fields,
            offset=offset,
            limit=limit,
        )
