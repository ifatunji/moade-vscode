"""Client wrapper for the NIH ODS API endpoints."""

from __future__ import annotations

import html
import logging
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urljoin, urlparse

from .exceptions import NIHParseError, NIHRangeError
from .http_client import BaseAPIClient, HTTPConfig

logger = logging.getLogger(__name__)

ODS_DEFAULT_BASE_URL = "https://ods.od.nih.gov"

# ODS fact-sheet *content* is available as XML/HTML per resource. There is no
# JSON catalog for the fact-sheet index — listing and chunk search scrape the
# print-friendly HTML at /api/index.aspx. (DSLD at api.ods.od.nih.gov is a
# separate product-label API, not this fact-sheet surface.)


@dataclass(frozen=True)
class FactSheetReference:
    title: str
    resource_name: str
    reading_level: str
    html_url: Optional[str]
    xml_url: Optional[str]


@dataclass(frozen=True)
class ChunkResult:
    title: str
    slug: str
    html_url: str
    preview_url: str


def _strip_tags(value: str) -> str:
    return re.sub(r"<[^>]*>", "", value)


def _normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


_FACTSHEET_LINK_PATTERN = re.compile(
    r"<li>(?P<title>.*?)&nbsp;&mdash;&nbsp;(?P<links>.*?)</li>",
    re.IGNORECASE | re.DOTALL,
)
_RESOURCE_HREF_PATTERN = re.compile(
    r'href="(?P<href>index\.aspx\?resourcename=[^"]+?)"',
    re.IGNORECASE,
)
_HIDDEN_INPUT_TAG_PATTERN = re.compile(
    r'<input\b[^>]*\btype=["\']hidden["\'][^>]*>',
    re.IGNORECASE,
)
_ATTR_NAME_PATTERN = re.compile(r'\bname=["\']([^"\']*)["\']', re.IGNORECASE)
_ATTR_VALUE_PATTERN = re.compile(r'\bvalue=["\']([^"\']*)["\']', re.IGNORECASE)
_CHUNK_RESULT_PATTERN = re.compile(
    r"<li>\s*<span[^>]*>(?P<title>.*?)</span>\s*&nbsp;&mdash;&nbsp;\s*"
    r'<a[^>]+href="(?P<html_href>index\.aspx\?resourcename=chunk&amp;chunk=[^"]+)"[^>]*>HTML</a>\s*'
    r"\|\s*"
    r'<a[^>]+href="(?P<preview_href>/cc/[^"]+)"',
    re.IGNORECASE | re.DOTALL,
)
_CHUNK_COUNT_PATTERN = re.compile(
    r"There were\s*(?:<strong>)?(?P<count>\d+)(?:</strong>)?\s+results found",
    re.IGNORECASE,
)


def parse_hidden_inputs(page: str) -> Dict[str, str]:
    """Extract ASP.NET hidden fields regardless of attribute order."""
    form_data: Dict[str, str] = {}
    for tag_match in _HIDDEN_INPUT_TAG_PATTERN.finditer(page):
        tag = tag_match.group(0)
        name_match = _ATTR_NAME_PATTERN.search(tag)
        if not name_match:
            continue
        value_match = _ATTR_VALUE_PATTERN.search(tag)
        name = html.unescape(name_match.group(1))
        value = html.unescape(value_match.group(1)) if value_match else ""
        form_data[name] = value
    return form_data


def parse_fact_sheet_index(page: str, *, base_url: str = ODS_DEFAULT_BASE_URL) -> List[FactSheetReference]:
    """Parse the ODS fact-sheet index HTML into structured references."""
    grouped: Dict[tuple, Dict[str, Optional[str]]] = {}
    matches = list(_FACTSHEET_LINK_PATTERN.finditer(page))
    if not matches:
        raise NIHParseError(
            "No fact sheets found in ODS index HTML; page structure may have changed."
        )

    for li_match in matches:
        try:
            links_block = li_match.group("links")
            href_matches = list(_RESOURCE_HREF_PATTERN.finditer(links_block))
            if not href_matches:
                continue

            title_raw = html.unescape(_strip_tags(li_match.group("title")))
            title = _normalize_whitespace(title_raw)
            for href_match in href_matches:
                href = html.unescape(href_match.group("href"))
                href_abs = urljoin(f"{base_url.rstrip('/')}/api/", href)
                params = parse_qs(urlparse(href_abs).query)
                resource_name = (params.get("resourcename") or [""])[0]
                if resource_name.lower() == "chunk":
                    continue
                reading_level = (params.get("readinglevel") or [""])[0]
                output_format = ((params.get("outputformat") or [""])[0]).upper()
                key = (title, resource_name, reading_level)
                if key not in grouped:
                    grouped[key] = {"html": None, "xml": None}
                if output_format == "HTML":
                    grouped[key]["html"] = href_abs
                elif output_format == "XML":
                    grouped[key]["xml"] = href_abs
        except (AttributeError, IndexError, KeyError) as e:
            logger.warning("Failed to parse fact sheet entry: %s", e)
            continue

    if not grouped:
        raise NIHParseError(
            "Parsed ODS index HTML but extracted zero fact sheet resources."
        )

    result: List[FactSheetReference] = []
    for (title, resource_name, reading_level), urls in sorted(grouped.items()):
        result.append(
            FactSheetReference(
                title=title,
                resource_name=resource_name,
                reading_level=reading_level,
                html_url=urls["html"],
                xml_url=urls["xml"],
            )
        )
    return result


def parse_chunk_search_page(
    page: str, *, base_url: str = ODS_DEFAULT_BASE_URL
) -> Tuple[int, List[ChunkResult]]:
    """Parse a chunk-search results page into (total, results)."""
    count_match = _CHUNK_COUNT_PATTERN.search(page)
    total = int(count_match.group("count")) if count_match else 0

    results: List[ChunkResult] = []
    for match in _CHUNK_RESULT_PATTERN.finditer(page):
        try:
            title = _normalize_whitespace(html.unescape(_strip_tags(match.group("title"))))
            html_href = html.unescape(match.group("html_href"))
            preview_href = html.unescape(match.group("preview_href"))
            html_url = urljoin(f"{base_url.rstrip('/')}/api/", html_href)
            preview_url = urljoin(base_url.rstrip("/") + "/", preview_href.lstrip("/"))
            query_params = parse_qs(urlparse(html_url).query)
            slug = (query_params.get("chunk") or [""])[0]
            if not slug:
                logger.warning("Failed to parse chunk slug from search result, skipping")
                continue
            results.append(
                ChunkResult(
                    title=title,
                    slug=slug,
                    html_url=html_url,
                    preview_url=preview_url,
                )
            )
        except (AttributeError, KeyError) as e:
            logger.warning("Failed to parse chunk search result: %s", e)
            continue

    if total > 0 and not results:
        raise NIHParseError(
            f"ODS chunk search reported {total} results but none could be parsed; "
            "HTML structure may have changed."
        )
    if total == 0 and results:
        total = len(results)
    return total, results


class ODSAPIClient(BaseAPIClient):
    """Python interface for ODS fact sheet and content chunk API endpoints."""

    def __init__(self, config: Optional[HTTPConfig] = None, base_url: str = ODS_DEFAULT_BASE_URL):
        config = config or HTTPConfig(min_interval_seconds=0.2)
        super().__init__(base_url=base_url, config=config)

    def get_fact_sheet(
        self,
        *,
        resource_name: str,
        reading_level: str = "Consumer",
        output_format: str = "XML",
    ) -> str:
        fmt = output_format.upper()
        if fmt not in {"HTML", "XML"}:
            raise NIHRangeError("output_format must be 'HTML' or 'XML'.")
        response = self.request(
            "GET",
            "/api/",
            params={
                "resourcename": resource_name,
                "readinglevel": reading_level,
                "outputformat": fmt,
            },
        )
        return response.text

    def get_fact_sheet_schema(self) -> str:
        return self.request("GET", "/api/factsheet.xsd").text

    def list_fact_sheets(self) -> List[FactSheetReference]:
        page = self.request("GET", "/api/index.aspx", params={"print": 1}).text
        return parse_fact_sheet_index(page, base_url=self.base_url)

    def search_chunks(self, keyword: str) -> Dict[str, Any]:
        keyword = keyword.strip()
        if not keyword:
            raise NIHRangeError("keyword must be non-empty.")

        page = self.request("GET", "/api/index.aspx", params={"print": 1}).text
        form_data = parse_hidden_inputs(page)
        if not form_data:
            raise NIHParseError(
                "No hidden form fields found on ODS index; cannot POST chunk search "
                "(HTML structure may have changed)."
            )

        form_data["ctl00$ctl00$cphMain$cphPageContent$txtChunk"] = keyword
        form_data["ctl00$ctl00$cphMain$cphPageContent$btnSearch"] = "Search"

        search_page = self.request(
            "POST",
            "/api/index.aspx?print=1",
            data=form_data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        ).text

        total, results = parse_chunk_search_page(search_page, base_url=self.base_url)
        return {
            "keyword": keyword,
            "total": total,
            "results": [asdict(result) for result in results],
        }

    def get_chunk(self, slug: str) -> str:
        slug = slug.strip()
        if not slug:
            raise NIHRangeError("slug must be non-empty.")
        response = self.request(
            "GET",
            "/api/",
            params={
                "resourcename": "chunk",
                "chunk": slug,
            },
        )
        return response.text
