"""Data shapes: what a Zotero item looks like, and what a response carries.

Two kinds of thing live here. `TypedDict`s describe the JSON the Zotero
Web API returns, so editors and type checkers can help you. The response
wrappers (`PaginationInfo`, `LinkHeader`, `ResponseMetadata`,
`ZoteroResponse`) capture the *metadata* around a response -- how many
results there are, which page you are on, the library version -- which
you only see when a client is built with `return_metadata=True`.

Also holds the small `safe_*_coerce` helpers used when the API sends a
header or field in an unexpected shape."""

from __future__ import annotations

import dataclasses
import warnings
from typing import Any, Dict, List, Optional, TypedDict, Union

from .runtime import requests

class ZoteroItemData(TypedDict, total=False):
    key: str
    version: int
    itemType: str
    title: str
    abstractNote: str
    publicationTitle: str
    date: str
    creators: List[Dict[str, Any]]
    tags: List[Dict[str, Any]]
    parentItem: str
    note: str
    contentType: str
    filename: str
    md5: str


class ZoteroItemMeta(TypedDict, total=False):
    numChildren: int
    creatorSummary: str
    parsedDate: str


class ZoteroItemLinks(TypedDict, total=False):
    self: Dict[str, Any]
    alternate: Dict[str, Any]
    up: Dict[str, Any]
    enclosure: Dict[str, Any]


class ZoteroItem(TypedDict, total=False):
    key: str
    version: int
    library: Dict[str, Any]
    links: ZoteroItemLinks
    meta: ZoteroItemMeta
    data: ZoteroItemData


class ZoteroCollectionData(TypedDict, total=False):
    key: str
    version: int
    name: str
    parentCollection: Union[str, bool]
    relations: Dict[str, Any]


class ZoteroCollection(TypedDict, total=False):
    key: str
    version: int
    data: ZoteroCollectionData


class ZoteroTag(TypedDict, total=False):
    tag: str
    type: int


class ZoteroSearchParams(TypedDict, total=False):
    limit: int
    start: int
    itemType: str
    q: str
    qmode: str
    collection: str
    tag: str
    sort: str
    direction: str
    since: int


@dataclasses.dataclass
class PaginationInfo:
    total_results: Optional[int] = None
    limit: Optional[int] = None
    start: Optional[int] = None
    returned: int = 0
    has_more: bool = False
    next_start: Optional[int] = None

    @classmethod
    def from_response(
        cls,
        response: requests.Response,
        *,
        limit: Optional[int],
        start: Optional[int],
        returned: int,
    ) -> "PaginationInfo":
        """Read paging details out of a response's headers.

        Args:
            response: The HTTP response.
            limit: Page size that was requested.
            start: Offset that was requested.
            returned: How many records came back.

        Returns:
            Paging information, including whether more pages exist.
        """
        total_raw = response.headers.get("Total-Results")
        total_results = None
        if total_raw is not None:
            try:
                total_results = int(total_raw)
            except (TypeError, ValueError):
                total_results = None
        has_more = False
        next_start = None
        if total_results is not None and start is not None:
            has_more = (start + returned) < total_results
            if has_more:
                next_start = start + returned
        return cls(
            total_results=total_results,
            limit=limit,
            start=start,
            returned=returned,
            has_more=has_more,
            next_start=next_start,
        )


@dataclasses.dataclass
class LinkHeader:
    first: Optional[str] = None
    prev: Optional[str] = None
    next: Optional[str] = None
    last: Optional[str] = None

    @classmethod
    def parse(cls, value: Optional[str]) -> "LinkHeader":
        """Parse an RFC 5988 `Link` header.

        Args:
            value: Raw header value, or None.

        Returns:
            The named links (`next`, `prev`, `first`, `last`) that were present.
        """
        parsed: Dict[str, str] = {}
        if not value:
            return cls()
        for part in value.split(","):
            part = part.strip()
            if not part or ";" not in part:
                continue
            url_part, *attrs = [x.strip() for x in part.split(";")]
            if not (url_part.startswith("<") and url_part.endswith(">")):
                continue
            url = url_part[1:-1]
            rel = None
            for attr in attrs:
                if attr.startswith("rel="):
                    rel = attr.split("=", 1)[1].strip().strip('"')
                    break
            if rel:
                parsed[rel] = url
        return cls(
            first=parsed.get("first"),
            prev=parsed.get("prev"),
            next=parsed.get("next"),
            last=parsed.get("last"),
        )


@dataclasses.dataclass
class ResponseMetadata:
    version: Optional[int] = None
    total_results: Optional[int] = None
    pagination: Optional[PaginationInfo] = None
    links: Optional[LinkHeader] = None
    backoff: Optional[float] = None
    retry_after: Optional[float] = None
    api_version: Optional[str] = None

    @classmethod
    def from_response(
        cls,
        response: requests.Response,
        *,
        limit: Optional[int],
        start: Optional[int],
        returned: int,
    ) -> "ResponseMetadata":
        """Collect the Zotero metadata headers that accompany a response.

        Args:
            response: The HTTP response.
            limit: Page size that was requested.
            start: Offset that was requested.
            returned: How many records came back.

        Returns:
            Total results, library version, paging, and rate-limit hints.
        """
        version = safe_int_coerce(
            response.headers.get("Last-Modified-Version"),
            default=None,
            source_field="Last-Modified-Version",
        )
        total_results = safe_int_coerce(
            response.headers.get("Total-Results"),
            default=None,
            source_field="Total-Results",
        )
        backoff = None
        backoff_raw = response.headers.get("Backoff")
        if backoff_raw is not None:
            try:
                backoff = float(backoff_raw)
            except (TypeError, ValueError):
                backoff = None
        retry_after = None
        retry_after_raw = response.headers.get("Retry-After")
        if retry_after_raw is not None:
            try:
                retry_after = float(retry_after_raw)
            except (TypeError, ValueError):
                retry_after = None
        pagination = PaginationInfo.from_response(
            response,
            limit=limit,
            start=start,
            returned=returned,
        )
        links = LinkHeader.parse(response.headers.get("Link"))
        return cls(
            version=version,
            total_results=total_results,
            pagination=pagination,
            links=links,
            backoff=backoff,
            retry_after=retry_after,
            api_version=response.headers.get("Zotero-API-Version"),
        )


@dataclasses.dataclass
class ZoteroResponse:
    data: Any
    meta: Optional[ResponseMetadata] = None
    was_cached: bool = False

    def __len__(self) -> int:
        try:
            return len(self.data)
        except TypeError:
            return 0

    def __iter__(self):
        if isinstance(self.data, (list, tuple)):
            return iter(self.data)
        if isinstance(self.data, dict):
            return iter(self.data.items())
        return iter([self.data])

    def __getitem__(self, idx):
        return self.data[idx]


@dataclasses.dataclass
class TypeCoercionError:
    value: Any
    target_type: str
    source_field: Optional[str]
    error_message: str


def safe_int_coerce(value: Any, default: Optional[int] = 0, source_field: Optional[str] = None) -> Optional[int]:
    """Convert a value to int without raising.

    Response headers are occasionally missing or malformed; a bad header should
    not take down a read.

    Args:
        value: Value to convert.
        default: Returned when conversion fails.
        source_field: Field name, used in the debug message.

    Returns:
        The integer, or `default`.
    """
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        field_label = f" for field '{source_field}'" if source_field else ""
        warnings.warn(
            f"Failed to coerce value to int{field_label}: "
            f"value={value!r}, type={type(value).__name__}, error={exc}",
            RuntimeWarning,
            stacklevel=2,
        )
        return default


def safe_str_coerce(value: Any, default: Optional[str] = "", source_field: Optional[str] = None) -> Optional[str]:
    """Convert a value to str without raising.

    Args:
        value: Value to convert.
        default: Returned when conversion fails.
        source_field: Field name, used in the debug message.

    Returns:
        The string, or `default`.
    """
    if value is None:
        return default
    try:
        return str(value)
    except Exception as exc:  # noqa: BLE001
        field_label = f" for field '{source_field}'" if source_field else ""
        warnings.warn(
            f"Failed to coerce value to str{field_label}: "
            f"value={value!r}, type={type(value).__name__}, error={exc}",
            RuntimeWarning,
            stacklevel=2,
        )
        return default
