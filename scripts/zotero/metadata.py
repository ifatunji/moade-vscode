"""Turning messy human strings into Zotero creator and title fields.

Author lines arrive as 'Smith, J. and Doe, A.', as PDF metadata, or as
HTML meta tags. These helpers normalize all of that into the
`{creatorType, firstName, lastName}` shape Zotero expects, and fetch
remote pages when metadata has to be recovered from a URL."""

from __future__ import annotations

import contextlib
import html
import http.cookiejar
import io
import logging
import os
import pathlib
import re
import tempfile
import urllib.parse
from typing import Any, Dict, List, Optional, Sequence

from .models import safe_int_coerce, safe_str_coerce
from .pdf import read_text_file
from .runtime import ensure_http_dependencies, requests

def normalize_creator_text(value: str) -> str:
    """Collapse whitespace and strip separators from a creator string.

    Args:
        value: Raw creator text.

    Returns:
        The cleaned text.
    """
    clean = html.unescape(value)
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip(" \t\r\n.;,")
    return clean


def parse_creator_name(name: str, *, creator_type: str = "author") -> Optional[Dict[str, Any]]:
    """Parse one person's name into Zotero's creator shape.

    Handles both `Last, First` and `First Last`, and falls back to a
    single-field name for institutions.

    Args:
        name: The name as written.
        creator_type: Zotero creator type, for example `author` or `editor`.

    Returns:
        A creator dictionary, or None if nothing usable was found.
    """
    clean = normalize_creator_text(name)
    if not clean:
        return None
    if clean.lower() in {"author", "authors", "unknown"}:
        return None
    if "," in clean:
        last, first = [part.strip() for part in clean.split(",", 1)]
        if last and first:
            return {
                "creatorType": creator_type,
                "firstName": first,
                "lastName": last,
            }
    parts = clean.split()
    if len(parts) >= 2:
        return {
            "creatorType": creator_type,
            "firstName": " ".join(parts[:-1]),
            "lastName": parts[-1],
        }
    return None


def dedupe_creators(creators: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove duplicate creators while keeping the original order.

    Args:
        creators: Creator dictionaries, possibly with repeats.

    Returns:
        The unique creators, in first-seen order.
    """
    out: List[Dict[str, Any]] = []
    seen = set()
    for creator in creators:
        key = (
            safe_str_coerce(creator.get("creatorType"), default="author"),
            safe_str_coerce(creator.get("firstName"), default=""),
            safe_str_coerce(creator.get("lastName"), default=""),
            safe_int_coerce(creator.get("fieldMode"), default=0),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(creator))
    return out


def extract_creators_from_html_text(
    text: str,
    *,
    creator_type: str = "author",
) -> List[Dict[str, Any]]:
    """Pull author names out of an HTML page's meta tags.

    Args:
        text: Page HTML.
        creator_type: Zotero creator type to assign.

    Returns:
        Creator dictionaries found in the markup.
    """
    patterns = [
        re.compile(r'<meta[^>]+(?:name|property)=["\']citation_author["\'][^>]+content=["\']([^"\']+)["\']', re.I),
        re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']citation_author["\']', re.I),
        re.compile(r'<meta[^>]+(?:name|property)=["\']dc\.creator(?:\.personalname)?["\'][^>]+content=["\']([^"\']+)["\']', re.I),
        re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']dc\.creator(?:\.personalname)?["\']', re.I),
        re.compile(r'<meta[^>]+(?:name|property)=["\']author["\'][^>]+content=["\']([^"\']+)["\']', re.I),
        re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']author["\']', re.I),
        re.compile(r'<span[^>]+class=["\'][^"\']*author-name[^"\']*["\'][^>]*>([^<]+)</span>', re.I),
    ]
    creators: List[Dict[str, Any]] = []
    for pattern in patterns:
        for match in pattern.findall(text):
            creator = parse_creator_name(match, creator_type=creator_type)
            if creator:
                creators.append(creator)
    return dedupe_creators(creators)


def extract_creators_from_html_file(
    path: pathlib.Path,
    *,
    creator_type: str = "author",
    max_chars: int = 3_000_000,
) -> List[Dict[str, Any]]:
    """Pull author names out of a saved HTML file.

    Args:
        path: HTML file.
        creator_type: Zotero creator type to assign.

    Returns:
        Creator dictionaries found in the markup.
    """
    if not path.exists() or not path.is_file():
        return []
    text = read_text_file(path, max_chars=max_chars)
    return extract_creators_from_html_text(text, creator_type=creator_type)


def extract_title_from_html_text(text: str) -> Optional[str]:
    """Pull a title out of an HTML page, preferring citation meta tags.

    Args:
        text: Page HTML.

    Returns:
        The title, or None if none was found.
    """
    patterns = [
        re.compile(r'<meta[^>]+(?:name|property)=["\']citation_title["\'][^>]+content=["\']([^"\']+)["\']', re.I),
        re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']citation_title["\']', re.I),
        re.compile(r'<meta[^>]+(?:name|property)=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', re.I),
        re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']og:title["\']', re.I),
        re.compile(r'<title[^>]*>(.*?)</title>', re.I | re.S),
        re.compile(r'<h1[^>]*>(.*?)</h1>', re.I | re.S),
    ]
    for pattern in patterns:
        match = pattern.search(text)
        if not match:
            continue
        title = normalize_creator_text(match.group(1))
        if title:
            return title
    return None


def looks_like_url(value: str) -> bool:
    """Report whether a string is an http or https URL.

    Args:
        value: String to check.

    Returns:
        True when it parses as a web URL.
    """
    lowered = value.strip().lower()
    return lowered.startswith(("http://", "https://"))


def parse_pdf_author_field(author_text: str, *, creator_type: str = "author") -> List[Dict[str, Any]]:
    """Parse the author string from a PDF's metadata.

    Args:
        author_text: Raw `Author` value, which may list several people.
        creator_type: Zotero creator type to assign.

    Returns:
        Creator dictionaries.
    """
    text = normalize_creator_text(author_text)
    if not text:
        return []
    parts = re.split(r"\s*(?:;| and | & |\n)\s*", text)
    creators: List[Dict[str, Any]] = []
    for part in parts:
        creator = parse_creator_name(part, creator_type=creator_type)
        if creator:
            creators.append(creator)
    return dedupe_creators(creators)


def extract_metadata_from_pdf_file(
    path: pathlib.Path,
    *,
    creator_type: str = "author",
) -> Dict[str, Any]:
    """Read title and author metadata embedded in a PDF.

    PDF metadata is frequently wrong or empty, so treat the result as a
    suggestion to verify rather than as authoritative.

    Args:
        path: PDF file.
        creator_type: Zotero creator type to assign.

    Returns:
        Whatever title and creators could be recovered.
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("Missing dependency: pypdf. Install pypdf>=4.3.1.") from exc

    pypdf_logger = logging.getLogger("pypdf")
    pypdf_reader_logger = logging.getLogger("pypdf._reader")
    previous_levels = (pypdf_logger.level, pypdf_reader_logger.level)
    pypdf_logger.setLevel(logging.ERROR)
    pypdf_reader_logger.setLevel(logging.ERROR)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            reader = PdfReader(str(path))
            meta = reader.metadata or {}
    finally:
        pypdf_logger.setLevel(previous_levels[0])
        pypdf_reader_logger.setLevel(previous_levels[1])

    title = None
    author = None
    if isinstance(meta, dict):
        title = normalize_creator_text(str(meta.get("/Title") or meta.get("Title") or ""))
        author = normalize_creator_text(str(meta.get("/Author") or meta.get("Author") or ""))
    else:
        title = normalize_creator_text(str(getattr(meta, "title", "") or ""))
        author = normalize_creator_text(str(getattr(meta, "author", "") or ""))

    creators = parse_pdf_author_field(author or "", creator_type=creator_type)
    return {"title": title or None, "creators": creators}


def resolve_cookie_file(cookie_file: Optional[pathlib.Path]) -> Optional[pathlib.Path]:
    """Locate a Netscape cookie file for authenticated fetches.

    Args:
        cookie_file: Explicit path, if the caller has one.

    Returns:
        The path to use, or None when no cookie file is available.
    """
    if cookie_file is None:
        env_value = (
            os.environ.get("ZOTERO_COOKIE_FILE")
            or os.environ.get("ZOT_COOKIE_FILE")
            or os.environ.get("WISC_COOKIE_FILE")
        )
        if env_value:
            cookie_file = pathlib.Path(env_value).expanduser()
    if cookie_file is None:
        return None
    cookie_path = pathlib.Path(cookie_file).expanduser()
    if not cookie_path.exists():
        raise FileNotFoundError(f"Cookie file not found: {cookie_path}")
    return cookie_path


def build_external_fetch_session(cookie_file: Optional[pathlib.Path] = None) -> Any:
    """Build an HTTP session for fetching non-Zotero pages.

    Uses a browser-like user agent and optional cookies, because publisher
    sites often refuse a default client.

    Args:
        cookie_file: Netscape cookie file to load.

    Returns:
        A configured requests session.
    """
    ensure_http_dependencies("External fetch support")
    session = requests.Session()
    session.headers["User-Agent"] = "zot.py repair-report"
    resolved_cookie_file = resolve_cookie_file(cookie_file)
    if resolved_cookie_file:
        jar = http.cookiejar.MozillaCookieJar(str(resolved_cookie_file))
        jar.load(ignore_discard=True, ignore_expires=True)
        session.cookies = jar
    return session


def remote_fetch_result(
    url: str,
    *,
    cookie_file: Optional[pathlib.Path] = None,
    timeout: float = 30.0,
    max_text_chars: int = 3_000_000,
) -> Dict[str, Any]:
    """Fetch a URL and report what came back.

    Args:
        url: URL to fetch.
        session: Session to reuse; one is created when omitted.
        timeout: Seconds to wait.

    Returns:
        Status, content type, and body or error for the attempt.
    """
    session = build_external_fetch_session(cookie_file)
    try:
        resp = session.get(url, timeout=timeout, allow_redirects=True, stream=True)
        result: Dict[str, Any] = {
            "requestedUrl": url,
            "finalUrl": resp.url,
            "statusCode": resp.status_code,
            "contentType": resp.headers.get("content-type", ""),
        }
        resp.raise_for_status()
        lowered_ct = result["contentType"].lower()
        if "patron.library.wisc.edu/authn/splash" in resp.url:
            result["status"] = "auth-required"
            return result
        if "pdf" in lowered_ct or resp.url.lower().endswith(".pdf"):
            suffix = pathlib.Path(urllib.parse.urlparse(resp.url).path).suffix or ".pdf"
            with tempfile.NamedTemporaryFile(prefix="zot-remote-", suffix=suffix, delete=False) as tmp:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        tmp.write(chunk)
                temp_path = pathlib.Path(tmp.name)
            result["status"] = "pdf"
            result["tempPath"] = str(temp_path)
            result["filename"] = pathlib.Path(urllib.parse.urlparse(resp.url).path).name or temp_path.name
            return result
        text = resp.text[:max_text_chars]
        result["status"] = "html"
        result["text"] = text
        return result
    finally:
        session.close()
