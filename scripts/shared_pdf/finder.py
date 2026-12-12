"""Shared PDF discovery, resolution, and download helpers.

The helpers in this module intentionally avoid reusing authenticated API client
sessions. PDF discovery frequently touches third-party domains, and reusing a
client session could leak bearer tokens or API keys to unrelated hosts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import copy
import pathlib
import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import quote, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_TIMEOUT = 30.0
DEFAULT_USER_AGENT = "moade-pdf-finder/0.1.0"
DEFAULT_RETRY_STATUSES: Tuple[int, ...] = (429, 500, 502, 503, 504)

DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.IGNORECASE)
ISBN_PATTERN = re.compile(r"(?:97[89][\-\s]?)?\d[\d\-\s]{7,}\d[\dXx]?")
PMCID_PATTERN = re.compile(r"\bPMC\d+\b", re.IGNORECASE)
PMID_PATTERN = re.compile(r"\bPMID[:\s]*([0-9]{5,})\b", re.IGNORECASE)
YEAR_PATTERN = re.compile(r"\b(1[6-9]\d{2}|20\d{2}|21\d{2})\b")
URL_PATTERN = re.compile(r"https?://[^\s<>'\"()]+", re.IGNORECASE)
META_CONTENT_PATTERN = re.compile(
    r"<meta[^>]+(?:name|property)\s*=\s*['\"]([^'\"]+)['\"][^>]+content\s*=\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)
HREF_PATTERN = re.compile(r"""(?:href|src)\s*=\s*['"]([^'"]+)['"]""", re.IGNORECASE)
JSON_PDF_PATTERN = re.compile(r'"(?:pdfUrl|pdf_url|downloadUrl|download_url)"\s*:\s*"([^"]+)"', re.IGNORECASE)
WHITESPACE_PATTERN = re.compile(r"\s+")
SLUG_SANITIZE_PATTERN = re.compile(r"[^a-z0-9]+")
TITLE_STOPWORDS = {
    "and",
    "are",
    "for",
    "from",
    "how",
    "into",
    "our",
    "the",
    "their",
    "than",
    "that",
    "this",
    "what",
    "when",
    "where",
    "with",
}

TITLE_KEYS = {
    "title",
    "paper_title",
    "projecttitle",
    "project_title",
    "publication_title",
    "opportunity_title",
    "display_name",
    "name",
}
AUTHOR_KEYS = {
    "author",
    "authors",
    "creator",
    "creators",
    "pi_name",
    "principal_investigator",
    "pd_pi_name",
}
YEAR_KEYS = {
    "year",
    "publication_year",
    "published_year",
    "published_date",
    "publication_date",
    "date",
    "cover_date",
    "fiscal_year",
}
DOI_KEYS = {"doi", "doi_url"}
ISBN_KEYS = {"isbn", "isbn10", "isbn13", "isbn_10", "isbn_13"}
PMID_KEYS = {"pmid", "pubmed_id"}
PMCID_KEYS = {"pmcid", "pmc_id"}
URLISH_KEYS = {
    "url",
    "urls",
    "link",
    "links",
    "landing_page_url",
    "pdf_url",
    "download_link",
    "downloadlink",
    "preview_link",
    "previewlink",
    "info_link",
    "web_url",
    "html_url",
}


def _compact_whitespace(value: str) -> str:
    return WHITESPACE_PATTERN.sub(" ", value).strip()


def _slugify(value: str) -> str:
    cleaned = _compact_whitespace(value).lower()
    cleaned = SLUG_SANITIZE_PATTERN.sub("_", cleaned).strip("_")
    return cleaned or "untitled"


def _coerce_timeout(value: Any) -> float:
    if isinstance(value, tuple):
        parts = [float(part) for part in value if part is not None]
        return max(parts) if parts else DEFAULT_TIMEOUT
    try:
        return max(float(value), 0.1)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


def _dedupe_strings(values: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    unique: List[str] = []
    for value in values:
        normalized = value.strip()
        if not normalized:
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(normalized)
    return unique


def _looks_like_url(value: str) -> bool:
    return value.startswith("http://") or value.startswith("https://")


def _normalize_url(value: str, base_url: Optional[str] = None) -> Optional[str]:
    text = (value or "").strip()
    if not text:
        return None
    if text.startswith("//"):
        return f"https:{text}"
    if base_url and not _looks_like_url(text):
        return urljoin(base_url, text)
    return text if _looks_like_url(text) else None


def _looks_like_pdf_url(value: str) -> bool:
    parsed = urlparse(value)
    path = parsed.path.lower()
    query = parsed.query.lower()
    return path.endswith(".pdf") or ".pdf" in query or "/pdf" in path


def _normalize_doi(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    text = value.strip()
    text = re.sub(r"^doi:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text, flags=re.IGNORECASE)
    match = DOI_PATTERN.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,);]")


def _normalize_isbn(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = ISBN_PATTERN.search(value)
    if not match:
        return None
    digits = re.sub(r"[^0-9Xx]", "", match.group(0)).upper()
    return digits if len(digits) in {10, 13} else None


def _normalize_pmcid(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = PMCID_PATTERN.search(value)
    if not match:
        return None
    return match.group(0).upper()


def _normalize_pmid(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = PMID_PATTERN.search(value)
    if match:
        return match.group(1)
    digits = re.sub(r"\D", "", value)
    return digits if len(digits) >= 5 else None


def _extract_year(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, int):
        if 1600 <= value <= 2199:
            return value
        return None
    match = YEAR_PATTERN.search(str(value))
    return int(match.group(1)) if match else None


def _author_to_string(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text = _compact_whitespace(value)
        return text or None
    if isinstance(value, Mapping):
        for key in ("name", "display_name", "full_name", "fullName", "creator", "label"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return _compact_whitespace(text)
        given = value.get("given") or value.get("first_name") or value.get("firstName")
        family = value.get("family") or value.get("last_name") or value.get("lastName")
        combined = " ".join(part for part in [given, family] if isinstance(part, str) and part.strip())
        return _compact_whitespace(combined) if combined else None
    return _compact_whitespace(str(value))


def _normalize_authors(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"\s*(?:;|\band\b|&)\s*", value)
        authors = [_author_to_string(part) for part in parts]
        return [author for author in authors if author]
    if isinstance(value, Mapping):
        author = _author_to_string(value)
        return [author] if author else []
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        authors: List[str] = []
        for item in value:
            authors.extend(_normalize_authors(item))
        return _dedupe_strings(authors)
    author = _author_to_string(value)
    return [author] if author else []


def _iter_mapping_values_by_keys(data: Any, keys: set[str]) -> Iterable[Any]:
    if isinstance(data, Mapping):
        for key, value in data.items():
            normalized_key = str(key).lower()
            if normalized_key in keys:
                yield value
            yield from _iter_mapping_values_by_keys(value, keys)
    elif isinstance(data, Sequence) and not isinstance(data, (str, bytes, bytearray)):
        for item in data:
            yield from _iter_mapping_values_by_keys(item, keys)


def _collect_urls(data: Any) -> List[str]:
    urls: List[str] = []
    if isinstance(data, str):
        urls.extend(match.group(0).rstrip(".,);]") for match in URL_PATTERN.finditer(data))
    elif isinstance(data, Mapping):
        for key, value in data.items():
            normalized_key = str(key).lower()
            if normalized_key in URLISH_KEYS:
                if isinstance(value, str):
                    maybe_url = _normalize_url(value)
                    if maybe_url:
                        urls.append(maybe_url)
                elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
                    for item in value:
                        if isinstance(item, str):
                            maybe_url = _normalize_url(item)
                            if maybe_url:
                                urls.append(maybe_url)
            urls.extend(_collect_urls(value))
    elif isinstance(data, Sequence) and not isinstance(data, (str, bytes, bytearray)):
        for item in data:
            urls.extend(_collect_urls(item))
    return _dedupe_strings(urls)


def _extract_identifier_from_mapping(data: Any, keys: set[str], normalizer: Callable[[Optional[str]], Optional[str]]) -> Optional[str]:
    for value in _iter_mapping_values_by_keys(data, keys):
        if isinstance(value, str):
            normalized = normalizer(value)
            if normalized:
                return normalized
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            for item in value:
                normalized = normalizer(str(item))
                if normalized:
                    return normalized
    return None


def _extract_title_from_mapping(data: Any) -> Optional[str]:
    for value in _iter_mapping_values_by_keys(data, TITLE_KEYS):
        if isinstance(value, str):
            title = _compact_whitespace(value)
            if title:
                return title
    return None


def _extract_authors_from_mapping(data: Any) -> List[str]:
    for value in _iter_mapping_values_by_keys(data, AUTHOR_KEYS):
        authors = _normalize_authors(value)
        if authors:
            return authors
    return []


def _extract_year_from_mapping(data: Any) -> Optional[int]:
    for value in _iter_mapping_values_by_keys(data, YEAR_KEYS):
        year = _extract_year(value)
        if year:
            return year
    return None


def _extract_isbn_from_google_books(data: Mapping[str, Any]) -> Optional[str]:
    identifiers = data.get("industryIdentifiers")
    if not isinstance(identifiers, Sequence):
        return None
    for item in identifiers:
        if not isinstance(item, Mapping):
            continue
        candidate = item.get("identifier")
        normalized = _normalize_isbn(str(candidate)) if candidate is not None else None
        if normalized:
            return normalized
    return None


def _extract_pdf_links_from_html(html: str, base_url: str) -> List[str]:
    links: List[str] = []
    for name, content in META_CONTENT_PATTERN.findall(html):
        normalized_name = name.lower()
        if "pdf" not in normalized_name:
            continue
        maybe_url = _normalize_url(content, base_url=base_url)
        if maybe_url:
            links.append(maybe_url)
    for raw_url in HREF_PATTERN.findall(html):
        maybe_url = _normalize_url(raw_url, base_url=base_url)
        if maybe_url and _looks_like_pdf_url(maybe_url):
            links.append(maybe_url)
    for raw_url in JSON_PDF_PATTERN.findall(html):
        maybe_url = _normalize_url(raw_url.replace("\\/", "/"), base_url=base_url)
        if maybe_url:
            links.append(maybe_url)
    return _dedupe_strings(links)


def _tokenize_title(value: Optional[str]) -> set[str]:
    if not value:
        return set()
    return {
        token
        for token in SLUG_SANITIZE_PATTERN.sub(" ", value.lower()).split()
        if len(token) >= 3 and token not in TITLE_STOPWORDS
    }


def _title_similarity(a: Optional[str], b: Optional[str]) -> float:
    tokens_a = _tokenize_title(a)
    tokens_b = _tokenize_title(b)
    if not tokens_a or not tokens_b:
        return 0.0
    overlap = len(tokens_a & tokens_b)
    return overlap / max(len(tokens_a), len(tokens_b))


@dataclass
class PDFSearchRecord:
    """Normalized input metadata for PDF discovery."""

    title: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    year: Optional[int] = None
    doi: Optional[str] = None
    isbn: Optional[str] = None
    pmid: Optional[str] = None
    pmcid: Optional[str] = None
    query: Optional[str] = None
    direct_pdf_urls: List[str] = field(default_factory=list)
    landing_page_urls: List[str] = field(default_factory=list)
    source: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    def author_token(self) -> str:
        if not self.authors:
            return "unknown"
        surnames = [_slugify(author.split()[-1]) for author in self.authors if author.strip()]
        if not surnames:
            return "unknown"
        if len(surnames) == 1:
            return surnames[0]
        if len(surnames) == 2:
            return f"{surnames[0]}_and_{surnames[1]}"
        return f"{surnames[0]}_et_al"

    def default_filename(self) -> str:
        year = str(self.year) if self.year else "undated"
        title = _slugify(self.title or self.query or "untitled")
        return f"{self.author_token()}_{year}_{title}.pdf"

    def build_query(self) -> str:
        parts: List[str] = []
        if self.title:
            parts.append(self.title)
        if self.authors:
            parts.append(self.authors[0])
        if self.year:
            parts.append(str(self.year))
        if not parts and self.query:
            parts.append(self.query)
        return " ".join(parts).strip()


@dataclass
class PDFCandidate:
    """A discovered candidate URL that may resolve to a PDF."""

    source: str
    url: str
    kind: str = "pdf"
    score: float = 0.0
    reason: str = ""
    pdf_url: Optional[str] = None
    landing_page_url: Optional[str] = None
    content_type: Optional[str] = None
    status_code: Optional[int] = None
    verified: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def resolved_url(self) -> str:
        return self.pdf_url or self.url


@dataclass
class PDFResolution:
    """Result of a PDF discovery or download run."""

    record: PDFSearchRecord
    candidates: List[PDFCandidate]
    best_candidate: Optional[PDFCandidate] = None
    downloaded_path: Optional[str] = None
    errors: List[str] = field(default_factory=list)


SourceFilter = Optional[Union[Iterable[str], str]]


def _normalize_allowed_sources(allowed_sources: SourceFilter = None) -> Optional[frozenset[str]]:
    if allowed_sources is None:
        return None
    values = allowed_sources.split(",") if isinstance(allowed_sources, str) else allowed_sources
    normalized = frozenset(
        str(value).strip().lower()
        for value in values
        if str(value).strip()
    )
    return normalized or None


def _candidate_source_allowed(
    candidate: PDFCandidate,
    allowed_sources: Optional[frozenset[str]],
) -> bool:
    if not allowed_sources:
        return True
    return _source_name_allowed(candidate.source, allowed_sources)


def _source_name_allowed(source_name: str, allowed_sources: SourceFilter = None) -> bool:
    normalized = _normalize_allowed_sources(allowed_sources)
    if not normalized:
        return True
    source = str(source_name or "").lower()
    if not source:
        return False
    return any(source == allowed or source.startswith(f"{allowed}:") for allowed in normalized)


def _filter_candidates_by_source(
    candidates: Sequence[PDFCandidate],
    allowed_sources: Optional[frozenset[str]],
) -> List[PDFCandidate]:
    if not allowed_sources:
        return list(candidates)
    return [
        candidate for candidate in candidates
        if _candidate_source_allowed(candidate, allowed_sources)
    ]


def _resolution_source_allowed(resolution: PDFResolution, allowed_sources: SourceFilter = None) -> bool:
    normalized = _normalize_allowed_sources(allowed_sources)
    if not normalized:
        return True
    candidates: List[PDFCandidate] = []
    if resolution.best_candidate is not None:
        candidates.append(resolution.best_candidate)
    candidates.extend(resolution.candidates)
    return any(_candidate_source_allowed(candidate, normalized) for candidate in candidates)


def _missing_source_message(allowed_sources: Optional[frozenset[str]]) -> str:
    if not allowed_sources:
        return "No PDF candidates found."
    return f"No PDF candidates found for selected source(s): {sorted(allowed_sources)}."


class PDFFinder:
    """Find, resolve, and download candidate PDFs from normalized metadata."""

    def __init__(
        self,
        timeout: float = DEFAULT_TIMEOUT,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        max_retries: int = 2,
        retry_statuses: Sequence[int] = DEFAULT_RETRY_STATUSES,
    ) -> None:
        self.timeout = _coerce_timeout(timeout)
        self.session = requests.Session()
        adapter = HTTPAdapter(
            max_retries=Retry(
                total=max_retries,
                backoff_factor=0.5,
                status_forcelist=tuple(retry_statuses),
                allowed_methods=("HEAD", "GET"),
                raise_on_status=False,
                respect_retry_after_header=True,
            )
        )
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update({"User-Agent": user_agent, "Accept-Language": "en-US,en;q=0.8"})

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "PDFFinder":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def build_search_record(
        self,
        metadata: Any = None,
        *,
        title: Optional[str] = None,
        authors: Optional[Sequence[str]] = None,
        year: Optional[int] = None,
        doi: Optional[str] = None,
        isbn: Optional[str] = None,
        pmid: Optional[str] = None,
        pmcid: Optional[str] = None,
        url: Optional[str] = None,
        urls: Optional[Sequence[str]] = None,
        query: Optional[str] = None,
        source: Optional[str] = None,
    ) -> PDFSearchRecord:
        """Normalize arbitrary metadata into a PDFSearchRecord."""

        if isinstance(metadata, PDFSearchRecord):
            record = copy.deepcopy(metadata)
        else:
            extracted: Dict[str, Any] = {
                "title": None,
                "authors": [],
                "year": None,
                "doi": None,
                "isbn": None,
                "pmid": None,
                "pmcid": None,
                "query": None,
                "direct_pdf_urls": [],
                "landing_page_urls": [],
                "source": source,
                "raw": metadata if isinstance(metadata, Mapping) else {},
            }
            if isinstance(metadata, Mapping):
                extracted["title"] = _extract_title_from_mapping(metadata)
                extracted["authors"] = _extract_authors_from_mapping(metadata)
                extracted["year"] = _extract_year_from_mapping(metadata)
                extracted["doi"] = _extract_identifier_from_mapping(metadata, DOI_KEYS, _normalize_doi)
                extracted["isbn"] = _extract_identifier_from_mapping(metadata, ISBN_KEYS, _normalize_isbn)
                if not extracted["isbn"]:
                    volume_info = metadata.get("volumeInfo")
                    if isinstance(volume_info, Mapping):
                        extracted["isbn"] = _extract_isbn_from_google_books(volume_info)
                extracted["pmid"] = _extract_identifier_from_mapping(metadata, PMID_KEYS, _normalize_pmid)
                extracted["pmcid"] = _extract_identifier_from_mapping(metadata, PMCID_KEYS, _normalize_pmcid)
                urls_from_metadata = _collect_urls(metadata)
                extracted["direct_pdf_urls"] = [candidate for candidate in urls_from_metadata if _looks_like_pdf_url(candidate)]
                extracted["landing_page_urls"] = [candidate for candidate in urls_from_metadata if candidate not in extracted["direct_pdf_urls"]]
            elif isinstance(metadata, str):
                value = metadata.strip()
                extracted["query"] = value or None
                normalized_url = _normalize_url(value)
                if normalized_url:
                    if _looks_like_pdf_url(normalized_url):
                        extracted["direct_pdf_urls"] = [normalized_url]
                    else:
                        extracted["landing_page_urls"] = [normalized_url]
                else:
                    extracted["doi"] = _normalize_doi(value)
                    extracted["isbn"] = _normalize_isbn(value)
                    extracted["pmcid"] = _normalize_pmcid(value)
                    extracted["pmid"] = _normalize_pmid(value)
                    if not any([extracted["doi"], extracted["isbn"], extracted["pmcid"], extracted["pmid"]]):
                        extracted["title"] = value or None
            else:
                extracted["query"] = str(metadata).strip() if metadata is not None else None

            record = PDFSearchRecord(
                title=extracted["title"],
                authors=list(extracted["authors"]),
                year=extracted["year"],
                doi=extracted["doi"],
                isbn=extracted["isbn"],
                pmid=extracted["pmid"],
                pmcid=extracted["pmcid"],
                query=extracted["query"],
                direct_pdf_urls=list(extracted["direct_pdf_urls"]),
                landing_page_urls=list(extracted["landing_page_urls"]),
                source=extracted["source"],
                raw=dict(extracted["raw"]) if isinstance(extracted["raw"], Mapping) else {},
            )

        if title:
            record.title = _compact_whitespace(title)
        if authors is not None:
            record.authors = _normalize_authors(list(authors))
        if year is not None:
            record.year = _extract_year(year)
        if doi:
            record.doi = _normalize_doi(doi)
        if isbn:
            record.isbn = _normalize_isbn(isbn)
        if pmid:
            record.pmid = _normalize_pmid(pmid)
        if pmcid:
            record.pmcid = _normalize_pmcid(pmcid)
        if query:
            record.query = _compact_whitespace(query)
        if source:
            record.source = source

        explicit_urls = list(urls or [])
        if url:
            explicit_urls.append(url)
        for explicit in explicit_urls:
            normalized = _normalize_url(explicit)
            if not normalized:
                continue
            if _looks_like_pdf_url(normalized):
                record.direct_pdf_urls.append(normalized)
            else:
                record.landing_page_urls.append(normalized)

        record.direct_pdf_urls = _dedupe_strings(record.direct_pdf_urls)
        record.landing_page_urls = _dedupe_strings(record.landing_page_urls)
        if not record.query:
            record.query = record.build_query() or None
        return record

    def find_pdf_candidates(
        self,
        metadata: Any = None,
        *,
        max_candidates: int = 20,
        allowed_sources: SourceFilter = None,
        **kwargs: Any,
    ) -> List[PDFCandidate]:
        """Return ranked candidate URLs that may lead to a PDF."""

        record = self.build_search_record(metadata, **kwargs)
        return self._find_pdf_candidates_for_record(
            record,
            max_candidates=max_candidates,
            allowed_sources=allowed_sources,
        )

    def find_pdf(
        self,
        metadata: Any = None,
        *,
        max_candidates: int = 20,
        allowed_sources: SourceFilter = None,
        **kwargs: Any,
    ) -> PDFResolution:
        """Resolve the best candidate PDF from metadata and related URLs."""

        record = self.build_search_record(metadata, **kwargs)
        return self._find_pdf_for_record(
            record,
            max_candidates=max_candidates,
            allowed_sources=allowed_sources,
        )

    def download_pdf(
        self,
        metadata: Any = None,
        *,
        dest_path: Optional[str] = None,
        filename: Optional[str] = None,
        overwrite: bool = False,
        max_candidates: int = 20,
        allowed_sources: SourceFilter = None,
        **kwargs: Any,
    ) -> PDFResolution:
        """Find and download the best matching PDF."""

        record = self.build_search_record(metadata, **kwargs)
        return self._download_pdf_for_record(
            record,
            dest_path=dest_path,
            filename=filename,
            overwrite=overwrite,
            max_candidates=max_candidates,
            allowed_sources=allowed_sources,
        )

    def _find_pdf_candidates_for_record(
        self,
        record: PDFSearchRecord,
        *,
        max_candidates: int = 20,
        extra_candidates: Optional[Sequence[PDFCandidate]] = None,
        allowed_sources: SourceFilter = None,
    ) -> List[PDFCandidate]:
        normalized_sources = _normalize_allowed_sources(allowed_sources)
        candidates = self._gather_candidates(record)
        if extra_candidates:
            candidates = self._unique_candidates(list(candidates) + list(extra_candidates))
            candidates.sort(key=lambda item: item.score, reverse=True)
        candidates = _filter_candidates_by_source(candidates, normalized_sources)
        return candidates[:max_candidates]

    def _find_pdf_for_record(
        self,
        record: PDFSearchRecord,
        *,
        max_candidates: int = 20,
        extra_candidates: Optional[Sequence[PDFCandidate]] = None,
        allowed_sources: SourceFilter = None,
    ) -> PDFResolution:
        normalized_sources = _normalize_allowed_sources(allowed_sources)
        seed_candidates = self._find_pdf_candidates_for_record(
            record,
            max_candidates=max_candidates,
            extra_candidates=extra_candidates,
            allowed_sources=normalized_sources,
        )
        resolved: List[PDFCandidate] = []
        for candidate in seed_candidates:
            resolved_candidate = self._resolve_candidate(candidate)
            if resolved_candidate:
                resolved.append(resolved_candidate)
        resolved = self._unique_candidates(resolved)
        resolved.sort(key=lambda item: item.score, reverse=True)
        return PDFResolution(
            record=record,
            candidates=resolved or seed_candidates,
            best_candidate=(resolved or seed_candidates or [None])[0],
            errors=[] if seed_candidates else [_missing_source_message(normalized_sources)],
        )

    def _download_pdf_for_record(
        self,
        record: PDFSearchRecord,
        *,
        dest_path: Optional[str],
        filename: Optional[str],
        overwrite: bool,
        max_candidates: int = 20,
        extra_candidates: Optional[Sequence[PDFCandidate]] = None,
        allowed_sources: SourceFilter = None,
    ) -> PDFResolution:
        normalized_sources = _normalize_allowed_sources(allowed_sources)
        resolution = self._find_pdf_for_record(
            record,
            max_candidates=max_candidates,
            extra_candidates=extra_candidates,
            allowed_sources=normalized_sources,
        )
        if not resolution.candidates:
            if not resolution.errors:
                resolution.errors.append(_missing_source_message(normalized_sources))
            return resolution

        errors: List[str] = []
        for candidate in resolution.candidates:
            try:
                output_path = self._download_candidate(
                    record=resolution.record,
                    candidate=candidate,
                    dest_path=dest_path,
                    filename=filename,
                    overwrite=overwrite,
                )
                resolution.best_candidate = candidate
                resolution.downloaded_path = str(output_path)
                resolution.errors.extend(errors)
                return resolution
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{candidate.resolved_url()}: {exc}")

        resolution.errors.extend(errors)
        return resolution

    def _gather_candidates(self, record: PDFSearchRecord) -> List[PDFCandidate]:
        candidates: List[PDFCandidate] = []

        for pdf_url in record.direct_pdf_urls:
            candidates.append(
                PDFCandidate(
                    source=record.source or "metadata",
                    url=pdf_url,
                    kind="pdf",
                    score=100.0,
                    reason="Direct PDF URL found in supplied metadata.",
                    pdf_url=pdf_url,
                    verified=True,
                )
            )

        for landing_url in record.landing_page_urls:
            candidates.append(
                PDFCandidate(
                    source=record.source or "metadata",
                    url=landing_url,
                    kind="landing",
                    score=76.0,
                    reason="Landing page URL found in supplied metadata.",
                    landing_page_url=landing_url,
                )
            )

        if record.doi:
            doi_url = f"https://doi.org/{record.doi}"
            candidates.append(
                PDFCandidate(
                    source="doi",
                    url=doi_url,
                    kind="landing",
                    score=82.0,
                    reason="DOI landing page candidate.",
                    landing_page_url=doi_url,
                )
            )
            candidates.extend(self._openalex_candidates(record))

        elif record.title or record.query:
            candidates.extend(self._openalex_candidates(record))

        if record.pmcid:
            pmc_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{record.pmcid}/pdf/"
            candidates.append(
                PDFCandidate(
                    source="pmc",
                    url=pmc_url,
                    kind="pdf",
                    score=98.0,
                    reason="PMC PDF URL derived from PMCID.",
                    pdf_url=pmc_url,
                )
            )
            article_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{record.pmcid}/"
            candidates.append(
                PDFCandidate(
                    source="pmc",
                    url=article_url,
                    kind="landing",
                    score=90.0,
                    reason="PMC article landing page derived from PMCID.",
                    landing_page_url=article_url,
                )
            )

        if record.isbn or record.title:
            candidates.extend(self._internet_archive_candidates(record))

        candidates = self._unique_candidates(candidates)
        candidates.sort(key=lambda item: item.score, reverse=True)
        return candidates

    def _openalex_candidates(self, record: PDFSearchRecord) -> List[PDFCandidate]:
        candidates: List[PDFCandidate] = []
        response: Optional[Mapping[str, Any]] = None
        try:
            if record.doi:
                response = self._get_json(f"https://api.openalex.org/works/{quote(f'https://doi.org/{record.doi}', safe='')}")
            elif record.title:
                response = self._get_json(
                    "https://api.openalex.org/works",
                    params={"search": record.query, "per-page": 5},
                )
        except requests.RequestException:
            response = None

        works: List[Mapping[str, Any]] = []
        if isinstance(response, Mapping) and isinstance(response.get("results"), Sequence):
            works = [work for work in response["results"] if isinstance(work, Mapping)]
        elif isinstance(response, Mapping):
            works = [response]

        for work in works[:5]:
            work_title = str(work.get("title") or "")
            similarity = _title_similarity(record.title or record.query, work_title)
            if record.title and similarity < 0.45:
                continue
            base_score = 86.0 + (similarity * 8.0)
            candidates.extend(self._openalex_location_candidates(work, base_score))
        return candidates

    def _openalex_location_candidates(self, work: Mapping[str, Any], base_score: float) -> List[PDFCandidate]:
        candidates: List[PDFCandidate] = []
        locations: List[Mapping[str, Any]] = []
        for key in ("best_oa_location", "primary_location"):
            value = work.get(key)
            if isinstance(value, Mapping):
                locations.append(value)
        extra_locations = work.get("locations")
        if isinstance(extra_locations, Sequence):
            locations.extend(location for location in extra_locations if isinstance(location, Mapping))

        title = str(work.get("title") or "")
        for location in locations:
            source_name = "openalex"
            source_info = location.get("source")
            if isinstance(source_info, Mapping):
                display_name = source_info.get("display_name")
                if isinstance(display_name, str) and display_name.strip():
                    source_name = f"openalex:{display_name.strip()}"

            pdf_url = location.get("pdf_url")
            landing_url = location.get("landing_page_url") or location.get("landingPageUrl")
            if isinstance(pdf_url, str) and pdf_url.strip():
                candidates.append(
                    PDFCandidate(
                        source=source_name,
                        url=pdf_url.strip(),
                        kind="pdf",
                        score=base_score + 8.0,
                        reason=f"OpenAlex open-access PDF for {title or 'matched work'}.",
                        pdf_url=pdf_url.strip(),
                        verified=True,
                    )
                )
            if isinstance(landing_url, str) and landing_url.strip():
                candidates.append(
                    PDFCandidate(
                        source=source_name,
                        url=landing_url.strip(),
                        kind="landing",
                        score=base_score,
                        reason=f"OpenAlex landing page for {title or 'matched work'}.",
                        landing_page_url=landing_url.strip(),
                    )
                )
        return candidates

    def _internet_archive_candidates(self, record: PDFSearchRecord) -> List[PDFCandidate]:
        candidates: List[PDFCandidate] = []
        query_parts = ["mediatype:texts", 'format:(PDF OR "Additional Text PDF")']
        if record.isbn:
            query_parts.append(f'isbn:{record.isbn}')
        elif record.title:
            query_parts.append(f'title:("{record.title}")')
            if record.authors:
                query_parts.append(f'creator:("{record.authors[0]}")')
        query = " AND ".join(query_parts)
        params = [
            ("q", query),
            ("fl[]", "identifier"),
            ("fl[]", "title"),
            ("fl[]", "creator"),
            ("fl[]", "year"),
            ("rows", "3"),
            ("page", "1"),
            ("output", "json"),
        ]
        try:
            payload = self._get_json("https://archive.org/advancedsearch.php", params=params)
        except requests.RequestException:
            return candidates

        response = payload.get("response") if isinstance(payload, Mapping) else None
        docs = response.get("docs") if isinstance(response, Mapping) else None
        if not isinstance(docs, Sequence):
            return candidates

        for doc in docs[:3]:
            if not isinstance(doc, Mapping):
                continue
            identifier = doc.get("identifier")
            if not isinstance(identifier, str) or not identifier.strip():
                continue
            try:
                metadata = self._get_json(f"https://archive.org/metadata/{identifier.strip()}")
            except requests.RequestException:
                continue
            files = metadata.get("files") if isinstance(metadata, Mapping) else None
            if not isinstance(files, Sequence):
                continue
            for file_entry in files:
                if not isinstance(file_entry, Mapping):
                    continue
                name = file_entry.get("name")
                if not isinstance(name, str) or not name.lower().endswith(".pdf"):
                    continue
                score = 84.0
                lower_name = name.lower()
                if "djvu" in lower_name or "abbyy" in lower_name:
                    score -= 8.0
                elif "_text.pdf" in lower_name:
                    score -= 4.0
                pdf_url = f"https://archive.org/download/{identifier.strip()}/{quote(name)}"
                candidates.append(
                    PDFCandidate(
                        source="internet_archive",
                        url=pdf_url,
                        kind="pdf",
                        score=score,
                        reason=f"Internet Archive PDF from item {identifier.strip()}.",
                        pdf_url=pdf_url,
                        verified=True,
                        metadata={"identifier": identifier.strip(), "filename": name},
                    )
                )
        return candidates

    def _resolve_candidate(self, candidate: PDFCandidate) -> Optional[PDFCandidate]:
        if candidate.kind == "pdf":
            return self._verify_pdf_candidate(candidate)
        return self._resolve_landing_candidate(candidate)

    def _verify_pdf_candidate(self, candidate: PDFCandidate) -> Optional[PDFCandidate]:
        if candidate.verified and candidate.pdf_url:
            return candidate
        url = candidate.resolved_url()
        try:
            response = self.session.head(url, allow_redirects=True, timeout=self.timeout)
            content_type = response.headers.get("Content-Type", "")
            if response.status_code < 400 and (
                "application/pdf" in content_type.lower() or _looks_like_pdf_url(response.url)
            ):
                candidate.pdf_url = response.url
                candidate.content_type = content_type
                candidate.status_code = response.status_code
                candidate.verified = True
                candidate.score += 2.0
                return candidate
        except requests.RequestException:
            pass

        if _looks_like_pdf_url(url):
            candidate.pdf_url = url
            candidate.verified = True
            return candidate
        return None

    def _resolve_landing_candidate(self, candidate: PDFCandidate) -> Optional[PDFCandidate]:
        try:
            response = self.session.get(candidate.url, allow_redirects=True, timeout=self.timeout)
        except requests.RequestException:
            return None
        if response.status_code >= 400:
            return None

        content_type = response.headers.get("Content-Type", "")
        final_url = response.url
        if "application/pdf" in content_type.lower() or _looks_like_pdf_url(final_url):
            return PDFCandidate(
                source=candidate.source,
                url=final_url,
                kind="pdf",
                score=candidate.score + 10.0,
                reason=candidate.reason or "Landing page redirected directly to a PDF.",
                pdf_url=final_url,
                landing_page_url=candidate.landing_page_url or candidate.url,
                content_type=content_type,
                status_code=response.status_code,
                verified=True,
                metadata=dict(candidate.metadata),
            )

        pdf_links = _extract_pdf_links_from_html(response.text, base_url=final_url)
        if not pdf_links:
            return None

        first_pdf = pdf_links[0]
        return PDFCandidate(
            source=candidate.source,
            url=first_pdf,
            kind="pdf",
            score=candidate.score + 12.0,
            reason="Resolved landing page to a direct PDF link.",
            pdf_url=first_pdf,
            landing_page_url=candidate.landing_page_url or final_url,
            verified=True,
            metadata=dict(candidate.metadata),
        )

    def _download_candidate(
        self,
        *,
        record: PDFSearchRecord,
        candidate: PDFCandidate,
        dest_path: Optional[str],
        filename: Optional[str],
        overwrite: bool,
    ) -> pathlib.Path:
        target_dir: pathlib.Path
        target_path: pathlib.Path

        if dest_path:
            raw_path = pathlib.Path(dest_path).expanduser()
            if raw_path.suffix.lower() == ".pdf":
                target_path = raw_path
            else:
                target_dir = raw_path
                target_dir.mkdir(parents=True, exist_ok=True)
                target_path = target_dir / (filename or record.default_filename())
        else:
            target_dir = pathlib.Path.cwd()
            target_path = target_dir / (filename or record.default_filename())

        if target_path.suffix.lower() != ".pdf":
            target_path = target_path.with_suffix(".pdf")

        if target_path.exists() and not overwrite:
            raise FileExistsError(f"Destination already exists: {target_path}")

        response = self.session.get(candidate.resolved_url(), allow_redirects=True, timeout=self.timeout, stream=True)
        response.raise_for_status()

        content_type = response.headers.get("Content-Type", "")
        if "pdf" not in content_type.lower() and not _looks_like_pdf_url(response.url):
            response.close()
            raise ValueError(f"URL did not return a PDF: {candidate.resolved_url()}")

        first_chunk: Optional[bytes] = None
        with target_path.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                if first_chunk is None:
                    first_chunk = chunk
                handle.write(chunk)

        response.close()
        if first_chunk is None or not first_chunk.lstrip().startswith(b"%PDF"):
            if target_path.exists():
                target_path.unlink()
            raise ValueError(f"Downloaded file does not look like a PDF: {candidate.resolved_url()}")
        return target_path

    def _get_json(self, url: str, params: Optional[Any] = None) -> Dict[str, Any]:
        response = self.session.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping):
            raise ValueError(f"Expected JSON object from {url}")
        return dict(payload)

    @staticmethod
    def _unique_candidates(candidates: Sequence[PDFCandidate]) -> List[PDFCandidate]:
        seen: Dict[str, PDFCandidate] = {}
        for candidate in candidates:
            key = candidate.resolved_url().strip()
            existing = seen.get(key)
            if existing is None or candidate.score > existing.score:
                seen[key] = candidate
        return list(seen.values())


def attach_pdf_finder_api(
    client_cls: type[Any],
    *,
    source_name: Optional[str] = None,
    timeout_getter: Optional[Callable[[Any], Any]] = None,
    strategy_factory: Optional[Callable[[Any], Any]] = None,
    strategy_recoverable_exceptions: Tuple[type[BaseException], ...] = (),
) -> type[Any]:
    """Attach the shared PDF finder contract to an API client class.

    Pass ``strategy_factory`` to plug a ``CitationResolverStrategy`` into the
    contract. The factory receives the client instance and returns a fresh
    strategy. When omitted, behavior is identical to passing only the
    generic finder. ``strategy_recoverable_exceptions`` lists exception
    types raised by the strategy that should be silently treated as
    "defer to generic" instead of bubbling up to the caller.
    """

    resolved_source_name = source_name or client_cls.__name__
    recoverable: Tuple[type[BaseException], ...] = tuple(strategy_recoverable_exceptions)

    def _make_finder(self: Any) -> PDFFinder:
        timeout_value = timeout_getter(self) if timeout_getter else getattr(self, "timeout", DEFAULT_TIMEOUT)
        return PDFFinder(timeout=_coerce_timeout(timeout_value), user_agent=f"{resolved_source_name}/pdf-finder")

    def _make_strategy(self: Any) -> Optional[Any]:
        return strategy_factory(self) if strategy_factory is not None else None

    def _safe_call(strategy: Any, name: str, *args: Any, **kwargs: Any) -> Any:
        method = getattr(strategy, name, None)
        if method is None:
            return None
        try:
            return method(*args, **kwargs)
        except recoverable:
            return None

    def build_pdf_search_record(self: Any, metadata: Any = None, **kwargs: Any) -> PDFSearchRecord:
        kwargs.setdefault("source", resolved_source_name)
        with _make_finder(self) as finder:
            return finder.build_search_record(metadata, **kwargs)

    def find_pdf_candidates(
        self: Any,
        metadata: Any = None,
        *,
        max_candidates: int = 20,
        allowed_sources: SourceFilter = None,
        **kwargs: Any,
    ) -> List[PDFCandidate]:
        kwargs.setdefault("source", resolved_source_name)
        with _make_finder(self) as finder:
            record = finder.build_search_record(metadata, **kwargs)
            extras: List[PDFCandidate] = []
            strategy = _make_strategy(self)
            if strategy is not None and _source_name_allowed(resolved_source_name, allowed_sources):
                contributed = _safe_call(strategy, "find_pdf_candidates", record, timeout=finder.timeout) or []
                extras = list(contributed)
            return finder._find_pdf_candidates_for_record(
                record,
                max_candidates=max_candidates,
                extra_candidates=extras or None,
                allowed_sources=allowed_sources,
            )

    def find_pdf(
        self: Any,
        metadata: Any = None,
        *,
        max_candidates: int = 20,
        allowed_sources: SourceFilter = None,
        **kwargs: Any,
    ) -> PDFResolution:
        kwargs.setdefault("source", resolved_source_name)
        with _make_finder(self) as finder:
            record = finder.build_search_record(metadata, **kwargs)
            strategy = _make_strategy(self)
            if strategy is not None and _source_name_allowed(resolved_source_name, allowed_sources):
                resolution = _safe_call(strategy, "find_pdf", record, timeout=finder.timeout)
                if resolution is not None and _resolution_source_allowed(resolution, allowed_sources):
                    return resolution
                contributed = _safe_call(strategy, "find_pdf_candidates", record, timeout=finder.timeout) or []
                return finder._find_pdf_for_record(
                    record,
                    max_candidates=max_candidates,
                    extra_candidates=list(contributed) or None,
                    allowed_sources=allowed_sources,
                )
            return finder._find_pdf_for_record(
                record,
                max_candidates=max_candidates,
                allowed_sources=allowed_sources,
            )

    def download_pdf(
        self: Any,
        metadata: Any = None,
        *,
        dest_path: Optional[str] = None,
        filename: Optional[str] = None,
        overwrite: bool = False,
        max_candidates: int = 20,
        allowed_sources: SourceFilter = None,
        **kwargs: Any,
    ) -> PDFResolution:
        kwargs.setdefault("source", resolved_source_name)
        with _make_finder(self) as finder:
            record = finder.build_search_record(metadata, **kwargs)
            strategy = _make_strategy(self)
            if strategy is not None and _source_name_allowed(resolved_source_name, allowed_sources):
                resolution = _safe_call(
                    strategy,
                    "download_pdf",
                    record,
                    dest_path=dest_path,
                    filename=filename,
                    overwrite=overwrite,
                    timeout=finder.timeout,
                )
                if resolution is not None and _resolution_source_allowed(resolution, allowed_sources):
                    return resolution
                contributed = _safe_call(strategy, "find_pdf_candidates", record, timeout=finder.timeout) or []
                return finder._download_pdf_for_record(
                    record,
                    dest_path=dest_path,
                    filename=filename,
                    overwrite=overwrite,
                    max_candidates=max_candidates,
                    extra_candidates=list(contributed) or None,
                    allowed_sources=allowed_sources,
                )
            return finder._download_pdf_for_record(
                record,
                dest_path=dest_path,
                filename=filename,
                overwrite=overwrite,
                max_candidates=max_candidates,
                allowed_sources=allowed_sources,
            )

    setattr(client_cls, "build_pdf_search_record", build_pdf_search_record)
    setattr(client_cls, "find_pdf_candidates", find_pdf_candidates)
    setattr(client_cls, "find_pdf", find_pdf)
    setattr(client_cls, "download_pdf", download_pdf)
    setattr(client_cls, "_make_pdf_finder", _make_finder)
    return client_cls
