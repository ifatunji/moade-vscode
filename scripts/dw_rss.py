#!/usr/bin/env python3
"""DW RSS feed client.

Official DW RSS overview:
https://corporate.dw.com/en/rss-feeds/a-68693346
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

try:
    from .exceptions import (
        DWRSSAPIError,
        DWRSSHTTPError,
        DWRSSParseError,
        DWRSSRateLimitError,
        DWRSSTimeoutError,
        DWRSSValidationError,
    )
except ImportError:
    from exceptions import (  # type: ignore
        DWRSSAPIError,
        DWRSSHTTPError,
        DWRSSParseError,
        DWRSSRateLimitError,
        DWRSSTimeoutError,
        DWRSSValidationError,
    )


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _clean_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = value.strip()
    return text or None


try:
    from shared_http import RateLimiter, build_retrying_session
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_http import RateLimiter, build_retrying_session


class DWRSSClient:
    """Client for Deutsche Welle RSS/Atom feeds."""

    FEED_CATALOG: Dict[str, Dict[str, Any]] = {
        "top_stories": {
            "title": "Top Stories",
            "category": "news",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-top",
                "rdf": "https://rss.dw.com/rdf/rss-en-top",
            },
        },
        "all_news": {
            "title": "All News",
            "category": "news",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-all",
                "rdf": "https://rss.dw.com/rdf/rss-en-all",
            },
        },
        "world": {
            "title": "World",
            "category": "news",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-world",
                "rdf": "https://rss.dw.com/rdf/rss-en-world",
            },
        },
        "germany": {
            "title": "Germany",
            "category": "news",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-ger",
                "rdf": "https://rss.dw.com/rdf/rss-en-ger",
            },
        },
        "europe": {
            "title": "Europe",
            "category": "news",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-eu",
                "rdf": "https://rss.dw.com/rdf/rss-en-eu",
            },
        },
        "business": {
            "title": "Business",
            "category": "business",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-bus",
                "rdf": "https://rss.dw.com/rdf/rss-en-bus",
            },
        },
        "science": {
            "title": "Science",
            "category": "science",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss_en_science",
                "xml": "https://rss.dw.com/xml/rss_en_science",
            },
        },
        "environment": {
            "title": "Environment",
            "category": "science",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss_en_environment",
                "xml": "https://rss.dw.com/xml/rss_en_environment",
            },
        },
        "culture_lifestyle": {
            "title": "Culture & Lifestyle",
            "category": "culture",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-cul",
                "rdf": "https://rss.dw.com/rdf/rss-en-cul",
            },
        },
        "sports": {
            "title": "Sports",
            "category": "sports",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-sports",
                "rdf": "https://rss.dw.com/rdf/rss-en-sports",
            },
        },
        "travel": {
            "title": "Travel",
            "category": "travel",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-visitgermany",
                "rdf": "https://rss.dw.com/rdf/rss-en-visitgermany",
            },
        },
        "asia": {
            "title": "Asia",
            "category": "region",
            "language": "en",
            "default_format": "atom",
            "urls": {
                "atom": "https://rss.dw.com/atom/rss-en-asia",
                "rdf": "https://rss.dw.com/rdf/rss-en-asia",
            },
        },
        "africa": {
            "title": "Africa",
            "category": "region",
            "language": "en",
            "default_format": "rdf",
            "urls": {
                "rdf": "https://rss.dw.com/rdf/rss-en-africa",
            },
        },
    }

    RETRY_STATUSES: Tuple[int, ...] = (429, 500, 502, 503, 504)

    def __init__(
        self,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        rate_limit_per_sec: float = 1.0,
        verbose: bool = False,
    ):
        if timeout <= 0:
            raise DWRSSValidationError("timeout must be > 0")
        if max_retries < 0:
            raise DWRSSValidationError("max_retries must be >= 0")
        if rate_limit_per_sec <= 0:
            raise DWRSSValidationError("rate_limit_per_sec must be > 0")

        self.timeout = timeout
        self.verbose = verbose
        self._rate_limiter = RateLimiter(1.0 / rate_limit_per_sec)

        self.session = build_retrying_session(
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            status_forcelist=self.RETRY_STATUSES,
            allowed_methods=["GET"],
            raise_on_status=False,
        )
        self.session.headers.update(
            {
                "Accept": "application/xml,text/xml,application/rss+xml,application/atom+xml;q=0.9,*/*;q=0.8",
                "User-Agent": "moade-dw-rss/0.1.0",
            }
        )

    def _log(self, message: str) -> None:
        if self.verbose:
            print(f"[DWRSS] {message}")

    @staticmethod
    def _validate_url(url: str) -> str:
        normalized = (url or "").strip()
        if not normalized:
            raise DWRSSValidationError("url is required")
        parsed = urlparse(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise DWRSSValidationError(f"Invalid URL: {url}")
        return normalized

    @staticmethod
    def _validate_limit(limit: int) -> int:
        try:
            normalized = int(limit)
        except (TypeError, ValueError) as exc:
            raise DWRSSValidationError("limit must be an integer") from exc
        if normalized < 1:
            raise DWRSSValidationError("limit must be >= 1")
        return normalized

    def list_feeds(self, feed_format: Optional[str] = None) -> List[Dict[str, Any]]:
        """List supported DW feeds with resolved URLs for a format."""

        selected_format = _clean_text(feed_format)
        if selected_format:
            selected_format = selected_format.lower()

        feeds: List[Dict[str, Any]] = []
        for key, spec in self.FEED_CATALOG.items():
            urls = dict(spec["urls"])
            available_formats = sorted(urls.keys())
            chosen_format = selected_format or spec["default_format"]

            if chosen_format not in urls:
                if selected_format:
                    continue
                # Fall back to first available format if default is unavailable.
                chosen_format = available_formats[0]

            feeds.append(
                {
                    "key": key,
                    "title": spec["title"],
                    "category": spec["category"],
                    "language": spec["language"],
                    "format": chosen_format,
                    "url": urls[chosen_format],
                    "available_formats": available_formats,
                    "urls": urls,
                }
            )
        return feeds

    def resolve_feed_url(self, key: str, feed_format: Optional[str] = None) -> Tuple[str, str]:
        normalized_key = (key or "").strip().lower()
        if not normalized_key:
            raise DWRSSValidationError("feed key is required")
        spec = self.FEED_CATALOG.get(normalized_key)
        if not spec:
            known = ", ".join(sorted(self.FEED_CATALOG.keys()))
            raise DWRSSValidationError(f"Unknown feed key '{key}'. Known keys: {known}")

        selected_format = (_clean_text(feed_format) or spec["default_format"]).lower()
        urls = spec["urls"]
        if selected_format not in urls:
            available = ", ".join(sorted(urls.keys()))
            raise DWRSSValidationError(
                f"Feed '{normalized_key}' does not support format '{selected_format}'. Available: {available}"
            )
        return urls[selected_format], selected_format

    def fetch_feed(self, url: str) -> str:
        """Fetch raw XML payload from a feed URL."""

        validated_url = self._validate_url(url)
        self._rate_limiter.wait()
        self._log(f"GET {validated_url}")

        try:
            response = self.session.get(validated_url, timeout=self.timeout)
        except requests.Timeout as exc:
            raise DWRSSTimeoutError(f"Request timed out for {validated_url}") from exc
        except requests.RequestException as exc:
            raise DWRSSAPIError(f"Request failed for {validated_url}: {exc}") from exc

        if response.status_code == 429:
            raise DWRSSRateLimitError("DW RSS rate limit exceeded (HTTP 429).")
        if response.status_code >= 400:
            raise DWRSSHTTPError(response.status_code, validated_url, response.text)

        return response.text

    def get_feed_by_key(
        self,
        key: str,
        feed_format: Optional[str] = None,
        limit: int = 20,
    ) -> Dict[str, Any]:
        """Fetch and parse a feed using a known catalog key."""

        validated_limit = self._validate_limit(limit)
        resolved_url, resolved_format = self.resolve_feed_url(key, feed_format)
        xml_data = self.fetch_feed(resolved_url)
        parsed = self.parse_feed(xml_data, source_url=resolved_url, limit=validated_limit)
        parsed["feed_key"] = key
        parsed["feed_format"] = resolved_format
        return parsed

    def get_feed_by_url(self, url: str, limit: int = 20) -> Dict[str, Any]:
        """Fetch and parse a feed using an arbitrary URL."""

        validated_limit = self._validate_limit(limit)
        validated_url = self._validate_url(url)
        xml_data = self.fetch_feed(validated_url)
        return self.parse_feed(xml_data, source_url=validated_url, limit=validated_limit)

    @staticmethod
    def _child_text(parent: ET.Element, child_name: str) -> Optional[str]:
        for child in parent:
            if _local_name(child.tag).lower() == child_name.lower():
                return _clean_text(child.text)
        return None

    @staticmethod
    def _children(parent: ET.Element, child_name: str) -> List[ET.Element]:
        return [child for child in parent if _local_name(child.tag).lower() == child_name.lower()]

    @classmethod
    def _atom_link(cls, node: ET.Element) -> Optional[str]:
        candidate = None
        for child in cls._children(node, "link"):
            href = _clean_text(child.attrib.get("href"))
            if not href:
                continue
            rel = _clean_text(child.attrib.get("rel")) or "alternate"
            if rel == "alternate":
                return href
            if rel == "self":
                candidate = href
        return candidate

    @classmethod
    def parse_entry(cls, raw_entry: ET.Element, feed_type: str) -> Dict[str, Any]:
        """Normalize a single feed entry node."""

        if feed_type == "atom":
            title = cls._child_text(raw_entry, "title")
            link = cls._atom_link(raw_entry)
            published = cls._child_text(raw_entry, "published") or cls._child_text(raw_entry, "updated")
            updated = cls._child_text(raw_entry, "updated")
            summary = cls._child_text(raw_entry, "summary")
            content = cls._child_text(raw_entry, "content")
            identifier = cls._child_text(raw_entry, "id") or link or title

            author_name = None
            author_nodes = cls._children(raw_entry, "author")
            if author_nodes:
                author_name = cls._child_text(author_nodes[0], "name")

            categories = []
            for category in cls._children(raw_entry, "category"):
                category_value = (
                    _clean_text(category.attrib.get("term"))
                    or _clean_text(category.attrib.get("label"))
                    or _clean_text(category.text)
                )
                if category_value:
                    categories.append(category_value)

            return {
                "id": identifier,
                "title": title,
                "link": link,
                "published": published,
                "updated": updated,
                "summary": summary,
                "content": content,
                "author": author_name,
                "categories": categories,
            }

        # RSS/RDF entry parsing.
        title = cls._child_text(raw_entry, "title")
        link = cls._child_text(raw_entry, "link")
        description = cls._child_text(raw_entry, "description")
        content = cls._child_text(raw_entry, "encoded")
        published = cls._child_text(raw_entry, "pubDate") or cls._child_text(raw_entry, "date")
        updated = cls._child_text(raw_entry, "date") or cls._child_text(raw_entry, "pubDate")
        author_name = cls._child_text(raw_entry, "creator") or cls._child_text(raw_entry, "author")
        guid = cls._child_text(raw_entry, "guid")

        if not guid:
            # rdf:about may be used as item identifier in RDF/RSS 1.0.
            guid = _clean_text(raw_entry.attrib.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"))
        identifier = guid or link or title

        categories = []
        for category_node in cls._children(raw_entry, "category"):
            category_value = _clean_text(category_node.text)
            if category_value:
                categories.append(category_value)

        return {
            "id": identifier,
            "title": title,
            "link": link,
            "published": published,
            "updated": updated,
            "summary": description,
            "content": content,
            "author": author_name,
            "categories": categories,
        }

    @classmethod
    def _parse_atom(cls, root: ET.Element) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        language = _clean_text(
            root.attrib.get("{http://www.w3.org/XML/1998/namespace}lang") or root.attrib.get("lang")
        )

        feed_info = {
            "feed_type": "atom",
            "title": cls._child_text(root, "title"),
            "subtitle": cls._child_text(root, "subtitle"),
            "link": cls._atom_link(root),
            "language": language,
            "updated": cls._child_text(root, "updated"),
        }

        entries = [cls.parse_entry(entry, "atom") for entry in cls._children(root, "entry")]
        return feed_info, entries

    @classmethod
    def _parse_rss2(cls, root: ET.Element) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        channel = next((child for child in root if _local_name(child.tag).lower() == "channel"), None)
        if channel is None:
            raise DWRSSParseError("Invalid RSS payload: missing <channel> element")

        feed_info = {
            "feed_type": "rss2",
            "title": cls._child_text(channel, "title"),
            "subtitle": cls._child_text(channel, "description"),
            "link": cls._child_text(channel, "link"),
            "language": cls._child_text(channel, "language"),
            "updated": cls._child_text(channel, "lastBuildDate") or cls._child_text(channel, "pubDate"),
        }

        entries = [cls.parse_entry(item, "rss") for item in cls._children(channel, "item")]
        return feed_info, entries

    @classmethod
    def _parse_rdf(cls, root: ET.Element) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        channel = next((child for child in root if _local_name(child.tag).lower() == "channel"), None)
        feed_info = {
            "feed_type": "rdf",
            "title": cls._child_text(channel, "title") if channel is not None else None,
            "subtitle": cls._child_text(channel, "description") if channel is not None else None,
            "link": cls._child_text(channel, "link") if channel is not None else None,
            "language": cls._child_text(channel, "language") if channel is not None else None,
            "updated": cls._child_text(channel, "date") if channel is not None else None,
        }

        entries = [cls.parse_entry(item, "rdf") for item in cls._children(root, "item")]
        return feed_info, entries

    def parse_feed(self, xml_data: str, source_url: Optional[str] = None, limit: int = 20) -> Dict[str, Any]:
        """Parse and normalize an Atom/RSS/RDF feed payload."""

        validated_limit = self._validate_limit(limit)
        if not isinstance(xml_data, str) or not xml_data.strip():
            raise DWRSSParseError("Feed payload is empty")

        try:
            root = ET.fromstring(xml_data)
        except ET.ParseError as exc:
            raise DWRSSParseError(f"Invalid XML feed payload: {exc}") from exc

        root_name = _local_name(root.tag).lower()
        if root_name == "feed":
            feed_info, entries = self._parse_atom(root)
        elif root_name == "rss":
            feed_info, entries = self._parse_rss2(root)
        elif root_name == "rdf":
            feed_info, entries = self._parse_rdf(root)
        else:
            raise DWRSSParseError(f"Unsupported feed root element: {root.tag}")

        limited_entries = entries[:validated_limit]
        if source_url:
            feed_info["source_url"] = source_url

        return {
            "feed": feed_info,
            "entries": limited_entries,
            "count": len(limited_entries),
            "total_entries": len(entries),
        }

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "DWRSSClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DW RSS feed client")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_list = subparsers.add_parser("list-feeds", help="List supported DW feed keys")
    p_list.add_argument("--format", dest="feed_format", default=None, help="Filter by format: atom|rdf|xml")

    p_by_key = subparsers.add_parser("by-key", help="Fetch and parse feed by known key")
    p_by_key.add_argument("key", help="Feed key, e.g. top_stories")
    p_by_key.add_argument("--format", dest="feed_format", default=None, help="atom|rdf|xml")
    p_by_key.add_argument("--limit", type=int, default=20)

    p_by_url = subparsers.add_parser("by-url", help="Fetch and parse feed by URL")
    p_by_url.add_argument("url")
    p_by_url.add_argument("--limit", type=int, default=20)

    p_fetch = subparsers.add_parser("fetch", help="Fetch raw XML by URL")
    p_fetch.add_argument("url")

    return parser


def main() -> int:
    args = _build_parser().parse_args()

    try:
        with DWRSSClient() as client:
            if args.command == "list-feeds":
                result = client.list_feeds(feed_format=args.feed_format)
            elif args.command == "by-key":
                result = client.get_feed_by_key(args.key, feed_format=args.feed_format, limit=args.limit)
            elif args.command == "by-url":
                result = client.get_feed_by_url(args.url, limit=args.limit)
            elif args.command == "fetch":
                result = {"url": args.url, "xml": client.fetch_feed(args.url)}
            else:
                raise DWRSSValidationError(f"Unknown command: {args.command}")

        print(json.dumps(result, indent=2, default=str))
        return 0
    except DWRSSAPIError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


try:
    from shared_pdf import attach_pdf_finder_api
except ImportError:  # pragma: no cover - direct script fallback
    import pathlib
    import sys as _sys

    _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    from shared_pdf import attach_pdf_finder_api


attach_pdf_finder_api(DWRSSClient, source_name="dw")


if __name__ == "__main__":
    raise SystemExit(main())
