#!/usr/bin/env python3
"""Canvas LMS API Client

Canvas LMS REST API (https://<canvas_domain>/api/v1) — OAuth2 Bearer token auth:
  GET  /courses                                — list courses
  GET  /courses/:id                            — single course
  GET  /courses/:id/assignments                — list assignments
  GET  /courses/:id/assignments/:id/submissions — list submissions
  GET  /courses/:id/users                      — list users in course
  GET  /courses/:id/modules                    — list modules
  GET  /courses/:id/discussion_topics          — list discussions
  GET  /courses/:id/enrollments                — list enrollments
  GET  /courses/:id/files                      — list files
  GET  /courses/:id/pages                      — list pages
  GET  /courses/:id/announcements              — list announcements

For more info: https://developerdocs.instructure.com/services/canvas

Authentication:
  Generate a personal access token at:
    <your_canvas_domain>/profile/settings → Approved Integrations → + New Access Token

Rate Limiting:
  Canvas uses a leaky bucket algorithm. Monitor X-Rate-Limit-Remaining header.
  Throttled requests receive HTTP 403 with body "Rate Limit Exceeded".

Pagination:
  Paginated responses use Link headers (rel="next", "prev", "first", "last").
  Default page size is 10; configurable via per_page parameter.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Union

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
try:
    from .exceptions import (
        CanvasAuthenticationError,
        CanvasHTTPError,
        CanvasNotFoundError,
        CanvasRateLimitError,
        CanvasValidationError,
    )
except ImportError:
    from exceptions import (  # type: ignore
        CanvasAuthenticationError,
        CanvasHTTPError,
        CanvasNotFoundError,
        CanvasRateLimitError,
        CanvasValidationError,
    )


try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session


class CanvasClient:
    """Client for the Canvas LMS REST API.

    Provides methods for accessing courses, assignments, submissions, users,
    modules, discussions, enrollments, files, pages, and announcements.
    Requires OAuth2 Bearer token for authentication.

    Example:
        >>> with CanvasClient(
        ...     domain="canvas.instructure.com",
        ...     access_token="your_token_here",
        ...     verbose=True
        ... ) as client:
        ...     courses = client.list_courses()
        ...     for course in courses:
        ...         print(f"{course['name']} (ID: {course['id']})")
    """

    def __init__(
        self,
        domain: Optional[str] = None,
        access_token: Optional[str] = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        rate_limit_per_sec: float = 5.0,
        per_page: int = 50,
        verbose: bool = False,
    ):
        """Initialize Canvas API client.

        Args:
            domain: Canvas instance domain (e.g., "canvas.instructure.com").
                    Falls back to CANVAS_DOMAIN, then Code User .env key file,
                    then canvas.wisc.edu.
            access_token: OAuth2 access token. Falls back to CANVAS_ACCESS_TOKEN,
                    then Code User .env canvas_access_token.key / canvas.key.
            timeout: Request timeout in seconds
            max_retries: Maximum retry attempts for failed requests
            backoff_factor: Exponential backoff factor for retries
            rate_limit_per_sec: Max requests per second (default 5.0; conservative for Canvas)
            per_page: Default results per page (1-100, default 50)
            verbose: Enable verbose logging

        Raises:
            CanvasValidationError: If domain or access_token is not provided
        """

        try:
            from .auth import resolve_auth, token_looks_suspicious
        except ImportError:  # pragma: no cover - script / flat import
            from auth import resolve_auth, token_looks_suspicious  # type: ignore

        resolved_domain, resolved_token, auth_notes = resolve_auth(
            domain=domain,
            access_token=access_token,
        )
        self.domain = resolved_domain
        self.access_token = resolved_token
        self.auth_notes = auth_notes
        self.auth_warnings = token_looks_suspicious(resolved_token)
        self.timeout = timeout
        self.verbose = verbose
        self.per_page = min(max(per_page, 1), 100)

        if not self.domain:
            raise CanvasValidationError(
                "Canvas domain required. Pass domain=, set CANVAS_DOMAIN, "
                "or write Code/User/.env/canvas_domain.key."
            )
        if not self.access_token:
            raise CanvasValidationError(
                "Access token required. Pass access_token=, set CANVAS_ACCESS_TOKEN, "
                "or write Code/User/.env/canvas_access_token.key."
            )

        if self.verbose and self.auth_warnings:
            for warning in self.auth_warnings:
                print(f"Canvas auth warning: {warning}")

        # Normalize domain — strip protocol and trailing slashes (resolve_auth
        # already strips protocol; keep regex for defensive double-normalize).
        self.domain = re.sub(r'^https?://', '', self.domain).rstrip('/')
        self.base_url = f"https://{self.domain}/api/v1"

        # Rate limiting
        self._rate_limiter = RateLimiter(
            1.0 / rate_limit_per_sec if rate_limit_per_sec > 0 else 0.0
        )

        # HTTP session with retry logic
        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=[500, 502, 503, 504],
            allowed_methods=["GET", "POST", "PUT", "DELETE"],
        )
        self.session.headers.update({
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json",
        })

    # ── Core HTTP ──────────────────────────────────────────────────────

    def _request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        json_data: Optional[Dict[str, Any]] = None,
    ) -> requests.Response:
        """Make HTTP request to Canvas API with rate limiting and error handling.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE)
            endpoint: API endpoint path (e.g., "/courses")
            params: Query parameters
            json_data: JSON body for POST/PUT requests

        Returns:
            Raw requests.Response object

        Raises:
            CanvasRateLimitError: When rate limit is exceeded (403 + "Rate Limit Exceeded")
            CanvasAuthenticationError: When access token is invalid (401)
            CanvasNotFoundError: When resource is not found (404)
            CanvasHTTPError: For other HTTP errors
        """

        # Enforce rate limit
        self._rate_limiter.wait()

        url = f"{self.base_url}{endpoint}"
        self._log(f"{method} {url}")

        response = self.session.request(
            method=method,
            url=url,
            params=params,
            json=json_data,
            timeout=self.timeout,
        )

        # Handle specific error cases
        if response.status_code == 401:
            raise CanvasAuthenticationError(
                f"Authentication failed for {url}. Check your access token."
            )
        elif response.status_code == 403:
            body = response.text
            if "Rate Limit Exceeded" in body:
                remaining = response.headers.get("X-Rate-Limit-Remaining")
                raise CanvasRateLimitError(
                    remaining=float(remaining) if remaining else None
                )
            raise CanvasHTTPError(403, url, body)
        elif response.status_code == 404:
            raise CanvasNotFoundError(f"Resource not found: {url}")
        elif response.status_code >= 400:
            raise CanvasHTTPError(response.status_code, url, response.text)

        return response

    @staticmethod
    def _safe_json(response: requests.Response) -> Any:
        """Safely parse JSON, tolerating empty/non-JSON bodies."""
        if response.status_code == 204:
            return {}
        text = response.text.strip()
        if not text:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}

    def _get(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Make GET request and return parsed JSON.

        Args:
            endpoint: API endpoint path
            params: Query parameters

        Returns:
            Parsed JSON response
        """
        response = self._request("GET", endpoint, params=params)
        return self._safe_json(response)

    def _post(
        self,
        endpoint: str,
        json_data: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Make POST request and return parsed JSON.

        Args:
            endpoint: API endpoint path
            json_data: JSON body
            params: Query parameters

        Returns:
            Parsed JSON response
        """
        response = self._request("POST", endpoint, params=params, json_data=json_data)
        return self._safe_json(response)

    def _put(
        self,
        endpoint: str,
        json_data: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Make PUT request and return parsed JSON.

        Args:
            endpoint: API endpoint path
            json_data: JSON body
            params: Query parameters

        Returns:
            Parsed JSON response
        """
        response = self._request("PUT", endpoint, params=params, json_data=json_data)
        return self._safe_json(response)

    def _delete(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Make DELETE request and return parsed JSON.

        Args:
            endpoint: API endpoint path
            params: Query parameters

        Returns:
            Parsed JSON response
        """
        response = self._request("DELETE", endpoint, params=params)
        return self._safe_json(response)

    # ── Pagination ─────────────────────────────────────────────────────

    @staticmethod
    def _parse_link_header(link_header: str) -> Dict[str, str]:
        """Parse Link header into a dict of {rel: url}.

        Canvas pagination uses Link headers with rel="next", "prev", "first", "last".

        Args:
            link_header: Raw Link header value

        Returns:
            Dictionary mapping rel names to URLs
        """
        links = {}
        if not link_header:
            return links

        for part in link_header.split(","):
            match = re.match(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"', part.strip())
            if match:
                links[match.group(2)] = match.group(1)

        return links

    def _get_paginated(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch pages of a paginated endpoint.

        Follows Link header rel="next" until exhausted or caps hit.

        Args:
            endpoint: API endpoint path
            params: Query parameters
            per_page: Results per page (overrides default)
            max_total: Stop after this many items (None = unlimited)
            max_pages: Stop after this many HTTP pages (None = unlimited)

        Returns:
            Combined list of results (possibly truncated by caps)
        """
        params = dict(params or {})
        params["per_page"] = per_page or self.per_page

        all_results: List[Dict[str, Any]] = []
        url = f"{self.base_url}{endpoint}"
        pages = 0

        while url:
            if max_pages is not None and pages >= max_pages:
                break
            if max_total is not None and len(all_results) >= max_total:
                break

            self._rate_limiter.wait()
            self._log(f"GET {url}")

            response = self.session.get(url, params=params, timeout=self.timeout)

            # Handle errors (reuse same logic)
            if response.status_code >= 400:
                self._handle_error(response, url)

            pages += 1
            data = self._safe_json(response)
            if isinstance(data, list):
                batch = data
            elif data not in ({}, "", None):
                # Some endpoints wrap results
                batch = [data]
            else:
                batch = []

            if max_total is not None:
                remaining = max_total - len(all_results)
                if remaining <= 0:
                    break
                all_results.extend(batch[:remaining])
            else:
                all_results.extend(batch)

            if max_total is not None and len(all_results) >= max_total:
                break

            # Follow pagination
            link_header = response.headers.get("Link", "")
            links = self._parse_link_header(link_header)
            url = links.get("next")
            # Clear params after first request — next URL includes them
            params = {}

        return all_results

    def iter_pages(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Iterate through paginated results one item at a time.

        Args:
            endpoint: API endpoint path
            params: Query parameters
            per_page: Results per page (overrides default)
            max_total: Maximum total items to yield (None for all)

        Yields:
            Individual result dictionaries
        """
        params = dict(params or {})
        params["per_page"] = per_page or self.per_page

        total_yielded = 0
        url = f"{self.base_url}{endpoint}"

        while url:
            if max_total and total_yielded >= max_total:
                break

            self._rate_limiter.wait()
            self._log(f"GET {url}")

            response = self.session.get(url, params=params, timeout=self.timeout)

            if response.status_code >= 400:
                self._handle_error(response, url)

            data = self._safe_json(response)
            if isinstance(data, list):
                items = data
            elif data in ({}, "", None):
                items = []
            else:
                items = [data]

            for item in items:
                if max_total and total_yielded >= max_total:
                    return
                yield item
                total_yielded += 1

            link_header = response.headers.get("Link", "")
            links = self._parse_link_header(link_header)
            url = links.get("next")
            params = {}

    def _handle_error(self, response: requests.Response, url: str) -> None:
        """Handle HTTP error responses.

        Args:
            response: HTTP response object
            url: Request URL

        Raises:
            Appropriate Canvas exception based on status code
        """

        if response.status_code == 401:
            raise CanvasAuthenticationError(
                f"Authentication failed for {url}. Check your access token."
            )
        elif response.status_code == 403:
            body = response.text
            if "Rate Limit Exceeded" in body:
                remaining = response.headers.get("X-Rate-Limit-Remaining")
                raise CanvasRateLimitError(
                    remaining=float(remaining) if remaining else None
                )
            raise CanvasHTTPError(403, url, body)
        elif response.status_code == 404:
            raise CanvasNotFoundError(f"Resource not found: {url}")
        elif response.status_code >= 400:
            raise CanvasHTTPError(response.status_code, url, response.text)

    # ── Courses ────────────────────────────────────────────────────────

    def list_courses(
        self,
        enrollment_type: Optional[str] = None,
        enrollment_state: Optional[str] = None,
        state: Optional[List[str]] = None,
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List active courses for the current user.

        Args:
            enrollment_type: Filter by enrollment type (teacher, student, ta, observer, designer)
            enrollment_state: Filter by enrollment state (active, invited_or_pending, completed)
            state: Filter by course state (unpublished, available, completed, deleted)
            include: Extra info to include (total_students, term, teachers, etc.)
            per_page: Results per page
            max_total: Cap total courses fetched across pages
            max_pages: Cap number of HTTP pages fetched

        Returns:
            List of course objects
        """
        params: Dict[str, Any] = {}
        if enrollment_type:
            params["enrollment_type"] = enrollment_type
        if enrollment_state:
            params["enrollment_state"] = enrollment_state
        if state:
            params["state[]"] = state
        if include:
            params["include[]"] = include

        return self._get_paginated(
            "/courses",
            params=params,
            per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )

    def get_course(
        self,
        course_id: Union[int, str],
        include: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Get a single course by ID.

        Args:
            course_id: Canvas course ID
            include: Extra info to include (total_students, term, teachers, etc.)

        Returns:
            Course object
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include

        return self._get(f"/courses/{course_id}", params=params)

    # ── Users ──────────────────────────────────────────────────────────

    def list_users(
        self,
        course_id: Union[int, str],
        enrollment_type: Optional[List[str]] = None,
        include: Optional[List[str]] = None,
        search_term: Optional[str] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List users in a course.

        Args:
            course_id: Canvas course ID
            enrollment_type: Filter by type (student, teacher, ta, observer, designer)
            include: Extra info (email, enrollments, avatar_url, etc.)
            search_term: Search users by name or email
            per_page: Results per page

        Returns:
            List of user objects
        """
        params: Dict[str, Any] = {}
        if enrollment_type:
            params["enrollment_type[]"] = enrollment_type
        if include:
            params["include[]"] = include
        if search_term:
            params["search_term"] = search_term

        return self._get_paginated(
            f"/courses/{course_id}/users", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def get_user(self, user_id: Union[int, str] = "self") -> Dict[str, Any]:
        """Get user profile.

        Args:
            user_id: Canvas user ID or "self" for current user

        Returns:
            User profile object
        """
        return self._get(f"/users/{user_id}/profile")

    # ── Assignments ────────────────────────────────────────────────────

    def list_assignments(
        self,
        course_id: Union[int, str],
        search_term: Optional[str] = None,
        order_by: Optional[str] = None,
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List assignments for a course.

        Args:
            course_id: Canvas course ID
            search_term: Search assignments by name
            order_by: Sort by field (position, name, due_at)
            include: Extra info (submission, all_dates, overrides, etc.)
            per_page: Results per page

        Returns:
            List of assignment objects
        """
        params: Dict[str, Any] = {}
        if search_term:
            params["search_term"] = search_term
        if order_by:
            params["order_by"] = order_by
        if include:
            params["include[]"] = include

        return self._get_paginated(
            f"/courses/{course_id}/assignments", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def get_assignment(
        self,
        course_id: Union[int, str],
        assignment_id: Union[int, str],
        include: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Get a single assignment.

        Args:
            course_id: Canvas course ID
            assignment_id: Canvas assignment ID
            include: Extra info (submission, all_dates, overrides, etc.)

        Returns:
            Assignment object
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include

        return self._get(
            f"/courses/{course_id}/assignments/{assignment_id}", params=params
        )

    def create_assignment(
        self,
        course_id: Union[int, str],
        name: str,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new assignment.

        Args:
            course_id: Canvas course ID
            name: Assignment name
            **kwargs: Additional assignment parameters:
                submission_types (list): e.g., ["online_text_entry", "online_upload"]
                description (str): Assignment description (HTML)
                due_at (str): Due date (ISO 8601)
                points_possible (float): Max points
                grading_type (str): pass_fail, percent, letter_grade, gpa_scale, points
                published (bool): Whether to publish immediately

        Returns:
            Created assignment object
        """
        assignment_data = {"name": name}
        assignment_data.update(kwargs)
        return self._post(
            f"/courses/{course_id}/assignments",
            json_data={"assignment": assignment_data},
        )

    def update_assignment(
        self,
        course_id: Union[int, str],
        assignment_id: Union[int, str],
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing assignment.

        Args:
            course_id: Canvas course ID
            assignment_id: Canvas assignment ID
            **kwargs: Assignment fields to update (name, description, due_at, etc.)

        Returns:
            Updated assignment object
        """
        return self._put(
            f"/courses/{course_id}/assignments/{assignment_id}",
            json_data={"assignment": kwargs},
        )

    def delete_assignment(
        self,
        course_id: Union[int, str],
        assignment_id: Union[int, str],
    ) -> Dict[str, Any]:
        """Delete an assignment.

        Args:
            course_id: Canvas course ID
            assignment_id: Canvas assignment ID

        Returns:
            Deleted assignment object
        """
        return self._delete(f"/courses/{course_id}/assignments/{assignment_id}")

    # ── Submissions ────────────────────────────────────────────────────

    def list_submissions(
        self,
        course_id: Union[int, str],
        assignment_id: Union[int, str],
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List submissions for an assignment.

        Args:
            course_id: Canvas course ID
            assignment_id: Canvas assignment ID
            include: Extra info (submission_comments, rubric_assessment, user, etc.)
            per_page: Results per page

        Returns:
            List of submission objects
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include

        return self._get_paginated(
            f"/courses/{course_id}/assignments/{assignment_id}/submissions",
            params=params,
            per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def get_submission(
        self,
        course_id: Union[int, str],
        assignment_id: Union[int, str],
        user_id: Union[int, str],
        include: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Get a single submission.

        Args:
            course_id: Canvas course ID
            assignment_id: Canvas assignment ID
            user_id: Canvas user ID
            include: Extra info (submission_comments, rubric_assessment, user, etc.)

        Returns:
            Submission object
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include

        return self._get(
            f"/courses/{course_id}/assignments/{assignment_id}/submissions/{user_id}",
            params=params,
        )

    def grade_submission(
        self,
        course_id: Union[int, str],
        assignment_id: Union[int, str],
        user_id: Union[int, str],
        grade: Optional[str] = None,
        comment: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Grade or comment on a submission.

        Args:
            course_id: Canvas course ID
            assignment_id: Canvas assignment ID
            user_id: Canvas user ID
            grade: Grade value (points, letter, etc.)
            comment: Text comment on the submission
            **kwargs: Additional submission fields (posted_grade, excuse, etc.)

        Returns:
            Updated submission object
        """
        if grade is None and comment is None and not kwargs:
            raise CanvasValidationError(
                "grade_submission requires at least one of: grade, comment, or additional submission fields."
            )

        json_data: Dict[str, Any] = {}
        submission_payload: Dict[str, Any] = {}
        if grade is not None:
            submission_payload["posted_grade"] = grade
        submission_payload.update(kwargs)
        if submission_payload:
            json_data["submission"] = submission_payload
        if comment:
            json_data["comment"] = {"text_comment": comment}

        return self._put(
            f"/courses/{course_id}/assignments/{assignment_id}/submissions/{user_id}",
            json_data=json_data,
        )

    # ── Modules ────────────────────────────────────────────────────────

    def list_modules(
        self,
        course_id: Union[int, str],
        include: Optional[List[str]] = None,
        search_term: Optional[str] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List modules for a course.

        Args:
            course_id: Canvas course ID
            include: Extra info (items, content_details)
            search_term: Search modules by name
            per_page: Results per page

        Returns:
            List of module objects
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include
        if search_term:
            params["search_term"] = search_term

        return self._get_paginated(
            f"/courses/{course_id}/modules", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def list_module_items(
        self,
        course_id: Union[int, str],
        module_id: Union[int, str],
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List items in a module.

        Args:
            course_id: Canvas course ID
            module_id: Canvas module ID
            include: Extra info (content_details)
            per_page: Results per page
            max_total: Maximum number of module items to fetch
            max_pages: Maximum number of result pages to fetch

        Returns:
            List of module item objects
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include

        return self._get_paginated(
            f"/courses/{course_id}/modules/{module_id}/items",
            params=params,
            per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )

    def get_module_item(
        self,
        course_id: Union[int, str],
        module_id: Union[int, str],
        item_id: Union[int, str],
    ) -> Dict[str, Any]:
        """Get one module item."""
        return self._get(
            f"/courses/{course_id}/modules/{module_id}/items/{item_id}"
        )

    def update_module_item(
        self,
        course_id: Union[int, str],
        module_id: Union[int, str],
        item_id: Union[int, str],
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Update a module item (for example title, position, or indent).

        The caller must supply at least one Canvas ``module_item`` field.
        Higher-level callers should use their own confirmation gate before
        invoking this mutating method.
        """
        if not kwargs:
            raise CanvasValidationError(
                "update_module_item requires at least one module_item field."
            )
        return self._put(
            f"/courses/{course_id}/modules/{module_id}/items/{item_id}",
            json_data={"module_item": kwargs},
        )

    # ── Discussion Topics ──────────────────────────────────────────────

    def list_discussion_topics(
        self,
        course_id: Union[int, str],
        order_by: Optional[str] = None,
        scope: Optional[str] = None,
        only_announcements: bool = False,
        search_term: Optional[str] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List discussion topics in a course.

        Args:
            course_id: Canvas course ID
            order_by: Sort by field (position, recent_activity, title)
            scope: Filter (locked, unlocked, pinned, unpinned)
            only_announcements: If True, return only announcements
            search_term: Search by title/message
            per_page: Results per page

        Returns:
            List of discussion topic objects
        """
        params: Dict[str, Any] = {}
        if order_by:
            params["order_by"] = order_by
        if scope:
            params["scope"] = scope
        if only_announcements:
            params["only_announcements"] = "true"
        if search_term:
            params["search_term"] = search_term

        return self._get_paginated(
            f"/courses/{course_id}/discussion_topics",
            params=params,
            per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def get_discussion_topic(
        self,
        course_id: Union[int, str],
        topic_id: Union[int, str],
    ) -> Dict[str, Any]:
        """Get a single discussion topic.

        Args:
            course_id: Canvas course ID
            topic_id: Discussion topic ID

        Returns:
            Discussion topic object
        """
        return self._get(f"/courses/{course_id}/discussion_topics/{topic_id}")

    def list_discussion_entries(
        self,
        course_id: Union[int, str],
        topic_id: Union[int, str],
        per_page: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List entries (replies) for a discussion topic.

        Args:
            course_id: Canvas course ID
            topic_id: Discussion topic ID
            per_page: Results per page

        Returns:
            List of discussion entry objects
        """
        return self._get_paginated(
            f"/courses/{course_id}/discussion_topics/{topic_id}/entries",
            per_page=per_page,
        )

    # ── Announcements ──────────────────────────────────────────────────

    def list_announcements(
        self,
        context_codes: List[str],
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        active_only: bool = False,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List announcements across courses.

        Args:
            context_codes: Course context codes (e.g., ["course_123", "course_456"])
            start_date: Only return announcements posted after (ISO 8601)
            end_date: Only return announcements posted before (ISO 8601)
            active_only: If True, only return active announcements
            per_page: Results per page

        Returns:
            List of announcement objects
        """
        params: Dict[str, Any] = {"context_codes[]": context_codes}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if active_only:
            params["active_only"] = "true"

        return self._get_paginated(
            "/announcements", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    # ── Enrollments ────────────────────────────────────────────────────

    def list_enrollments(
        self,
        course_id: Union[int, str],
        type_filter: Optional[List[str]] = None,
        state: Optional[List[str]] = None,
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List enrollments for a course.

        Args:
            course_id: Canvas course ID
            type_filter: Filter by type (StudentEnrollment, TeacherEnrollment, etc.)
            state: Filter by state (active, invited, completed, etc.)
            include: Extra info (avatar_url, group_ids, etc.)
            per_page: Results per page

        Returns:
            List of enrollment objects
        """
        params: Dict[str, Any] = {}
        if type_filter:
            params["type[]"] = type_filter
        if state:
            params["state[]"] = state
        if include:
            params["include[]"] = include

        return self._get_paginated(
            f"/courses/{course_id}/enrollments", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    # ── Files ──────────────────────────────────────────────────────────

    def list_files(
        self,
        course_id: Union[int, str],
        search_term: Optional[str] = None,
        content_types: Optional[List[str]] = None,
        sort: Optional[str] = None,
        order: Optional[str] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List files for a course.

        Args:
            course_id: Canvas course ID
            search_term: Search by filename
            content_types: Filter by MIME type (e.g., ["application/pdf"])
            sort: Sort field (name, size, created_at, updated_at, content_type)
            order: Sort order (asc, desc)
            per_page: Results per page

        Returns:
            List of file objects
        """
        params: Dict[str, Any] = {}
        if search_term:
            params["search_term"] = search_term
        if content_types:
            params["content_types[]"] = content_types
        if sort:
            params["sort"] = sort
        if order:
            params["order"] = order

        return self._get_paginated(
            f"/courses/{course_id}/files", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def get_file(self, file_id: Union[int, str]) -> Dict[str, Any]:
        """Get a single file by ID.

        Args:
            file_id: Canvas file ID

        Returns:
            File object (includes download URL)
        """
        return self._get(f"/files/{file_id}")

    # ── Pages ──────────────────────────────────────────────────────────

    def list_pages(
        self,
        course_id: Union[int, str],
        sort: Optional[str] = None,
        order: Optional[str] = None,
        search_term: Optional[str] = None,
        published: Optional[bool] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List wiki pages for a course.

        Args:
            course_id: Canvas course ID
            sort: Sort field (title, created_at, updated_at)
            order: Sort order (asc, desc)
            search_term: Search pages by title
            published: Filter by published state
            per_page: Results per page

        Returns:
            List of page objects
        """
        params: Dict[str, Any] = {}
        if sort:
            params["sort"] = sort
        if order:
            params["order"] = order
        if search_term:
            params["search_term"] = search_term
        if published is not None:
            params["published"] = str(published).lower()

        return self._get_paginated(
            f"/courses/{course_id}/pages", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    def get_page(
        self,
        course_id: Union[int, str],
        url_or_id: str,
    ) -> Dict[str, Any]:
        """Get a single page.

        Args:
            course_id: Canvas course ID
            url_or_id: Page URL slug or page ID

        Returns:
            Page object (includes body content)
        """
        return self._get(f"/courses/{course_id}/pages/{url_or_id}")

    # ── Grades ─────────────────────────────────────────────────────────

    def list_student_submissions(
        self,
        course_id: Union[int, str],
        student_ids: Optional[List[Union[int, str]]] = None,
        assignment_ids: Optional[List[Union[int, str]]] = None,
        grouped: bool = False,
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List submissions for multiple assignments (gradebook view).

        Args:
            course_id: Canvas course ID
            student_ids: Filter by student IDs (use ["all"] for all students)
            assignment_ids: Filter by assignment IDs
            grouped: If True, group submissions by student
            include: Extra info (total_scores, assignment, user, etc.)
            per_page: Results per page

        Returns:
            List of submission objects (or grouped by student)
        """
        params: Dict[str, Any] = {}
        if student_ids:
            params["student_ids[]"] = student_ids
        if assignment_ids:
            params["assignment_ids[]"] = assignment_ids
        if grouped:
            params["grouped"] = "true"
        if include:
            params["include[]"] = include

        return self._get_paginated(
            f"/courses/{course_id}/students/submissions",
            params=params,
            per_page=per_page,
        )

    # ── Assignment Groups ──────────────────────────────────────────────

    def list_assignment_groups(
        self,
        course_id: Union[int, str],
        include: Optional[List[str]] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List assignment groups for a course.

        Args:
            course_id: Canvas course ID
            include: Extra info (assignments, discussion_topic, etc.)
            per_page: Results per page

        Returns:
            List of assignment group objects
        """
        params: Dict[str, Any] = {}
        if include:
            params["include[]"] = include

        return self._get_paginated(
            f"/courses/{course_id}/assignment_groups",
            params=params,
            per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    # ── Calendar Events ────────────────────────────────────────────────

    def list_calendar_events(
        self,
        context_codes: Optional[List[str]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        type_filter: Optional[str] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List calendar events.

        Args:
            context_codes: Context codes (e.g., ["course_123"])
            start_date: Only events after this date (ISO 8601)
            end_date: Only events before this date (ISO 8601)
            type_filter: "event" or "assignment"
            per_page: Results per page

        Returns:
            List of calendar event objects
        """
        params: Dict[str, Any] = {}
        if context_codes:
            params["context_codes[]"] = context_codes
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if type_filter:
            params["type"] = type_filter

        return self._get_paginated(
            "/calendar_events", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    # ── Conversations (Inbox) ──────────────────────────────────────────

    def list_conversations(
        self,
        scope: Optional[str] = None,
        filter_mode: Optional[str] = None,
        per_page: Optional[int] = None,
        max_total: Optional[int] = None,
        max_pages: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List conversations (inbox messages).

        Args:
            scope: Filter by scope (unread, starred, archived)
            filter_mode: "and" or "or" for combining filters
            per_page: Results per page

        Returns:
            List of conversation objects
        """
        params: Dict[str, Any] = {}
        if scope:
            params["scope"] = scope
        if filter_mode:
            params["filter_mode"] = filter_mode

        return self._get_paginated(
            "/conversations", params=params, per_page=per_page,
            max_total=max_total,
            max_pages=max_pages,
        )
    # ── Parsing / Normalization ────────────────────────────────────────

    def parse_course(self, course: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize key course information.

        Args:
            course: Raw course dict from API response

        Returns:
            Normalized course data
        """
        term = course.get("term", {}) or {}
        return {
            "id": course.get("id"),
            "name": course.get("name", ""),
            "course_code": course.get("course_code", ""),
            "workflow_state": course.get("workflow_state", ""),
            "enrollment_term_id": course.get("enrollment_term_id"),
            "term_name": term.get("name", ""),
            "start_at": course.get("start_at"),
            "end_at": course.get("end_at"),
            "time_zone": course.get("time_zone", ""),
            "total_students": course.get("total_students"),
            "default_view": course.get("default_view", ""),
            "syllabus_body": course.get("syllabus_body", ""),
        }

    def parse_assignment(self, assignment: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize key assignment information.

        Args:
            assignment: Raw assignment dict from API response

        Returns:
            Normalized assignment data
        """
        return {
            "id": assignment.get("id"),
            "name": assignment.get("name", ""),
            "description": assignment.get("description", ""),
            "due_at": assignment.get("due_at"),
            "unlock_at": assignment.get("unlock_at"),
            "lock_at": assignment.get("lock_at"),
            "points_possible": assignment.get("points_possible", 0),
            "grading_type": assignment.get("grading_type", ""),
            "submission_types": assignment.get("submission_types", []),
            "published": assignment.get("published", False),
            "course_id": assignment.get("course_id"),
            "html_url": assignment.get("html_url", ""),
            "position": assignment.get("position"),
            "needs_grading_count": assignment.get("needs_grading_count"),
        }

    def parse_submission(self, submission: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize key submission information.

        Args:
            submission: Raw submission dict from API response

        Returns:
            Normalized submission data
        """
        return {
            "id": submission.get("id"),
            "assignment_id": submission.get("assignment_id"),
            "user_id": submission.get("user_id"),
            "submitted_at": submission.get("submitted_at"),
            "graded_at": submission.get("graded_at"),
            "grade": submission.get("grade"),
            "score": submission.get("score"),
            "workflow_state": submission.get("workflow_state", ""),
            "submission_type": submission.get("submission_type", ""),
            "attempt": submission.get("attempt"),
            "late": submission.get("late", False),
            "missing": submission.get("missing", False),
            "excused": submission.get("excused", False),
            "grade_matches_current_submission": submission.get(
                "grade_matches_current_submission"
            ),
        }

    def parse_user(self, user: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize key user information.

        Args:
            user: Raw user dict from API response

        Returns:
            Normalized user data
        """
        return {
            "id": user.get("id"),
            "name": user.get("name", ""),
            "sortable_name": user.get("sortable_name", ""),
            "short_name": user.get("short_name", ""),
            "login_id": user.get("login_id", ""),
            "email": user.get("email", ""),
            "avatar_url": user.get("avatar_url", ""),
        }

    # ── Utility ────────────────────────────────────────────────────────

    def _log(self, message: str) -> None:
        """Log message if verbose mode enabled.

        Args:
            message: Message to log
        """
        if self.verbose:
            print(f"[Canvas] {message}")

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        if self.session:
            self.session.close()
        return False


# Example usage
if __name__ == "__main__":
    # Requires CANVAS_DOMAIN and CANVAS_ACCESS_TOKEN env vars
    try:
        with CanvasClient(verbose=True) as client:
            # List courses
            courses = client.list_courses(per_page=5)
            print(f"Found {len(courses)} courses")

            for course in courses[:3]:
                parsed = client.parse_course(course)
                print(f"  - {parsed['name']} (ID: {parsed['id']})")
    except CanvasValidationError as exc:
        print(f"Configuration error: {exc}")


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(CanvasClient, source_name="canvas")
