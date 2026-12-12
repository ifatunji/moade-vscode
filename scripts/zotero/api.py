"""The Zotero Web API client -- the part most callers want.

`ZoteroAPIClient` covers reads (items, collections, tags, groups,
searches), writes (create, update, patch, delete, notes, tags), and
attachments (upload, download, share). It keeps one pooled HTTP session,
retries on 429/5xx with the server's `Backoff` header honored, and uses
conditional GETs so unchanged pages cost nothing.

Pagination note: Zotero caps a page at 100 items. Use `paginate_all` to
collect everything, or `iter_all` to stream page by page when a
collection is large enough that holding it twice in memory matters."""

from __future__ import annotations

import json
import mimetypes
import os
import pathlib
import sys
import time
import urllib.parse
import uuid
import warnings
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, Optional, Union

from .attachments import _AttachmentsMixin
from .env import load_canonical_zotero_api_key
from .models import ResponseMetadata, ZoteroResponse, safe_int_coerce, safe_str_coerce
from .progress import ProgressTracker
from .runtime import (
    RICH_AVAILABLE,
    HTTPAdapter,
    RequestTimeout,
    Retry,
    ensure_http_dependencies,
    requests,
)
from .util import extract_collection_data, load_lines_from_text

# ---------- Zotero Web API client ----------


def iter_all(fetch_fn, *, limit: int = 100, start: int = 0) -> Iterator[Any]:
    """Yield every record from a limit/start endpoint, one page at a time.

    Prefer this over `paginate_all` for large collections: it holds a single
    page in memory rather than the whole result set, and lets a caller stop
    early (a `break` in the consuming loop stops fetching).

    Args:
        fetch_fn: Callable taking keyword `limit` and `start`, returning a list.
        limit: Page size. Zotero caps this at 100 and silently clamps above it.
        start: Zero-based offset of the first record to return.

    Yields:
        Records in server order.
    """
    page_size = max(limit, 1)
    offset = start
    while True:
        batch = fetch_fn(limit=page_size, start=offset)
        yield from batch
        # A short page means the server had nothing more to give.
        if len(batch) < page_size:
            return
        offset += page_size


def paginate_all(fetch_fn, *, limit: int, start: int = 0) -> list[Any]:
    """Collect every record from a limit/start endpoint into one list.

    Convenience wrapper over `iter_all` for when the whole result set is wanted
    and known to be a comfortable size.

    Args:
        fetch_fn: Callable taking keyword `limit` and `start`, returning a list.
        limit: Page size (Zotero's maximum is 100).
        start: Zero-based offset of the first record to return.

    Returns:
        Every record, in server order.
    """
    return list(iter_all(fetch_fn, limit=limit, start=start))


def unwrap_response_data(obj: Any) -> Any:
    """Return the payload from a response, whether or not it is wrapped.

    Clients built with `return_metadata=True` return `ZoteroResponse` objects
    instead of bare lists. Callers that do not care about the metadata can pass
    anything through this and get the data either way.

    Args:
        obj: A `ZoteroResponse` or an already-unwrapped payload.

    Returns:
        The underlying data.
    """
    if isinstance(obj, ZoteroResponse):
        return obj.data
    return obj


def chunked(values: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    """Split a sequence into consecutive chunks of at most `size`.

    Args:
        values: Sequence to split.
        size: Maximum chunk length; values below 1 are treated as 1.

    Yields:
        Slices of `values`, in order.
    """
    page_size = max(size, 1)
    for idx in range(0, len(values), page_size):
        yield values[idx : idx + page_size]


def is_json_like_format(api_format: Optional[str]) -> bool:
    """Report whether a Zotero `format` value returns JSON.

    Matters because non-JSON formats (`bibtex`, `ris`) come back as text and
    must not be handed to a JSON decoder.

    Args:
        api_format: A Zotero `format` parameter value, or None.

    Returns:
        True for `json` and for formats whose name ends in `json`.
    """
    lowered = (api_format or "").lower()
    return lowered == "json" or lowered.endswith("json")


def paginate_api_results(fetch_fn, *, limit: int, start: int = 0, api_format: Optional[str] = None) -> Any:
    """Paginate list responses, including line-delimited keys and version maps."""
    lowered = (api_format or "").lower()
    if not lowered or is_json_like_format(lowered):
        return paginate_all(fetch_fn, limit=limit, start=start)

    page_size = max(limit, 1)
    offset = start
    if lowered == "keys":
        keys: list[str] = []
        while True:
            batch = unwrap_response_data(fetch_fn(limit=page_size, start=offset))
            if isinstance(batch, str):
                batch_keys = load_lines_from_text(batch)
            elif isinstance(batch, list):
                batch_keys = [safe_str_coerce(v, default=None) for v in batch]
                batch_keys = [v for v in batch_keys if v]
            else:
                raise RuntimeError("Expected newline-delimited text or a list for format=keys pagination.")
            keys.extend(batch_keys)
            if len(batch_keys) < page_size:
                break
            offset += page_size
        return "\n".join(keys)

    if lowered == "versions":
        versions: dict[str, Any] = {}
        while True:
            batch = unwrap_response_data(fetch_fn(limit=page_size, start=offset))
            if not isinstance(batch, dict):
                raise RuntimeError("Expected an object response for format=versions pagination.")
            versions.update(batch)
            if len(batch) < page_size:
                break
            offset += page_size
        return versions

    raise SystemExit(f"--all is not supported for API format {api_format!r}.")


class ZoteroAPIClient(_AttachmentsMixin):
    """Client for the Zotero Web API.

    One pooled HTTP session per instance, so reuse a client rather than
    constructing one per call. Use it as a context manager to close the
    session deterministically::

        with ZoteroAPIClient() as client:
            items = client.list_top_items(limit=25)

    Reads go through `_get_with_conditional`, which sends
    `If-Modified-Since-Version` and turns an unchanged page into a cheap
    304. Writes go through `_make_request`, which retries 429/5xx and
    honors the server's `Backoff` header.
    """

    def __init__(
        self,
        *,
        library_id: Optional[int] = None,
        library_type: str = "user",
        timeout: float = 30.0,
        timeout_connect: Optional[float] = None,
        timeout_read: Optional[float] = None,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        retry_statuses: Iterable[int] = (429, 500, 502, 503, 504),
        verbose: bool = False,
        write_token: Optional[str] = None,
        library_version: Optional[int] = None,
        pool_connections: int = 10,
        pool_maxsize: int = 10,
        api_version: str = "3",
        return_metadata: bool = False,
        auto_conditional: bool = True,
        cache_versions: bool = True,
        upload_timeout: int = 300,
        show_progress: Optional[bool] = None,
    ):
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.retry_statuses = set(retry_statuses)
        self._last_backoff_until = 0.0
        # Constructor of the former base class, inlined when the two
        # client classes were merged into one.
        ensure_http_dependencies("The Zotero Web API client")
        if HTTPAdapter is None or Retry is None:
            raise RuntimeError(
                "The Zotero Web API client requires retry-capable HTTP adapters from requests/urllib3."
            )
        # Authentication is intentionally resolved in one place.  Callers
        # supply a library selector, never a credential or alternate bearer
        # token, so every read and write follows the same private-key policy.
        self.api_key = load_canonical_zotero_api_key()
        self.bearer_token = None
        if not self.api_key:
            from .env import canonical_zotero_key_path
            raise RuntimeError(
                f"Zotero API key is required at {canonical_zotero_key_path()}."
            )
        if library_type == "group" and library_id is None:
            raise RuntimeError("--library-id is required when --library-type group.")
        self.library_type = library_type
        self.timeout: RequestTimeout
        if timeout_connect is not None or timeout_read is not None:
            self.timeout = (timeout_connect or timeout, timeout_read or timeout)
        else:
            self.timeout = timeout
        self.session = requests.Session()
        adapter = HTTPAdapter(
            max_retries=Retry(
                total=max_retries,
                backoff_factor=backoff_factor,
                status_forcelist=tuple(retry_statuses),
                allowed_methods=("HEAD", "GET", "OPTIONS", "POST", "PUT", "DELETE"),
                raise_on_status=False,
            )
        )
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update(
            {
                "Zotero-API-Version": "3",
                "Content-Type": "application/json",
            }
        )
        self.session.headers["Zotero-API-Key"] = self.api_key
        env_library_id = os.environ.get("ZOTERO_LIBRARY_ID")
        if library_id is not None:
            self.library_id = library_id
        elif library_type == "user" and env_library_id:
            try:
                self.library_id = int(env_library_id)
            except ValueError as exc:
                raise RuntimeError("ZOTERO_LIBRARY_ID must be numeric when provided.") from exc
        else:
            self.library_id = self._fetch_library_id()
        self.verbose = verbose
        self.log_headers = False
        self.write_token = write_token
        self.library_version = library_version
        adapter = HTTPAdapter(
            max_retries=Retry(
                total=max_retries,
                backoff_factor=backoff_factor,
                status_forcelist=tuple(retry_statuses),
                allowed_methods=("HEAD", "GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"),
                raise_on_status=False,
            ),
            pool_connections=pool_connections,
            pool_maxsize=pool_maxsize,
        )
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        self.api_version = api_version or os.environ.get("ZOTERO_API_VERSION", "3")
        self.session.headers["Zotero-API-Version"] = self.api_version
        self.return_metadata = return_metadata
        self.auto_conditional = auto_conditional
        self.cache_versions = cache_versions
        self._version_cache: dict[str, int] = {}
        self.upload_timeout = upload_timeout

        if show_progress is None:
            show_progress = bool(sys.stdout.isatty() and RICH_AVAILABLE)
        self.show_progress = bool(show_progress)
        if self.show_progress and not RICH_AVAILABLE:
            warnings.warn(
                "show_progress=True but 'rich' is not installed; using silent mode.",
                RuntimeWarning,
                stacklevel=2,
            )
            self.show_progress = False
        self._library_display_name_cache: Optional[str] = None

    def __enter__(self) -> ZoteroAPIClient:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        """Close the pooled HTTP session.

        Called automatically when the client is used as a context manager.
        """
        if hasattr(self, "session") and self.session:
            self.session.close()

    def _make_request(
        self,
        method: str,
        url: str,
        *,
        raise_for_status: bool = True,
        **kwargs,
    ) -> requests.Response:
        if "timeout" not in kwargs:
            kwargs["timeout"] = self.timeout

        now = time.time()
        if now < self._last_backoff_until:
            wait_time = self._last_backoff_until - now
            if wait_time > 0:
                self._log(f"Waiting {wait_time:.2f}s due to Backoff header")
                time.sleep(wait_time)

        attempt = 0
        while True:
            try:
                response = self.session.request(method, url, **kwargs)

                backoff_header = response.headers.get("Backoff")
                if backoff_header:
                    try:
                        backoff_seconds = float(backoff_header)
                        self._last_backoff_until = time.time() + backoff_seconds
                        self._log(f"Backoff header received: {backoff_seconds}s")
                    except (TypeError, ValueError):
                        self._log(f"Invalid Backoff header: {backoff_header}")

                status = response.status_code
                if status in self.retry_statuses and attempt < self.max_retries:
                    retry_wait = None
                    if status == 429:
                        retry_after = response.headers.get("Retry-After")
                        if retry_after:
                            try:
                                retry_wait = float(retry_after)
                            except (TypeError, ValueError):
                                retry_wait = None
                    if retry_wait is None:
                        retry_wait = self.backoff_factor * (2 ** attempt)
                    self._log(
                        f"Request {method} {url} failed with {status}. "
                        f"Retrying in {retry_wait:.2f}s ({attempt + 1}/{self.max_retries})"
                    )
                    time.sleep(max(retry_wait, 0.0))
                    attempt += 1
                    continue

                if raise_for_status and status != 304:
                    response.raise_for_status()
                return response

            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt >= self.max_retries:
                    raise RuntimeError(
                        f"Request failed after {self.max_retries} retries: {exc}"
                    ) from exc
                retry_wait = self.backoff_factor * (2 ** attempt)
                self._log(
                    f"Connection/timeout error on {method} {url}: {exc}. "
                    f"Retrying in {retry_wait:.2f}s ({attempt + 1}/{self.max_retries})"
                )
                time.sleep(max(retry_wait, 0.0))
                attempt += 1

    def _fetch_library_id(self) -> int:
        resp = self._make_request(
            "GET",
            "https://api.zotero.org/keys/current",
        )
        uid = resp.json().get("userID")
        if not uid:
            raise RuntimeError("Unable to determine userID from API key.")
        return int(uid)

    def get_key_access(self) -> dict[str, Any]:
        """Return the ``access`` object from ``/keys/current`` (cached)."""
        cached = getattr(self, "_key_access_cache", None)
        if cached is not None:
            return cached
        resp = self._make_request("GET", "https://api.zotero.org/keys/current")
        payload = resp.json() if resp.content else {}
        access = payload.get("access") if isinstance(payload, dict) else None
        if not isinstance(access, dict):
            access = {}
        self._key_access_cache = access
        return access

    def library_write_allowed(self) -> bool:
        """Whether the API key permits writes to the client's library scope."""
        access = self.get_key_access()
        if self.library_type == "user":
            user = access.get("user") if isinstance(access.get("user"), dict) else {}
            return bool(user.get("write"))
        groups = access.get("groups") if isinstance(access.get("groups"), dict) else {}
        # Prefer per-group grants when present; fall back to groups.all.
        gid = str(self.library_id)
        if gid in groups and isinstance(groups[gid], dict):
            return bool(groups[gid].get("write"))
        all_groups = groups.get("all") if isinstance(groups.get("all"), dict) else {}
        return bool(all_groups.get("write"))

    def assert_library_writable(self, *, action: str = "write") -> None:
        """Raise ``PermissionError`` with an actionable message if write is denied."""
        if self.library_write_allowed():
            return
        if self.library_type == "group":
            raise PermissionError(
                f"Zotero API key cannot {action} in group library "
                f"{self.library_id}: groups write is disabled on this key. "
                "Edit the key at https://www.zotero.org/settings/keys and "
                "enable write access for groups (or for this group), then retry."
            )
        raise PermissionError(
            f"Zotero API key cannot {action} in the user library: "
            "user library write is disabled on this key. "
            "Edit the key at https://www.zotero.org/settings/keys."
        )

    def _authenticated_user_id(self) -> int:
        """Return the user id behind the API key, regardless of library type.

        `self.library_id` is the *group* id on a group-scoped client, so any
        user-level endpoint has to resolve the owning user separately. Cached
        per client because it costs a request.

        Returns:
            The authenticated user's numeric id.
        """
        if self.library_type == "user":
            return int(self.library_id)
        cached = getattr(self, "_user_id_cache", None)
        if cached is None:
            cached = self._fetch_library_id()
            self._user_id_cache = cached
        return int(cached)

    def get_library_version(self) -> int:
        """Return the library's current version number.

        Zotero versions the whole library, not individual items. Save this value
        and pass it back as `since_version` to fetch only what changed.

        Returns:
            The `Last-Modified-Version` reported by the server, or 0.
        """
        resp = self._make_request(
            "HEAD",
            f"{self.base}/items",
            params={"limit": 1},
        )
        return int(resp.headers.get("Last-Modified-Version", "0") or 0)

    def _fetch_library_display_name(self) -> Optional[str]:
        endpoint = f"https://api.zotero.org/{self.library_type}s/{self.library_id}"
        try:
            resp = self._make_request("GET", endpoint)
            payload = resp.json()
        except Exception:
            return None

        if not isinstance(payload, dict):
            return None
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            return None

        for field in ("name", "displayName", "username", "title"):
            value = data.get(field)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def get_library_display_name(self) -> str:
        """Return the library's human-readable name, cached per client.

        Falls back to a generated name (for example `User 123456`) when the API
        does not supply one.

        Returns:
            Display name for the library this client points at.
        """
        cached = getattr(self, "_library_display_name_cache", None)
        if isinstance(cached, str) and cached.strip():
            return cached
        resolved = self._fetch_library_display_name()
        if not resolved:
            resolved = f"{self.library_type.title()} {self.library_id}"
        self._library_display_name_cache = resolved
        return resolved

    def prepend_bib_library_title(self, bib_text: str) -> str:
        """Prefix rendered bibliography text with the library's name.

        Args:
            bib_text: Bibliography text as returned by an export.

        Returns:
            The same text with a title line in front.
        """
        stripped = bib_text.lstrip()
        if not stripped:
            return bib_text

        title = f"{self.get_library_display_name()} (library_id={self.library_id})"
        library_marker = f"(library_id={self.library_id})"
        for line in stripped.splitlines():
            if line.strip():
                # Avoid duplicating headers if already present.
                if title in line or library_marker in line:
                    return bib_text
                break
        return f"\n% {title}\n\n{stripped}"

    def _cache_key(self, endpoint: str, params: Optional[dict[str, Any]]) -> str:
        return f"{endpoint}:{json.dumps(params or {}, sort_keys=True, default=str)}"

    def _get_with_conditional(
        self,
        endpoint: str,
        *,
        params: Optional[dict[str, Any]] = None,
        since_version: Optional[int] = None,
    ) -> tuple[requests.Response, bool]:
        """GET a resource, using `If-Modified-Since-Version` when it helps.

        Two different things can supply that version, and they mean opposite
        things to the caller:

        - The caller passed `since_version`, meaning "tell me whether this
          changed". A 304 is a real answer, and is reported as such.
        - The client remembered a version from an identical earlier request.
          The caller asked for data, not for change detection, so a 304 here
          would be an unwanted empty result. In that case the request is
          retried unconditionally and the body is returned.

        Without that second rule, calling a read twice on one client returned
        the rows the first time and an empty list the second.

        Args:
            endpoint: Path relative to the library base, or an absolute URL.
            params: Query parameters.
            since_version: Caller-supplied version for explicit change checks.

        Returns:
            The response, and whether it is a caller-requested 304.
        """
        query = dict(params or {})
        cache_key = self._cache_key(endpoint, query)
        caller_asked_for_changes = since_version is not None
        version_to_use = since_version
        if version_to_use is None and self.auto_conditional:
            version_to_use = self._version_cache.get(cache_key)

        headers: dict[str, str] = {}
        if version_to_use is not None:
            headers["If-Modified-Since-Version"] = str(version_to_use)

        url = endpoint if endpoint.startswith("http") else f"{self.base}/{endpoint.lstrip('/')}"
        resp = self._make_request(
            "GET",
            url,
            params=query,
            headers=headers,
            raise_for_status=False,
        )
        if resp.status_code == 304:
            if caller_asked_for_changes:
                return resp, True
            # The 304 came from our own remembered version. Drop it and ask
            # again so the caller gets the data it actually requested.
            self._version_cache.pop(cache_key, None)
            resp = self._make_request(
                "GET",
                url,
                params=query,
                raise_for_status=False,
            )

        resp.raise_for_status()
        if self.cache_versions:
            version = safe_int_coerce(
                resp.headers.get("Last-Modified-Version"),
                default=None,
                source_field="Last-Modified-Version",
            )
            if version is not None:
                self._version_cache[cache_key] = version
        return resp, False

    def _wrap_response(
        self,
        data: Any,
        response: requests.Response,
        *,
        limit: Optional[int],
        start: Optional[int],
        was_cached: bool,
    ) -> Union[ZoteroResponse, Any]:
        if not self.return_metadata:
            return data
        returned = len(data) if isinstance(data, list) else (1 if data else 0)
        meta = ResponseMetadata.from_response(
            response,
            limit=limit,
            start=start,
            returned=returned,
        )
        return ZoteroResponse(data=data, meta=meta, was_cached=was_cached)

    def _list_items_generic(
        self,
        endpoint: str,
        limit: int = 25,
        start: int = 0,
        item_type: Optional[str] = None,
        query: Optional[str] = None,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        exclude_types: Optional[Sequence[str]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        include_trashed: bool = False,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> Any:
        endpoint_for_request = endpoint
        scoped_collection = collection
        if collection and not endpoint.startswith("http"):
            normalized = endpoint.lstrip("/")
            if normalized in {"items", "items/top"}:
                # Use explicit collection endpoints to guarantee scope.
                quoted = urllib.parse.quote(collection, safe="")
                endpoint_for_request = f"collections/{quoted}/{normalized}"
                scoped_collection = None

        params: dict[str, Any] = {"limit": limit, "start": start}
        if item_type:
            params["itemType"] = item_type
        if query:
            params["q"] = query
        if qmode:
            params["qmode"] = qmode
        if scoped_collection:
            params["collection"] = scoped_collection
        if tag:
            params["tag"] = tag
        if sort:
            params["sort"] = sort
        if direction:
            params["direction"] = direction
        if include_trashed:
            params["includeTrashed"] = 1
        if item_keys:
            params["itemKey"] = ",".join(item_keys)
        if api_format:
            params["format"] = api_format
        if api_include:
            params["include"] = api_include
        if locale:
            params["locale"] = locale
        if linkwrap:
            params["linkwrap"] = 1

        resp, was_cached = self._get_with_conditional(
            endpoint_for_request,
            params=params,
            since_version=since_version,
        )

        if was_cached:
            data: Any = []
        else:
            if api_format:
                try:
                    data = resp.json()
                except ValueError:
                    data = resp.text
            else:
                data = resp.json()

        if exclude_types and isinstance(data, list):
            excluded = set(exclude_types)
            data = [it for it in data if it.get("data", {}).get("itemType") not in excluded]

        return self._wrap_response(
            data,
            resp,
            limit=limit,
            start=start,
            was_cached=was_cached,
        )

    def list_items(
        self,
        limit: int = 25,
        start: int = 0,
        item_type: Optional[str] = None,
        query: Optional[str] = None,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        exclude_types: Optional[Sequence[str]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        include_trashed: bool = False,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> Any:
        """List items in the library, including child notes and attachments.

        Use `list_top_items` instead when you want only parent items.

        Args:
            limit: Page size. Zotero caps this at 100.
            start: Zero-based offset for paging.
            item_type: Restrict to one item type, for example `journalArticle`.
            query: Search text matched against titles, creators, and years.
            qmode: `titleCreatorYear` (default) or `everything` for full text.
            collection: Restrict to a collection key.
            tag: Restrict to a tag name.
            sort: Field to sort by, for example `dateModified`.
            direction: `asc` or `desc`.
            exclude_types: Item types to drop from the result.
            since_version: Return only items changed after this library version.
            api_format: Zotero `format` parameter, for example `bibtex`.
            api_include: Zotero `include` parameter, for example `bib`.
            include_trashed: Include items sitting in the trash.
            item_keys: Restrict to specific item keys (batched fetch).
            locale: Locale for rendered output such as citations.
            linkwrap: Wrap URLs in anchor tags in rendered output.

        Returns:
            A list of item records, or a `ZoteroResponse` when the client was
            built with `return_metadata=True`.
        """
        return self._list_items_generic(
            "items",
            limit=limit,
            start=start,
            item_type=item_type,
            query=query,
            qmode=qmode,
            collection=collection,
            tag=tag,
            sort=sort,
            direction=direction,
            exclude_types=exclude_types,
            since_version=since_version,
            api_format=api_format,
            api_include=api_include,
            include_trashed=include_trashed,
            item_keys=item_keys,
            locale=locale,
            linkwrap=linkwrap,
        )

    def list_top_items(
        self,
        limit: int = 25,
        start: int = 0,
        item_type: Optional[str] = None,
        query: Optional[str] = None,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        exclude_types: Optional[Sequence[str]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> Any:
        """List only top-level items, excluding child notes and attachments.

        This is usually what you want when counting or exporting a bibliography.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset for paging.
            item_type: Restrict to one item type.
            query: Search text matched against titles, creators, and years.
            qmode: `titleCreatorYear` (default) or `everything`.
            collection: Restrict to a collection key.
            tag: Restrict to a tag name.
            sort: Field to sort by.
            direction: `asc` or `desc`.
            exclude_types: Item types to drop from the result.
            since_version: Return only items changed after this library version.
            api_format: Zotero `format` parameter.
            api_include: Zotero `include` parameter.
            item_keys: Restrict to specific item keys.
            locale: Locale for rendered output.
            linkwrap: Wrap URLs in anchor tags in rendered output.

        Returns:
            Top-level item records.
        """
        return self._list_items_generic(
            "items/top",
            limit=limit,
            start=start,
            item_type=item_type,
            query=query,
            qmode=qmode,
            collection=collection,
            tag=tag,
            sort=sort,
            direction=direction,
            exclude_types=exclude_types,
            since_version=since_version,
            api_format=api_format,
            api_include=api_include,
            item_keys=item_keys,
            locale=locale,
            linkwrap=linkwrap,
        )

    def list_trash_items(
        self,
        limit: int = 25,
        start: int = 0,
        item_type: Optional[str] = None,
        query: Optional[str] = None,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        exclude_types: Optional[Sequence[str]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> Any:
        """List items currently in the library's trash.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset for paging.
            item_type: Restrict to one item type.
            query: Search text.
            qmode: `titleCreatorYear` or `everything`.
            collection: Restrict to a collection key.
            tag: Restrict to a tag name.
            sort: Field to sort by.
            direction: `asc` or `desc`.
            exclude_types: Item types to drop from the result.
            since_version: Return only items changed after this version.
            api_format: Zotero `format` parameter.
            api_include: Zotero `include` parameter.
            item_keys: Restrict to specific item keys.
            locale: Locale for rendered output.
            linkwrap: Wrap URLs in anchor tags.

        Returns:
            Trashed item records.
        """
        return self._list_items_generic(
            "items/trash",
            limit=limit,
            start=start,
            item_type=item_type,
            query=query,
            qmode=qmode,
            collection=collection,
            tag=tag,
            sort=sort,
            direction=direction,
            exclude_types=exclude_types,
            since_version=since_version,
            api_format=api_format,
            api_include=api_include,
            item_keys=item_keys,
            locale=locale,
            linkwrap=linkwrap,
        )

    def list_publications_items(
        self,
        limit: int = 25,
        start: int = 0,
        item_type: Optional[str] = None,
        query: Optional[str] = None,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        exclude_types: Optional[Sequence[str]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> Any:
        """List items published to the user's public profile.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset for paging.
            item_type: Restrict to one item type.
            query: Search text.
            qmode: `titleCreatorYear` or `everything`.
            collection: Restrict to a collection key.
            tag: Restrict to a tag name.
            sort: Field to sort by.
            direction: `asc` or `desc`.
            exclude_types: Item types to drop from the result.
            since_version: Return only items changed after this version.
            api_format: Zotero `format` parameter.
            api_include: Zotero `include` parameter.
            item_keys: Restrict to specific item keys.
            locale: Locale for rendered output.
            linkwrap: Wrap URLs in anchor tags.

        Returns:
            Published item records.
        """
        if self.library_type != "user":
            raise RuntimeError("Publications endpoint is only available for user libraries.")
        endpoint = f"https://api.zotero.org/users/{self.library_id}/publications/items"
        return self._list_items_generic(
            endpoint,
            limit=limit,
            start=start,
            item_type=item_type,
            query=query,
            qmode=qmode,
            collection=collection,
            tag=tag,
            sort=sort,
            direction=direction,
            exclude_types=exclude_types,
            since_version=since_version,
            api_format=api_format,
            api_include=api_include,
            item_keys=item_keys,
            locale=locale,
            linkwrap=linkwrap,
        )

    def list_items_endpoint(self, endpoint: str, params: dict[str, Any]) -> Any:
        """Call an arbitrary items endpoint with raw parameters.

        An escape hatch for endpoints this client does not wrap yet.

        Args:
            endpoint: Path relative to the library base, or an absolute URL.
            params: Query parameters, passed through unchanged.

        Returns:
            The decoded JSON response.
        """
        url = endpoint if endpoint.startswith("http") else f"{self.base}/{endpoint.lstrip('/')}"
        resp = self._make_request("GET", url, params=params)
        if self.verbose and getattr(self, "log_headers", False):
            self._log_headers(resp.headers)
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def get_item_template(self, item_type: str, link_mode: Optional[str] = None) -> dict[str, Any]:
        """Fetch an empty item of a given type, with all valid fields present.

        Useful both for discovering which fields a type supports and as a starting
        point for `create_item`.

        Args:
            item_type: Zotero item type, for example `book` or `journalArticle`.
            link_mode: For attachments, one of `imported_file`, `imported_url`,
                `linked_file`, or `linked_url`.

        Returns:
            A blank item dictionary.
        """
        params = {"itemType": item_type}
        if link_mode:
            params["linkMode"] = link_mode
        url = "https://api.zotero.org/items/new"
        resp = self._make_request("GET", url, params=params)
        return resp.json()



    def get_item(self, key: str) -> dict[str, Any]:
        """Fetch one item by key.

        Fetching many items one at a time is the most common performance
        mistake against this API -- use `get_items` instead, which asks for up
        to 100 per request.

        Args:
            key: Zotero item key (the eight-character identifier).

        Returns:
            The item wrapper, with the fields under a `data` block.
        """
        resp = self._make_request("GET", f"{self.base}/items/{key}")
        if self.verbose and getattr(self, "log_headers", False):
            self._log_headers(resp.headers)
        return resp.json()

    def get_items(
        self,
        keys: Sequence[str],
        *,
        batch_size: int = 100,
        api_include: Optional[str] = None,
    ) -> dict[str, dict[str, Any]]:
        """Fetch many items by key in as few requests as possible.

        Zotero accepts a comma-separated `itemKey` filter, so N items cost
        ceil(N / 100) requests instead of N. On a 430-item collection that is
        five requests rather than four hundred and thirty.

        Args:
            keys: Item keys to fetch. Duplicates are collapsed; order of the
                returned mapping follows the server, not this argument.
            batch_size: Keys per request. Zotero caps a page at 100.
            api_include: Optional `include` parameter (for example `"bib"`).

        Returns:
            Mapping of item key to that item's `data` block. Keys the server did
            not return -- deleted or not visible to this API key -- are absent,
            so callers should treat a missing key as "not found" rather than
            assuming every requested key is present.
        """
        found: dict[str, dict[str, Any]] = {}
        unique = list(dict.fromkeys(str(key) for key in keys if key))
        for batch in chunked(unique, min(max(batch_size, 1), 100)):
            if not batch:
                continue
            records = unwrap_response_data(
                self.list_items(
                    limit=len(batch),
                    start=0,
                    item_keys=list(batch),
                    api_include=api_include,
                )
            )
            if not isinstance(records, list):
                continue
            for record in records:
                if not isinstance(record, dict):
                    continue
                data = record.get("data", record)
                key = record.get("key") or (data.get("key") if isinstance(data, dict) else None)
                if key and isinstance(data, dict):
                    found[str(key)] = data
        return found

    def get_collection(self, key: str) -> dict[str, Any]:
        """Fetch one collection by key.

        Args:
            key: Collection key.

        Returns:
            The collection wrapper, with fields under a `data` block.
        """
        resp = self._make_request("GET", f"{self.base}/collections/{key}")
        if self.verbose and getattr(self, "log_headers", False):
            self._log_headers(resp.headers)
        return resp.json()

    def create_item(self, item: dict[str, Any]) -> dict[str, Any]:
        """Create one item in the library.

        Args:
            item: Item data, most reliably built from `get_item_template`.

        Returns:
            The server's create report, including the new item's key.
        """
        headers = self._write_headers()
        resp = self._make_request(
            "POST",
            f"{self.base}/items",
            headers=headers,
            data=json.dumps([item]),
        )
        data = resp.json()
        if data.get("failed"):
            raise RuntimeError(f"Create failed: {data}")
        return list(data.get("successful", {}).values())[0]

    def create_collection(self, collection: dict[str, Any]) -> dict[str, Any]:
        """Create one collection.

        Args:
            collection: Collection data; `name` is required, `parentCollection`
                optional.

        Returns:
            The server's create report, including the new collection's key.
        """
        headers = self._write_headers()
        resp = self._make_request(
            "POST",
            f"{self.base}/collections",
            headers=headers,
            data=json.dumps([collection]),
        )
        data = resp.json()
        if data.get("failed"):
            raise RuntimeError(f"Create failed: {data}")
        return list(data.get("successful", {}).values())[0]

    def get_version(self, key: str) -> int:
        """Return the current version number of one item.

        Zotero rejects a write whose version is stale, which is how it prevents two
        clients from silently overwriting each other. Read the version, then pass it
        to `update_item` or `patch_item`.

        Args:
            key: Item key.

        Returns:
            The item's current version.
        """
        resp = self._make_request("HEAD", f"{self.base}/items/{key}")
        return int(resp.headers.get("Last-Modified-Version", "0") or 0)

    def get_collection_version(self, key: str) -> int:
        """Return the current version number of one collection.

        Args:
            key: Collection key.

        Returns:
            The collection's current version.
        """
        resp = self._make_request("HEAD", f"{self.base}/collections/{key}")
        return int(resp.headers.get("Last-Modified-Version", "0") or 0)

    def update_item(self, key: str, item: dict[str, Any], version: Optional[int] = None) -> dict[str, Any]:
        """Replace an item's fields wholesale.

        Any field omitted from `item` is cleared. Use `patch_item` to change a few
        fields and leave the rest alone.

        Args:
            key: Item key.
            item: Complete replacement data.
            version: Expected current version; omit to look it up first.

        Returns:
            The server's response.

        Raises:
            requests.HTTPError: 412 when the item changed since `version`.
        """
        headers: dict[str, str] = {}
        if version is None:
            version = self.get_version(key)
        headers["If-Unmodified-Since-Version"] = str(version)
        resp = self._make_request(
            "PUT",
            f"{self.base}/items/{key}",
            headers=headers,
            data=json.dumps(item),
        )
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    def update_collection(self, key: str, collection: dict[str, Any], version: Optional[int] = None) -> dict[str, Any]:
        """Replace a collection's fields wholesale.

        Args:
            key: Collection key.
            collection: Complete replacement data.
            version: Expected current version; omit to look it up first.

        Returns:
            The server's response.
        """
        headers: dict[str, str] = {}
        if version is None:
            version = self.get_collection_version(key)
        headers["If-Unmodified-Since-Version"] = str(version)
        resp = self._make_request(
            "PUT",
            f"{self.base}/collections/{key}",
            headers=headers,
            data=json.dumps(collection),
        )
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    def patch_item(self, key: str, patch_data: dict[str, Any], version: Optional[int] = None) -> dict[str, Any]:
        """Change some of an item's fields, leaving the others untouched.

        Args:
            key: Item key.
            patch_data: Only the fields to change.
            version: Expected current version; omit to look it up first.

        Returns:
            The server's response.

        Raises:
            requests.HTTPError: 412 when the item changed since `version`.
        """
        headers: dict[str, str] = {}
        if version is None:
            version = self.get_version(key)
        headers["If-Unmodified-Since-Version"] = str(version)
        resp = self._make_request(
            "PATCH",
            f"{self.base}/items/{key}",
            headers=headers,
            data=json.dumps(patch_data),
        )
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    def patch_items_batch(self, patches: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """Apply up to 50 version-guarded partial item updates in one request.

        Each input mapping must contain ``key``, ``version``, and a ``patch``
        mapping.  Zotero's multi-item ``POST /items`` endpoint follows PATCH
        semantics, so fields absent from an individual patch are preserved.  A
        version is embedded in every item rather than using a library-wide
        precondition; this lets concurrent changes skip only the affected item.
        """
        items: list[dict[str, Any]] = []
        for entry in patches:
            key = str(entry.get("key") or "").strip()
            version = entry.get("version")
            patch = entry.get("patch")
            if not key:
                raise ValueError("Each batch patch requires an item key.")
            if not isinstance(version, int):
                raise ValueError(f"Batch patch for {key!r} requires an integer version.")
            if not isinstance(patch, Mapping) or not patch:
                raise ValueError(f"Batch patch for {key!r} requires a nonempty patch mapping.")
            protected = {"key", "version"} & set(patch)
            if protected:
                raise ValueError(
                    f"Batch patch for {key!r} must not duplicate protected fields: "
                    f"{', '.join(sorted(protected))}."
                )
            items.append({"key": key, "version": version, **dict(patch)})
        if not items:
            return {"successful": {}, "unchanged": {}, "failed": {}}
        if len(items) > 50:
            raise ValueError("Zotero accepts at most 50 items in one batch update.")
        resp = self._make_request(
            "POST",
            f"{self.base}/items",
            # Multi-object endpoints take a top-level JSON array.  Wrapping it
            # in an ``items`` object is a 400 under Zotero Web API v3.
            data=json.dumps(items),
        )
        if not resp.content:
            return {}
        return resp.json()

    def patch_collection(self, key: str, patch_data: dict[str, Any], version: Optional[int] = None) -> dict[str, Any]:
        """Change some of a collection's fields, leaving the others untouched.

        Args:
            key: Collection key.
            patch_data: Only the fields to change.
            version: Expected current version; omit to look it up first.

        Returns:
            The server's response.
        """
        current = self.get_collection(key)
        current_data = extract_collection_data(current)
        current_data.update(patch_data)
        return self.update_collection(key, current_data, version=version)

    def delete_item(self, key: str, version: Optional[int] = None) -> None:
        """Delete an item.

        Zotero represents the trash as a `deleted` flag on the item, so to move
        an item to the trash rather than remove it, patch it with
        `{"deleted": True}` instead of calling this.

        The API rejects an unversioned delete with 428, so a version is always
        sent; when none is supplied it is looked up first.

        Args:
            key: Item key.
            version: Expected current version; omit to look it up first.

        Raises:
            requests.HTTPError: 412 when the item changed since `version`.
        """
        headers: dict[str, str] = {}
        if version is None:
            version = self.get_version(key)
        headers["If-Unmodified-Since-Version"] = str(version)
        self._make_request("DELETE", f"{self.base}/items/{key}", headers=headers)

    def delete_collection(self, key: str, version: Optional[int] = None) -> None:
        """Delete a collection.

        Items in the collection are not deleted; they lose this collection
        membership.

        Args:
            key: Collection key.
            version: Expected current version; omit to look it up first.

        Raises:
            requests.HTTPError: 412 when the collection changed since `version`.
        """
        headers: dict[str, str] = {}
        if version is None:
            version = self.get_collection_version(key)
        headers["If-Unmodified-Since-Version"] = str(version)
        self._make_request("DELETE", f"{self.base}/collections/{key}", headers=headers)

    def list_children(
        self,
        parent: str,
        limit: int = 25,
        start: int = 0,
    ) -> list[dict[str, Any]]:
        """List one raw child-item page for a parent Zotero item.

        A child page can contain attachments, notes, annotations, and linked
        data in arbitrary order. Callers that need to page by raw child offset
        (for example, singular-note guards) must use this method rather than
        incrementing an offset by a filtered note count.
        """
        if not parent:
            raise ValueError("parent key is required when listing child items")
        resp = self._make_request(
            "GET",
            f"{self.base}/items/{parent}/children",
            params={"limit": limit, "start": start},
        )
        return resp.json()

    def list_notes(
        self,
        parent: Optional[str] = None,
        limit: int = 25,
        start: int = 0,
    ) -> list[dict[str, Any]]:
        # Same caveat as list_attachments: parentItem isn't a valid query on /items.
        """List note items, optionally only those under one parent.

        Args:
            parent: Parent item key; omit for library-wide notes.
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.

        Returns:
            Note item records.
        """
        if parent:
            items = self.list_children(parent, limit=limit, start=start)
            return [it for it in items if it.get("data", {}).get("itemType") == "note"]
        params = {"itemType": "note", "limit": limit, "start": start}
        resp = self._make_request("GET", f"{self.base}/items", params=params)
        return resp.json()



    def list_items_with_progress(
        self,
        limit: int = 100,
        start: int = 0,
        **kwargs: Any,
    ) -> list[Any]:
        """List items while rendering a progress bar.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.

        Returns:
            Item records.
        """
        page_size = max(limit, 1)
        all_items: list[Any] = []
        offset = start

        if not self.show_progress:
            while True:
                batch = self.list_items(limit=page_size, start=offset, **kwargs)
                data = batch.data if isinstance(batch, ZoteroResponse) else batch
                if not isinstance(data, list):
                    break
                all_items.extend(data)
                if len(data) < page_size:
                    break
                offset += page_size
            return all_items

        with ProgressTracker(show_progress=True) as progress:
            task_id = progress.add_task("Fetching items", total=None)
            while True:
                batch = self.list_items(limit=page_size, start=offset, **kwargs)
                data = batch.data if isinstance(batch, ZoteroResponse) else batch
                if not isinstance(data, list):
                    break
                all_items.extend(data)
                progress.update(task_id, advance=len(data))
                if len(data) < page_size:
                    break
                offset += page_size
        return all_items


    def _translation_server_request(
        self,
        server_url: str,
        endpoint: str,
        *,
        payload: Optional[Any] = None,
        params: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> Any:
        url = f"{server_url.rstrip('/')}/{endpoint.lstrip('/')}"
        req_timeout: Any = timeout if timeout is not None else self.timeout
        request_headers: dict[str, str] = dict(headers or {})

        # First try JSON payloads, then form/data payloads for compatibility.
        if isinstance(payload, (dict, list)):
            resp = requests.post(url, json=payload, params=params, headers=request_headers, timeout=req_timeout)
            if resp.status_code >= 400:
                form_headers = dict(request_headers)
                form_headers.pop("Content-Type", None)
                resp = requests.post(url, data=payload, params=params, headers=form_headers, timeout=req_timeout)
        elif payload is None:
            resp = requests.post(url, params=params, headers=request_headers, timeout=req_timeout)
        else:
            resp = requests.post(url, data=payload, params=params, headers=request_headers, timeout=req_timeout)

        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def translate_web(self, source_url: str, *, server_url: str, timeout: Optional[float] = None) -> Any:
        """Extract item metadata from a web page via the translation server.

        Args:
            source_url: Page to translate.
            server_url: Translation server base URL; defaults to the configured one.
            timeout: Seconds to wait.

        Returns:
            Items in Zotero shape, ready for `create_item`.
        """
        payload = {"url": source_url}
        return self._translation_server_request(server_url, "web", payload=payload, timeout=timeout)

    def translate_search(self, query: str, *, server_url: str, timeout: Optional[float] = None) -> Any:
        """Resolve an identifier (DOI, ISBN, PMID, arXiv) to item metadata.

        Args:
            query: The identifier to resolve.
            server_url: Translation server base URL; defaults to the configured one.
            timeout: Seconds to wait.

        Returns:
            Items in Zotero shape, ready for `create_item`.
        """
        candidates = (
            {"q": query},
            {"text": query},
            {"identifier": query},
            {"doi": query},
            {"url": query},
        )
        last_error: Optional[Exception] = None
        for payload in candidates:
            try:
                return self._translation_server_request(server_url, "search", payload=payload, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
        if last_error is None:
            raise RuntimeError("Translation search failed.")
        raise RuntimeError(f"Translation search failed for all payload variants: {last_error}") from last_error

    def translate_import(
        self,
        path: pathlib.Path,
        *,
        server_url: str,
        timeout: Optional[float] = None,
    ) -> Any:
        """Import a reference file (BibTeX, RIS, and similar) as Zotero items.

        Args:
            path: File to import.
            server_url: Translation server base URL; defaults to the configured one.
            timeout: Seconds to wait.

        Returns:
            Items in Zotero shape, ready for `create_item`.
        """
        file_path = pathlib.Path(path).expanduser()
        if not file_path.exists():
            raise FileNotFoundError(f"Import file not found: {file_path}")
        content_type = mimetypes.guess_type(str(file_path))[0] or "text/plain"
        data = file_path.read_bytes()
        headers = {"Content-Type": content_type}
        return self._translation_server_request(
            server_url,
            "import",
            payload=data,
            timeout=timeout,
            headers=headers,
        )

    def translate_export(
        self,
        items: list[dict[str, Any]],
        *,
        export_format: str,
        server_url: str,
        timeout: Optional[float] = None,
    ) -> Any:
        """Render items into an export format via the translation server.

        Args:
            items: Items in Zotero shape.
            export_format: Target format, for example `bibtex`.
            server_url: Translation server base URL; defaults to the configured one.
            timeout: Seconds to wait.

        Returns:
            The exported text.
        """
        payload = {"items": items, "format": export_format}
        return self._translation_server_request(server_url, "export", payload=payload, timeout=timeout)

    def render_citation(
        self,
        keys: list[str],
        *,
        mode: str = "bibliography",
        style: Optional[str] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> Any:
        """Render citations or a bibliography for the given items.

        Args:
            keys: Item keys to render.
            mode: `citation` for inline references, `bib` for a bibliography.
            style: CSL style name, for example `apa`.
            locale: Locale for the rendered output.
            linkwrap: Wrap URLs in anchor tags.

        Returns:
            The rendered text.
        """
        if not keys:
            raise ValueError("At least one item key is required.")
        params: dict[str, Any] = {}
        if style:
            params["style"] = style
        if locale:
            params["locale"] = locale
        if linkwrap:
            params["linkwrap"] = 1
        if mode == "citation":
            params["format"] = "json"
            params["include"] = "citation"
        else:
            params["format"] = "bib"
        if len(keys) == 1:
            url = f"{self.base}/items/{keys[0]}"
        else:
            url = f"{self.base}/items"
            params["itemKey"] = ",".join(keys)
        resp = self._make_request("GET", url, params=params)
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def watch_changes(
        self,
        *,
        interval: float = 10.0,
        since_version: Optional[int] = None,
        max_events: Optional[int] = None,
        include_keys: bool = True,
        batch_limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Poll the library version and yield a record of each change.

        Blocks between polls, so this is meant for a long-running process rather
        than a request handler.

        Args:
            interval: Seconds between polls.
            since_version: Version to start from; defaults to the current one.
            max_events: Stop after this many change events; None to run forever.
            include_keys: Include the changed item keys in each event.
            batch_limit: Page size when fetching changed keys.

        Returns:
            The change events observed.
        """
        current_version = since_version if since_version is not None else self.get_library_version()
        events: list[dict[str, Any]] = []
        emitted = 0
        while True:
            time.sleep(max(interval, 0.1))
            latest_version = self.get_library_version()
            if latest_version <= current_version:
                continue

            keys: list[str] = []
            if include_keys:
                changed = self.list_items(
                    limit=max(batch_limit, 1),
                    start=0,
                    since_version=current_version,
                    api_format="versions",
                )
                if isinstance(changed, dict):
                    keys = sorted(str(k) for k in changed.keys())
                elif isinstance(changed, list):
                    for item in changed:
                        key = item.get("key") or item.get("data", {}).get("key")
                        if key:
                            keys.append(str(key))

            event = {
                "from_version": current_version,
                "to_version": latest_version,
                "changed_count": len(keys),
                "keys": keys,
                "timestamp": int(time.time()),
            }
            events.append(event)
            emitted += 1
            current_version = latest_version
            if max_events is not None and emitted >= max_events:
                break
        return events


    # ------------------------------------------------------------------
    # Reads and writes that had no faster override
    # ------------------------------------------------------------------
    # These came from the old base class. They are ordinary members of the
    # client now, and the read paths below were moved onto
    # `_get_with_conditional` so they share the same caching, retry, and
    # Backoff-header handling as every other read.

    @property
    def base(self) -> str:
        """Base URL for this library, for example `https://api.zotero.org/users/123`."""
        return f"https://api.zotero.org/{self.library_type}s/{self.library_id}"

    def _log(self, msg: str) -> None:
        if self.verbose:
            sys.stderr.write(f"[zot] {msg}\n")

    def _log_headers(self, headers: Mapping[str, Any]) -> None:
        if self.verbose:
            hdrs = {k: v for k, v in headers.items()}
            sys.stderr.write(json.dumps({"headers": hdrs}, indent=2) + "\n")

    def _write_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.library_version is not None:
            headers["If-Unmodified-Since-Version"] = str(self.library_version)
            return headers
        token = self.write_token or uuid.uuid4().hex
        headers["Zotero-Write-Token"] = token
        return headers

    def create_note(self, parent: str, note_html: str) -> dict[str, Any]:
        """Create a child note under an item.

        Args:
            parent: Parent item key.
            note_html: Note body as HTML; Zotero notes are HTML, not plain text.

        Returns:
            The server's create report, including the new note's key.
        """
        payload = {"itemType": "note", "parentItem": parent, "note": note_html}
        return self.create_item(payload)

    def update_note(self, key: str, note_html: str, version: Optional[int] = None) -> dict[str, Any]:
        """Replace the body of an existing note.

        Args:
            key: Note item key.
            note_html: Replacement body as HTML.
            version: Expected current version; omit to look it up first.

        Returns:
            The server's response.
        """
        item = self.get_item(key)
        item["data"]["note"] = note_html
        return self.update_item(key, item["data"], version)

    def search(
        self,
        query: str,
        limit: int = 25,
        start: int = 0,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        exclude_types: Optional[Sequence[str]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        include_trashed: bool = False,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> list[dict[str, Any]]:
        """Search the library by text.

        A thin wrapper over `list_items` with `query` filled in; every filter that
        works there works here.

        Args:
            query: Search text.
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.
            qmode: `titleCreatorYear` (default) or `everything` for full text.
            collection: Restrict to a collection key.
            tag: Restrict to a tag name.
            sort: Field to sort by.
            direction: `asc` or `desc`.
            exclude_types: Item types to drop from the result.
            since_version: Return only items changed after this version.
            api_format: Zotero `format` parameter.
            api_include: Zotero `include` parameter.
            include_trashed: Include trashed items.
            item_keys: Restrict to specific item keys.
            locale: Locale for rendered output.
            linkwrap: Wrap URLs in anchor tags.

        Returns:
            Matching item records.
        """
        return self.list_items(
            limit=limit,
            start=start,
            query=query,
            qmode=qmode,
            collection=collection,
            tag=tag,
            sort=sort,
            direction=direction,
            exclude_types=exclude_types,
            since_version=since_version,
            api_format=api_format,
            api_include=api_include,
            include_trashed=include_trashed,
            item_keys=item_keys,
            locale=locale,
            linkwrap=linkwrap,
        )

    def _cached_list(
        self,
        endpoint: str,
        params: dict[str, Any],
        *,
        since_version: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Run a list read through the conditional-GET path.

        Shared by the collection, tag, and group readers. A 304 means the caller
        already has the current version, so an empty list is returned rather
        than re-parsing an unchanged body.

        Args:
            endpoint: Path relative to the library base, or an absolute URL.
            params: Query parameters.
            since_version: Explicit `If-Modified-Since-Version`; defaults to the
                version remembered from the previous identical request.

        Returns:
            The decoded list, or `[]` when the server reports no change.
        """
        self._log(f"GET {endpoint} params={params}")
        resp, was_cached = self._get_with_conditional(
            endpoint, params=params, since_version=since_version
        )
        if self.verbose and getattr(self, "log_headers", False):
            self._log_headers(resp.headers)
        if was_cached:
            return []
        return resp.json()

    def list_collections(self, limit: int = 100, start: int = 0, parent: Optional[str] = None, since_version: Optional[int] = None) -> list[dict[str, Any]]:
        """List collections, newest library version first.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.
            parent: Restrict to children of this collection key.
            since_version: Only return collections changed since this version.

        Returns:
            Collection records; empty when the server reports no change.
        """
        params: dict[str, Any] = {"limit": limit, "start": start}
        if parent:
            params["parentCollection"] = parent
        if since_version is not None:
            params["since"] = since_version
        return self._cached_list("collections", params, since_version=since_version)

    def list_tags(self, limit: int = 100, start: int = 0, since_version: Optional[int] = None) -> list[dict[str, Any]]:
        """List tags in the library.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.
            since_version: Only return tags changed since this version.

        Returns:
            Tag records; empty when the server reports no change.
        """
        params: dict[str, Any] = {"limit": limit, "start": start}
        if since_version is not None:
            params["since"] = since_version
        return self._cached_list("tags", params, since_version=since_version)

    def list_groups(self, limit: int = 100, start: int = 0, since_version: Optional[int] = None) -> list[dict[str, Any]]:
        """List the groups this user belongs to.

        This is a user-level endpoint, so it asks about the user behind the API
        key rather than about `library_id`. On a group-scoped client those are
        different numbers, which is why the user id is resolved separately
        instead of being read off `self.library_id`.

        Args:
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.
            since_version: Only return groups changed since this version.

        Returns:
            Group records.
        """
        url = f"https://api.zotero.org/users/{self._authenticated_user_id()}/groups"
        params: dict[str, Any] = {"limit": limit, "start": start}
        if since_version is not None:
            params["since"] = since_version
        return self._cached_list(url, params, since_version=since_version)

    def list_items_all_libraries(
        self,
        limit_per_library: int = 10,
        start: int = 0,
        item_type: Optional[str] = None,
        query: Optional[str] = None,
        qmode: Optional[str] = None,
        collection: Optional[str] = None,
        tag: Optional[str] = None,
        sort: Optional[str] = None,
        direction: Optional[str] = None,
        include_user: bool = True,
        group_ids: Optional[list[int]] = None,
        since_version: Optional[int] = None,
        api_format: Optional[str] = None,
        api_include: Optional[str] = None,
        include_trashed: bool = False,
        item_keys: Optional[list[str]] = None,
        locale: Optional[str] = None,
        linkwrap: bool = False,
    ) -> list[dict[str, Any]]:
        """Search the user's own library and every group they belong to.

        Costs one request per library, so `limit_per_library` is kept small by
        default. Failures in one group do not abort the others.

        Args:
            limit_per_library: Page size per library.
            start: Zero-based offset applied to each library.
            item_type: Restrict to one item type.
            query: Search text.
            qmode: `titleCreatorYear` or `everything`.
            collection: Restrict to a collection key.
            tag: Restrict to a tag name.
            sort: Field to sort by.
            direction: `asc` or `desc`.
            include_user: Include the user's personal library.
            group_ids: Restrict to these group ids instead of all groups.
            since_version: Return only items changed after this version.
            api_format: Zotero `format` parameter.
            api_include: Zotero `include` parameter.
            include_trashed: Include trashed items.
            item_keys: Restrict to specific item keys.
            locale: Locale for rendered output.
            linkwrap: Wrap URLs in anchor tags.

        Returns:
            Results grouped by library, with any per-library errors recorded.
        """
        results: list[dict[str, Any]] = []

        def _gather(client: _ZoteroAPIClientBase, ltype: str, lid: int) -> None:
            items = client.list_items(
                limit=limit_per_library,
                start=start,
                item_type=item_type,
                query=query,
                qmode=qmode,
                collection=collection,
                tag=tag,
                sort=sort,
                direction=direction,
                since_version=since_version,
                api_format=api_format,
                api_include=api_include,
                include_trashed=include_trashed,
                item_keys=item_keys,
                locale=locale,
                linkwrap=linkwrap,
            )
            results.append({"library_type": ltype, "library_id": lid, "items": items})

        if include_user:
            _gather(self, "user", self.library_id)

        if group_ids is None:
            group_ids = []
            start = 0
            while True:
                batch = self.list_groups(limit=100, start=start)
                if not batch:
                    break
                for g in batch:
                    gid = None
                    if isinstance(g, dict):
                        gid = (
                            g.get("id")
                            or g.get("groupID")
                            or g.get("groupId")
                            or g.get("data", {}).get("id")
                            or g.get("data", {}).get("groupID")
                            or g.get("data", {}).get("groupId")
                        )
                    if gid:
                        group_ids.append(int(gid))
                if len(batch) < 100:
                    break
                start += 100

        for gid in group_ids or []:
            base_timeout = (
                self.timeout[0]
                if isinstance(self.timeout, tuple) and self.timeout[0] is not None
                else (float(self.timeout) if not isinstance(self.timeout, tuple) else 30.0)
            )
            gclient = ZoteroAPIClient(
                library_id=gid,
                library_type="group",
                timeout=base_timeout,
            )
            _gather(gclient, "group", gid)

        return results

    def count_missing_pdfs(self, group_id: int, limit: int = 100) -> dict[str, int]:
        """Count items in a group that have no PDF attachment.

        Walks every parent item and its children, so it is one request per item
        plus paging. Expect it to be slow on a large group.

        Args:
            group_id: Group library id to inspect.
            limit: Page size while walking the library.

        Returns:
            `group_id`, `total_parent_items` (parents examined), and
            `missing_pdf` (how many of those had no PDF attachment).
        """
        base = f"https://api.zotero.org/groups/{group_id}"
        checked = 0
        missing_pdf = 0
        start = 0
        while True:
            resp = self._make_request(
                "GET",
                f"{base}/items",
                params={"limit": limit, "start": start},
            )
            batch = resp.json()
            if not batch:
                break
            for item in batch:
                data = item.get("data", {})
                if data.get("itemType") in {"note", "attachment"}:
                    continue
                key = data.get("key")
                checked += 1
                has_pdf = False
                child_start = 0
                child_limit = 200
                while True:
                    children = self._make_request(
                        "GET",
                        f"{base}/items/{key}/children",
                        params={"limit": child_limit, "start": child_start},
                    )
                    child_batch = children.json()
                    if not child_batch:
                        break
                    for child in child_batch:
                        cdata = child.get("data", {})
                        if cdata.get("itemType") != "attachment":
                            continue
                        mime = (cdata.get("contentType") or "").lower()
                        if "pdf" in mime:
                            has_pdf = True
                            break
                    if has_pdf or len(child_batch) < child_limit:
                        break
                    child_start += child_limit
                if not has_pdf:
                    missing_pdf += 1
            start += limit
            if len(batch) < limit:
                break
        return {"group_id": group_id, "total_parent_items": checked, "missing_pdf": missing_pdf}


# Legacy alias: the client used to be split across a private base class and
# this subclass. External code (and older tests) still import the base name.
_ZoteroAPIClientBase = ZoteroAPIClient

# ---------------------------------------------------------------------------
# shared_pdf integration
# ---------------------------------------------------------------------------
# `shared_pdf` bolts a `find_pdf` / `fetch_pdf` surface onto the client class so
# PDF resolution works the same way across every first-party client. It is done
# at import time, and here rather than in the CLI, so library users get it too.
try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    # Running as a loose script: put the sibling clients dir on the path.
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api

attach_pdf_finder_api(ZoteroAPIClient, source_name="zotero")
