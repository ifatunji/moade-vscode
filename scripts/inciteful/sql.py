"""Allowlisted SQL builders for Inciteful citation graphs.

Inciteful runs a SQLite dialect over a seed-centered graph. Live servers
typically return ~50 rows per SELECT regardless of LIMIT/OFFSET; builders
still emit LIMIT for forward compatibility and documentation.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Optional

from .models import GRAPH_PAGE_SIZE

DEFAULT_LIMIT = 20
MAX_LIMIT = 200

PAPERS_SORT_COLUMNS: frozenset[str] = frozenset(
    {
        "adamic_adar",
        "page_rank",
        "cocite",
        "num_cited_by",
        "num_citing",
        "published_year",
        "distance",
    }
)

DEFAULT_HARVEST_STRATEGIES: tuple[str, ...] = (
    "similar",
    "important",
    "recent",
    "cocite",
    "distance_1_cited",
    "distance_2_important",
    "authors",
)


def clamp_limit(limit: Any, *, default: int = DEFAULT_LIMIT, maximum: int = MAX_LIMIT) -> int:
    """Coerce *limit* to an int in ``[1, maximum]``.

    Accepts ints and digit strings. Strings with trailing junk
    (``\"7; evil\"``) use the leading integer when present; otherwise
    *default*.
    """
    try:
        default_value = int(default)
        maximum_value = int(maximum)
    except (TypeError, ValueError) as exc:
        raise ValueError("default and maximum must be integers") from exc
    if maximum_value < 1:
        raise ValueError("maximum must be >= 1")
    default_value = max(1, min(maximum_value, default_value))

    if isinstance(limit, bool):
        n = default_value
    elif isinstance(limit, int):
        n = limit
    else:
        text = str(limit).strip()
        try:
            n = int(text)
        except (TypeError, ValueError):
            digits = []
            for ch in text:
                if ch.isdigit():
                    digits.append(ch)
                elif digits:
                    break
                else:
                    break
            n = int("".join(digits)) if digits else default_value
    return max(1, min(maximum_value, n))


def _bounded_int(value: Any, *, name: str, minimum: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer >= {minimum}")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be an integer >= {minimum}")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer >= {minimum}") from exc
    if number < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return number


def _string_values(values: Optional[Iterable[str] | str]) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        return (values,)
    return tuple(str(value) for value in values)


def escape_sql_literal(value: str) -> str:
    """Escape a string for single-quoted SQL literals."""
    return str(value).replace("'", "''")


def papers_sql(order_by: str, limit: Any = DEFAULT_LIMIT) -> str:
    """Build ``SELECT * FROM papers ORDER BY … LIMIT …``."""
    if order_by not in PAPERS_SORT_COLUMNS:
        allowed = ", ".join(sorted(PAPERS_SORT_COLUMNS))
        raise ValueError(f"unsupported papers ORDER BY column {order_by!r}; allowlist: {allowed}")
    n = clamp_limit(limit)
    return f"SELECT * FROM papers ORDER BY {order_by} DESC LIMIT {n}"


def similar_sql(limit: Any = DEFAULT_LIMIT) -> str:
    return papers_sql("adamic_adar", limit)


def important_sql(limit: Any = DEFAULT_LIMIT) -> str:
    return papers_sql("page_rank", limit)


def cocite_sql(limit: Any = DEFAULT_LIMIT) -> str:
    return papers_sql("cocite", limit)


def recent_important_sql(
    limit: Any = DEFAULT_LIMIT,
    *,
    years: int = 5,
    min_distance: int = 1,
) -> str:
    """Important recent papers (power-user style year window + page_rank)."""
    n = clamp_limit(limit)
    y = _bounded_int(years, name="years", minimum=1)
    d = _bounded_int(min_distance, name="min_distance", minimum=0)
    return (
        "SELECT * FROM papers "
        f"WHERE published_year > (strftime('%Y', 'now') - {y}) "
        f"AND distance >= {d} "
        "ORDER BY page_rank DESC, adamic_adar DESC "
        f"LIMIT {n}"
    )


def distance_sql(
    distance: int,
    *,
    order_by: str = "num_cited_by",
    limit: Any = DEFAULT_LIMIT,
) -> str:
    if order_by not in PAPERS_SORT_COLUMNS:
        allowed = ", ".join(sorted(PAPERS_SORT_COLUMNS))
        raise ValueError(f"unsupported papers ORDER BY column {order_by!r}; allowlist: {allowed}")
    n = clamp_limit(limit)
    d = _bounded_int(distance, name="distance", minimum=0)
    return f"SELECT * FROM papers WHERE distance = {d} ORDER BY {order_by} DESC LIMIT {n}"


def year_bin_sql(
    year_start: int,
    year_end: int,
    *,
    order_by: str = "page_rank",
    limit: Any = DEFAULT_LIMIT,
    min_distance: int = 1,
) -> str:
    if order_by not in PAPERS_SORT_COLUMNS:
        allowed = ", ".join(sorted(PAPERS_SORT_COLUMNS))
        raise ValueError(f"unsupported papers ORDER BY column {order_by!r}; allowlist: {allowed}")
    n = clamp_limit(limit)
    ys = _bounded_int(year_start, name="year_start", minimum=0)
    ye = _bounded_int(year_end, name="year_end", minimum=0)
    if ye < ys:
        ys, ye = ye, ys
    d = _bounded_int(min_distance, name="min_distance", minimum=0)
    return (
        "SELECT * FROM papers "
        f"WHERE published_year >= {ys} AND published_year <= {ye} "
        f"AND distance >= {d} "
        f"ORDER BY {order_by} DESC LIMIT {n}"
    )


def title_search_sql(title_query: str, limit: Any = DEFAULT_LIMIT) -> str:
    query = str(title_query).strip()
    if not query:
        raise ValueError("title_query must be non-empty")
    safe = escape_sql_literal(query)
    n = clamp_limit(limit)
    return f"SELECT * FROM title_search('{safe}') ORDER BY bm25(title_search) LIMIT {n}"


def top_authors_sql(limit: Any = DEFAULT_LIMIT) -> str:
    n = clamp_limit(limit)
    return (
        "SELECT author_id, name, "
        "COUNT(*) AS papers, "
        "SUM(partial_page_rank) AS sum_partial_page_rank, "
        "MAX(partial_page_rank) AS max_partial_page_rank "
        "FROM authors "
        "GROUP BY author_id, name "
        "ORDER BY sum_partial_page_rank DESC "
        f"LIMIT {n}"
    )


def count_papers_sql() -> str:
    return "SELECT COUNT(*) AS n FROM papers"


def distance_histogram_sql() -> str:
    return "SELECT distance, COUNT(*) AS c FROM papers GROUP BY distance ORDER BY distance"


def metadata_sql() -> str:
    return "SELECT * FROM metadata"


def schema_sql() -> str:
    """List table DDL via sqlite_master (PRAGMA is rejected by the live API)."""
    return "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name"


def harvest_queries(
    strategies: Optional[Iterable[str] | str] = None,
    *,
    limit: Any = GRAPH_PAGE_SIZE,
    recent_years: int = 5,
    title_terms: Optional[Iterable[str] | str] = None,
    year_bins: Optional[Iterable[tuple[int, int]]] = None,
) -> list[tuple[str, str]]:
    """Return ``(strategy_name, sql)`` pairs for multi-slice harvest."""
    n = clamp_limit(limit, default=GRAPH_PAGE_SIZE, maximum=MAX_LIMIT)
    wanted = _string_values(strategies) if strategies is not None else DEFAULT_HARVEST_STRATEGIES
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, sql: str) -> None:
        item = (name, sql)
        if item not in seen:
            seen.add(item)
            out.append(item)

    for name in wanted:
        key = str(name).strip().lower()
        if key in {"similar", "adamic_adar"}:
            add("similar", similar_sql(n))
        elif key in {"important", "page_rank", "pagerank"}:
            add("important", important_sql(n))
        elif key in {"recent", "recent_important"}:
            add("recent", recent_important_sql(n, years=recent_years))
        elif key == "cocite":
            add("cocite", cocite_sql(n))
        elif key in {"distance_1", "distance_1_cited", "neighbors"}:
            add(
                "distance_1_cited",
                distance_sql(1, order_by="num_cited_by", limit=n),
            )
        elif key in {"distance_2", "distance_2_important"}:
            add(
                "distance_2_important",
                distance_sql(2, order_by="page_rank", limit=n),
            )
        elif key == "authors":
            add("authors", top_authors_sql(n))
        elif key.startswith("title:") and key[6:].strip():
            term = str(name).split(":", 1)[1].strip()
            add(f"title:{term}", title_search_sql(term, n))
        else:
            raise ValueError(f"unknown harvest strategy {name!r}")

    if title_terms is not None:
        for term in _string_values(title_terms):
            t = str(term).strip()
            if t:
                add(f"title:{t}", title_search_sql(t, n))

    if year_bins:
        for year_bin in year_bins:
            if isinstance(year_bin, (str, bytes)):
                raise ValueError("each year_bins item must contain (start, end)")
            try:
                start, end = year_bin
            except (TypeError, ValueError) as exc:
                raise ValueError("each year_bins item must contain (start, end)") from exc
            year_start = _bounded_int(start, name="year_start", minimum=0)
            year_end = _bounded_int(end, name="year_end", minimum=0)
            if year_end < year_start:
                year_start, year_end = year_end, year_start
            label = f"year:{year_start}-{year_end}"
            add(label, year_bin_sql(year_start, year_end, limit=n))

    return out
