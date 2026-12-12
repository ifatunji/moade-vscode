"""Typed models and normalization for Inciteful API payloads."""

from __future__ import annotations

import ast
import json
import math
from collections.abc import Iterable, Iterator, Mapping, MutableMapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

# Live server page sizes (verified 2026-08 against api.inciteful.xyz).
GRAPH_PAGE_SIZE = 50
BULK_ID_CAP = 50
EXPORT_ID_CAP = 50
SEARCH_PAGE_SIZE = 10

HOSTS: dict[str, str] = {
    "academic": "https://api.inciteful.xyz",
    "openalex": "https://graph.incitefulmed.com/openalex",
    "medical": "https://graph.incitefulmed.com",
}


@dataclass(slots=True)
class Author:
    author_id: Optional[str] = None
    name: str = ""
    sequence: Optional[int] = None
    position: Optional[str] = None
    institution: Optional[Any] = None
    affiliation: Optional[str] = None
    affiliation_id: Optional[str] = None
    ror: Optional[str] = None
    paper_id: Optional[str] = None
    published_year: Optional[int] = None
    partial_page_rank: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass(slots=True)
class Paper:
    """Normalized full or condensed paper record."""

    id: str = ""
    paper_id: str = ""
    doi: Optional[str] = None
    title: str = ""
    journal: Optional[str] = None
    published_year: Optional[int] = None
    authors: list[Author] = field(default_factory=list)
    num_citing: Optional[int] = None
    num_cited_by: Optional[int] = None
    citing: list[str] = field(default_factory=list)
    cited_by: list[str] = field(default_factory=list)
    pdf_urls: list[str] = field(default_factory=list)
    fields_of_study: list[Any] = field(default_factory=list)
    sources: list[Any] = field(default_factory=list)
    # Graph-only metrics (present on /query rows).
    distance: Optional[int] = None
    page_rank: Optional[float] = None
    adamic_adar: Optional[float] = None
    cocite: Optional[float] = None
    num_authors: Optional[int] = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["authors"] = [a if isinstance(a, dict) else a.to_dict() for a in self.authors]
        d.pop("raw", None)
        # Keep both id aliases populated for downstream consumers.
        pid = self.paper_id or self.id or self.doi or ""
        d["id"] = self.id or pid
        d["paper_id"] = pid
        return d


@dataclass(slots=True)
class SearchHit:
    id: str = ""
    doi: Optional[str] = None
    title: str = ""
    journal: Optional[str] = None
    published_year: Optional[int] = None
    author: Optional[str] = None
    authors: list[Author] = field(default_factory=list)
    num_citing: Optional[int] = None
    num_cited_by: Optional[int] = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["authors"] = [a if isinstance(a, dict) else a.to_dict() for a in self.authors]
        d.pop("raw", None)
        return d


@dataclass(slots=True)
class ConnectorResult:
    papers: list[Paper] = field(default_factory=list)
    paths: list[Any] = field(default_factory=list)
    connections: list[Any] = field(default_factory=list)
    num_paths: Optional[int] = None
    papers_searched: Optional[int] = None
    max_hops: Optional[int] = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "papers": [p.to_dict() for p in self.papers],
            "paths": self.paths,
            "connections": self.connections,
            "num_paths": self.num_paths,
            "papers_searched": self.papers_searched,
            "max_hops": self.max_hops,
        }


@dataclass(slots=True)
class HarvestRecord:
    """One deduped paper from a multi-strategy graph harvest.

    ``seeds`` records the seed set used to construct the combined graph query.
    It is query context, not proof that each seed independently produced this
    paper. Per-seed provenance requires separate single-seed queries.
    """

    paper_id: str
    doi: Optional[str] = None
    title: str = ""
    journal: Optional[str] = None
    published_year: Optional[int] = None
    num_cited_by: int = 0
    num_citing: int = 0
    distance: Optional[int] = None
    page_rank: float = 0.0
    adamic_adar: float = 0.0
    cocite: float = 0.0
    score: float = 0.0
    strategies: list[str] = field(default_factory=list)
    seeds: list[str] = field(default_factory=list)
    hydrated: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class HarvestResult:
    records: list[HarvestRecord] = field(default_factory=list)
    authors: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "records": [r.to_dict() for r in self.records],
            "authors": self.authors,
            "diagnostics": self.diagnostics,
            "errors": self.errors,
        }


def iter_chunks(items: Iterable[str], size: int = BULK_ID_CAP) -> Iterator[list[str]]:
    """Yield successive chunks of *items* with length ≤ *size*."""
    if size < 1:
        raise ValueError("chunk size must be >= 1")
    buf: list[str] = []
    seen: set[str] = set()
    for raw in items:
        item = str(raw).strip()
        if not item or item in seen:
            continue
        seen.add(item)
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def canonicalize_paper_id(paper_id: Any) -> str:
    """Normalize common paper id spellings for Inciteful path segments.

    - Strips ``doi:`` / DOI URL prefixes
    - Prefers bare DOI for ``10.…`` ids
    - Prefixes bare numeric PubMed ids as ``PMID:``
    - Converts OpenAlex, PubMed/PMC, and arXiv URLs to service identifiers
    - Passes through OpenAlex ``W*`` and already-prefixed PMID/PMC/arXiv forms
    - Preserves nonempty opaque, non-URL identifiers for service compatibility

    Unknown HTTP(S) URLs return an empty string rather than being sent to the
    paper endpoint as accidental identifiers.
    """
    if paper_id is None:
        return ""
    if isinstance(paper_id, bytes):
        paper_id = paper_id.decode("utf-8", errors="ignore")
    text = unquote(str(paper_id).strip())
    if not text:
        return ""

    lower = text.lower()
    parsed = urlsplit(text)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        host = parsed.netloc.lower().split(":", 1)[0]
        path = unquote(parsed.path).strip("/")
        if host in {"doi.org", "dx.doi.org"}:
            text = path
        elif host in {"openalex.org", "api.openalex.org"}:
            text = path.rsplit("/", 1)[-1]
        elif host in {"pubmed.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"}:
            parts = [part for part in path.split("/") if part]
            if "pubmed" in parts:
                index = parts.index("pubmed")
                text = parts[index + 1] if len(parts) > index + 1 else ""
            elif "pmc" in parts and "articles" in parts:
                index = parts.index("articles")
                text = parts[index + 1] if len(parts) > index + 1 else ""
            else:
                text = parts[-1] if parts else ""
        elif host in {"arxiv.org", "www.arxiv.org"}:
            route, separator, remainder = path.partition("/")
            identifier = remainder if separator else route
            if route.lower() == "pdf" and identifier.lower().endswith(".pdf"):
                identifier = identifier[:-4]
            text = f"arXiv:{identifier}" if identifier else ""
        else:
            # Unknown URLs are not valid Inciteful identifiers. Returning an
            # empty string lets public methods reject them before a request.
            return ""
        text = text.strip()
        lower = text.lower()

    for prefix in (
        "https://doi.org/",
        "http://doi.org/",
        "https://dx.doi.org/",
        "http://dx.doi.org/",
        "doi:",
    ):
        if lower.startswith(prefix):
            text = text[len(prefix) :].strip()
            lower = text.lower()
            break

    if text.upper().startswith("PMID:"):
        num = text.split(":", 1)[1].strip()
        return f"PMID:{num}" if num.isdigit() else ""
    if text.upper().startswith("PMC"):
        suffix = text[3:].strip()
        return f"PMC{suffix}" if suffix.isdigit() else ""
    if lower.startswith("arxiv:"):
        identifier = text.split(":", 1)[1].strip()
        return f"arXiv:{identifier}" if identifier else ""

    # Bare PubMed id (all digits, typical length).
    if text.isdigit() and 5 <= len(text) <= 9:
        return f"PMID:{text}"

    # OpenAlex work id
    if text[:1] in {"W", "w"} and text[1:].isdigit():
        return "W" + text[1:]

    return text


def normalize_paper_ids(paper_ids: Iterable[Any] | Any) -> list[str]:
    """Canonicalize and order-dedupe a paper-id input.

    A single string is treated as one identifier instead of an iterable of
    characters. ``None`` and invalid/empty identifiers are discarded.
    """
    values: Iterable[Any]
    if isinstance(paper_ids, (str, bytes)) or paper_ids is None:
        values = (paper_ids,)
    else:
        try:
            values = iter(paper_ids)
        except TypeError:
            values = (paper_ids,)

    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        paper_id = canonicalize_paper_id(raw)
        if not paper_id:
            continue
        # DOI comparison is case-insensitive; other supported identifiers are
        # normalized by canonicalize_paper_id itself.
        key = paper_id.casefold() if paper_id.lower().startswith("10.") else paper_id
        if key in seen:
            continue
        seen.add(key)
        out.append(paper_id)
    return out


def _as_int(value: Any) -> Optional[int]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _normalize_author(raw: Any) -> Author:
    if not isinstance(raw, Mapping):
        return Author(name=str(raw) if raw is not None else "")
    institution = raw.get("institution")
    institution_name = institution.get("name") if isinstance(institution, Mapping) else None
    institution_ror = institution.get("ror") if isinstance(institution, Mapping) else None
    return Author(
        author_id=str(raw["author_id"]) if raw.get("author_id") is not None else None,
        name=str(raw.get("name") or ""),
        sequence=_as_int(raw.get("sequence")),
        position=str(raw["position"]) if raw.get("position") is not None else None,
        institution=institution,
        affiliation=(
            str(raw["affiliation"])
            if raw.get("affiliation") is not None
            else (str(institution_name) if institution_name is not None else None)
        ),
        affiliation_id=str(raw["affiliation_id"])
        if raw.get("affiliation_id") is not None
        else None,
        ror=(
            str(raw["ror"])
            if raw.get("ror") is not None
            else (str(institution_ror) if institution_ror is not None else None)
        ),
        paper_id=str(raw["paper_id"]) if raw.get("paper_id") is not None else None,
        published_year=_as_int(raw.get("published_year")),
        partial_page_rank=_as_float(raw.get("partial_page_rank")),
    )


def _parse_serialized(value: str) -> Any:
    """Parse API fields serialized as JSON or Python-literal text."""
    text = value.strip()
    if not text or text[:1] not in {"[", "{"}:
        return value
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        try:
            return ast.literal_eval(text)
        except (SyntaxError, ValueError):
            return value


def _normalize_authors(value: Any) -> list[Author]:
    if isinstance(value, str):
        value = _parse_serialized(value)
        if isinstance(value, str):
            return [Author(name=value.strip())] if value.strip() else []
    if isinstance(value, Mapping):
        return [_normalize_author(value)]
    if isinstance(value, Iterable):
        return [_normalize_author(author) for author in value if author is not None]
    return [_normalize_author(value)] if value is not None else []


def _string_list(value: Any, *, mapping_keys: Sequence[str] = ()) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        parsed = _parse_serialized(value)
        if parsed is not value:
            return _string_list(parsed, mapping_keys=mapping_keys)
        return [value.strip()] if value.strip() else []
    if isinstance(value, Mapping):
        for key in mapping_keys:
            if value.get(key) is not None:
                return _string_list(value[key], mapping_keys=mapping_keys)
        return []
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(value, Iterable):
        for item in value:
            if item is None:
                continue
            values = _string_list(item, mapping_keys=mapping_keys)
            for text in values:
                if text not in seen:
                    seen.add(text)
                    out.append(text)
    return out


def _paper_id_list(value: Any) -> list[str]:
    return normalize_paper_ids(_string_list(value, mapping_keys=("paper_id", "id", "doi")))


def _as_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parsed = _parse_serialized(value)
        return parsed if isinstance(parsed, list) else [parsed]
    if isinstance(value, Mapping):
        return [dict(value)]
    if isinstance(value, Iterable):
        return list(value)
    return [value]


def normalize_paper(payload: Any) -> Paper:
    """Normalize a full/condensed ``/paper`` or graph row into :class:`Paper`."""
    if payload is None:
        return Paper()
    if isinstance(payload, Paper):
        return payload
    if not isinstance(payload, Mapping):
        return Paper(title=str(payload), raw={"value": payload})

    raw = dict(payload)
    doi = (str(raw["doi"]).strip() if raw.get("doi") else None) or None
    pid = str(raw.get("paper_id") or raw.get("id") or doi or "").strip()
    authors_raw = raw.get("authors")
    if authors_raw is None:
        authors_raw = raw.get("author")
    authors = _normalize_authors(authors_raw)

    return Paper(
        id=str(raw.get("id") or pid),
        paper_id=pid or str(raw.get("id") or ""),
        doi=doi,
        title=str(raw.get("title") or ""),
        journal=(str(raw["journal"]) if raw.get("journal") is not None else None),
        published_year=_as_int(raw.get("published_year") or raw.get("year")),
        authors=authors,
        num_citing=_as_int(raw.get("num_citing")),
        num_cited_by=_as_int(raw.get("num_cited_by")),
        citing=_paper_id_list(raw.get("citing")),
        cited_by=_paper_id_list(raw.get("cited_by")),
        pdf_urls=_string_list(raw.get("pdf_urls"), mapping_keys=("url", "pdf_url", "href")),
        fields_of_study=_as_list(raw.get("fields_of_study")),
        sources=_as_list(raw.get("sources")),
        distance=_as_int(raw.get("distance")),
        page_rank=_as_float(raw.get("page_rank")),
        adamic_adar=_as_float(raw.get("adamic_adar")),
        cocite=_as_float(raw.get("cocite")),
        num_authors=_as_int(raw.get("num_authors")),
        raw=raw,
    )


def normalize_papers(payload: Any) -> list[Paper]:
    rows = coerce_rows(payload)
    return [normalize_paper(r) for r in rows]


def normalize_search_hit(payload: Any) -> SearchHit:
    if isinstance(payload, SearchHit):
        return payload
    if not isinstance(payload, Mapping):
        return SearchHit(title=str(payload or ""))
    raw = dict(payload)
    author_raw = raw.get("author")
    if author_raw is None:
        author_raw = raw.get("authors")
    return SearchHit(
        id=str(raw.get("id") or raw.get("paper_id") or raw.get("doi") or ""),
        doi=(str(raw["doi"]).strip() if raw.get("doi") else None) or None,
        title=str(raw.get("title") or ""),
        journal=(str(raw["journal"]) if raw.get("journal") is not None else None),
        published_year=_as_int(raw.get("published_year")),
        author=(str(author_raw) if author_raw is not None else None),
        authors=_normalize_authors(author_raw),
        num_citing=_as_int(raw.get("num_citing")),
        num_cited_by=_as_int(raw.get("num_cited_by")),
        raw=raw,
    )


def normalize_connector(payload: Any) -> ConnectorResult:
    if isinstance(payload, ConnectorResult):
        return payload
    if not isinstance(payload, Mapping):
        return ConnectorResult(raw={"data": payload})
    raw = dict(payload)
    view = raw
    if isinstance(raw.get("data"), Mapping):
        view = {**raw, **dict(raw["data"])}
    papers = normalize_papers(view.get("papers"))
    return ConnectorResult(
        papers=papers,
        paths=_as_list(view.get("paths")),
        connections=_as_list(view.get("connections")),
        num_paths=_as_int(view.get("num_paths")),
        papers_searched=_as_int(view.get("papers_searched")),
        max_hops=_as_int(view.get("max_hops")),
        raw=raw,
    )


def coerce_rows(payload: Any) -> list[dict[str, Any]]:
    """Extract a list of dict rows from varied Inciteful response shapes."""
    if payload is None:
        return []
    if isinstance(payload, list):
        return [dict(r) for r in payload if isinstance(r, Mapping)]
    if isinstance(payload, Mapping):
        for key in ("papers", "results", "rows", "items", "data"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [dict(r) for r in inner if isinstance(r, Mapping)]
            if isinstance(inner, Mapping):
                nested = coerce_rows(inner)
                if nested:
                    return nested
        # Single paper-like dict
        if any(k in payload for k in ("paper_id", "id", "doi", "title", "author_id", "name")):
            return [dict(payload)]
    return []


@dataclass(slots=True)
class BulkFetchReport:
    """Diagnostics for a chunked bulk ``/paper`` fetch.

    ``get_papers`` still returns the paper list for backward compatibility;
    callers that care about silent server drops should read this report
    (also exposed as ``IncitefulClient.last_bulk``).
    """

    requested: list[str] = field(default_factory=list)
    returned_ids: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    count_requested: int = 0
    count_returned: int = 0
    count_missing: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def paper_dicts(papers: Iterable[Paper | Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in papers:
        if isinstance(p, Paper):
            out.append(p.to_dict())
        elif isinstance(p, Mapping):
            out.append(dict(p))
    return out


def match_returned_ids(
    requested: Sequence[str],
    papers: Sequence[Paper | Mapping[str, Any]],
) -> BulkFetchReport:
    """Compare requested ids against returned paper records.

    A request id counts as returned when it matches a paper's ``id``,
    ``paper_id``, or ``doi`` after :func:`canonicalize_paper_id`.
    """
    ordered = normalize_paper_ids(requested)

    returned_keys: set[str] = set()
    returned_ids: list[str] = []
    for paper in papers:
        if isinstance(paper, Paper):
            candidates = [paper.paper_id, paper.id, paper.doi or ""]
        else:
            candidates = [
                str(paper.get("paper_id") or ""),
                str(paper.get("id") or ""),
                str(paper.get("doi") or ""),
            ]
        matched_any = False
        for raw in candidates:
            key = canonicalize_paper_id(raw)
            if not key:
                continue
            compare_key = key.casefold() if key.lower().startswith("10.") else key
            returned_keys.add(compare_key)
            matched_any = True
        if matched_any:
            primary = ""
            if isinstance(paper, Paper):
                primary = paper.paper_id or paper.id or paper.doi or ""
            else:
                primary = str(paper.get("paper_id") or paper.get("id") or paper.get("doi") or "")
            primary = canonicalize_paper_id(primary) or primary
            if primary and primary not in returned_ids:
                returned_ids.append(primary)

    missing = [
        paper_id
        for paper_id in ordered
        if (paper_id.casefold() if paper_id.lower().startswith("10.") else paper_id)
        not in returned_keys
    ]
    # Also treat bare DOI vs id aliasing: if request was a DOI and any paper
    # has that DOI, match_returned_ids already added doi into returned_keys.
    return BulkFetchReport(
        requested=ordered,
        returned_ids=returned_ids,
        missing=missing,
        count_requested=len(ordered),
        count_returned=len(returned_ids),
        count_missing=len(missing),
    )


def merge_graph_row(
    agg: MutableMapping[str, HarvestRecord],
    row: Mapping[str, Any],
    *,
    strategy: str,
    seeds: Sequence[str],
) -> None:
    """Union a graph/SQL row into the harvest aggregate.

    ``seeds`` is the combined graph's query context. It must not be interpreted
    as independent per-seed discovery provenance.
    """
    paper = normalize_paper(row)
    pid = canonicalize_paper_id(paper.paper_id or paper.id or paper.doi)
    if not pid:
        return
    aggregate_key = pid.casefold() if pid.lower().startswith("10.") else pid
    aa = float(paper.adamic_adar or 0.0)
    pr = float(paper.page_rank or 0.0)
    cocite = float(paper.cocite or 0.0)
    cited = int(paper.num_cited_by or 0)
    citing = int(paper.num_citing or 0)
    if aggregate_key not in agg:
        agg[aggregate_key] = HarvestRecord(
            paper_id=pid,
            doi=paper.doi,
            title=paper.title,
            journal=paper.journal,
            published_year=paper.published_year,
            num_cited_by=cited,
            num_citing=citing,
            distance=paper.distance,
            page_rank=pr,
            adamic_adar=aa,
            cocite=cocite,
            score=0.0,
            strategies=[],
            seeds=[],
        )
    cur = agg[aggregate_key]
    if paper.doi and not cur.doi:
        cur.doi = paper.doi
    if paper.title and (not cur.title or len(paper.title) > len(cur.title)):
        cur.title = paper.title
    if paper.journal and not cur.journal:
        cur.journal = paper.journal
    if paper.published_year and not cur.published_year:
        cur.published_year = paper.published_year
    if paper.distance is not None:
        cur.distance = paper.distance if cur.distance is None else min(cur.distance, paper.distance)
    cur.adamic_adar = max(cur.adamic_adar, aa)
    cur.page_rank = max(cur.page_rank, pr)
    cur.cocite = max(cur.cocite, cocite)
    cur.num_cited_by = max(cur.num_cited_by, cited)
    cur.num_citing = max(cur.num_citing, citing)
    if strategy not in cur.strategies:
        cur.strategies.append(strategy)
    for s in seeds:
        if s and s not in cur.seeds:
            cur.seeds.append(s)
    cur.score = (
        cur.adamic_adar
        + (cur.page_rank * 1e6)
        + (cur.cocite * 10.0)
        + (cur.num_cited_by * 0.01)
        + (len(cur.strategies) * 0.5)
        + (len(cur.seeds) * 0.25)
    )
