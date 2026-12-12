"""Durable corpus export helpers for Inciteful harvests."""

from __future__ import annotations

import csv
import inspect
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional, Union

from .models import HarvestRecord, Paper, normalize_paper_ids, paper_dicts

PathLike = Union[str, Path]
SUPPORTED_FORMATS = frozenset({"jsonl", "json", "csv", "bib", "ris"})
FORMAT_ALIASES = {"bibtex": "bib"}


def _as_records(rows: Iterable[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, HarvestRecord):
            out.append(row.to_dict())
        elif isinstance(row, Paper):
            out.append(row.to_dict())
        elif isinstance(row, Mapping):
            out.append(dict(row))
        else:
            out.append({"value": row})
    return out


def write_jsonl(path: PathLike, rows: Iterable[Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    records = _as_records(rows)
    with target.open("w", encoding="utf-8") as fh:
        for row in records:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return target


def write_json(path: PathLike, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def write_csv(
    path: PathLike, rows: Iterable[Any], *, fieldnames: Optional[Sequence[str]] = None
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    records = _as_records(rows)
    if not records:
        if fieldnames:
            with target.open("w", encoding="utf-8", newline="") as fh:
                csv.DictWriter(fh, fieldnames=list(fieldnames)).writeheader()
        else:
            target.write_text("", encoding="utf-8")
        return target

    if fieldnames is None:
        keys: list[str] = []
        seen: set[str] = set()
        preferred = [
            "paper_id",
            "id",
            "doi",
            "title",
            "journal",
            "published_year",
            "num_cited_by",
            "num_citing",
            "distance",
            "page_rank",
            "adamic_adar",
            "cocite",
            "score",
            "strategies",
            "seeds",
        ]
        for key in preferred:
            if any(key in r for r in records) and key not in seen:
                keys.append(key)
                seen.add(key)
        for r in records:
            for key in r:
                if key not in seen and key not in {
                    "raw",
                    "hydrated",
                    "authors",
                    "citing",
                    "cited_by",
                }:
                    keys.append(key)
                    seen.add(key)
        fieldnames = keys

    with target.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in records:
            flat = {}
            for k in fieldnames:
                v = row.get(k)
                if isinstance(v, (list, dict)):
                    flat[k] = json.dumps(v, ensure_ascii=False)
                else:
                    flat[k] = v
            writer.writerow(flat)
    return target


def write_text(path: PathLike, text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text or "", encoding="utf-8")
    return target


def normalize_formats(formats: Iterable[str] | str) -> tuple[str, ...]:
    """Normalize format aliases, reject unknowns, and preserve order."""
    if formats is None:
        raise ValueError("formats must contain at least one supported format")
    values = (formats,) if isinstance(formats, str) else tuple(formats)
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = str(value).strip().lower()
        key = FORMAT_ALIASES.get(key, key)
        if not key:
            continue
        if key not in SUPPORTED_FORMATS:
            allowed = ", ".join(sorted(SUPPORTED_FORMATS | set(FORMAT_ALIASES)))
            raise ValueError(f"unsupported export format {value!r}; choose: {allowed}")
        if key not in seen:
            seen.add(key)
            normalized.append(key)
    if not normalized:
        raise ValueError("formats must contain at least one supported format")
    return tuple(normalized)


def validate_basename(basename: str) -> str:
    """Return a safe single-file basename confined to the output directory."""
    name = str(basename).strip()
    if not name or name in {".", ".."} or "\x00" in name:
        raise ValueError("basename must be a non-empty filename stem")
    path = Path(name)
    if path.name != name or path.is_absolute() or "/" in name or "\\" in name:
        raise ValueError("basename must not contain a path or directory traversal")
    return name


def _needs_record_hydrate(formats: Sequence[str]) -> bool:
    """True when a format needs full/condensed paper records (not bib/ris-only)."""
    structured = {"jsonl", "json", "csv"}
    return any(str(f).lower().strip() in structured for f in formats)


def _accepts_keyword(callable_obj: Any, keyword: str) -> Optional[bool]:
    """Whether a callable signature accepts *keyword*; ``None`` if opaque."""
    try:
        parameters = inspect.signature(callable_obj).parameters.values()
    except (TypeError, ValueError):
        return None
    return any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        or (
            parameter.name == keyword
            and parameter.kind
            in {
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            }
        )
        for parameter in parameters
    )


def _get_papers_with_optional_report(
    client: Any,
    ids: list[str],
    *,
    condensed: bool,
) -> Any:
    """Request an atomic report when supported, preserving legacy clients."""
    getter = client.get_papers
    accepts_report = _accepts_keyword(getter, "return_report")
    if accepts_report is False:
        return getter(ids, condensed=condensed)
    try:
        return getter(ids, condensed=condensed, return_report=True)
    except TypeError as exc:
        # Opaque callables cannot be inspected reliably. Fall back only when
        # Python says the new keyword itself is unsupported; do not hide a
        # TypeError raised inside a compatible implementation.
        if accepts_report is not None or "return_report" not in str(exc):
            raise
        return getter(ids, condensed=condensed)


def export_corpus(
    client: Any,
    ids: Iterable[str] | str,
    directory: PathLike,
    *,
    formats: Iterable[str] | str = ("jsonl", "bib", "ris", "csv"),
    basename: str = "inciteful_corpus",
    hydrate: Optional[bool] = None,
    condensed: bool = False,
) -> dict[str, Any]:
    """Export paper ids to one or more formats under *directory*.

    Uses chunked client bulk/export methods so >50 ids are not silently dropped.

    Hydration policy:
    - ``hydrate=None`` (default): fetch paper records only when json/jsonl/csv
      is requested. Bib/RIS-only exports skip ``get_papers``.
    - ``hydrate=True`` / ``False``: force on/off regardless of formats.

    Returns a map of format → written path, plus optional ``bulk`` diagnostics
    when records were hydrated via ``get_papers``.
    """
    normalized_formats = normalize_formats(formats)
    safe_basename = validate_basename(basename)
    clean_ids = normalize_paper_ids(ids)
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Any] = {}

    fmt_set = set(normalized_formats)
    do_hydrate = _needs_record_hydrate(normalized_formats) if hydrate is None else bool(hydrate)

    papers: list[dict[str, Any]] = []
    bulk_report: Optional[dict[str, Any]] = None
    if do_hydrate:
        raw = _get_papers_with_optional_report(
            client,
            clean_ids,
            condensed=condensed,
        )
        if isinstance(raw, tuple) and len(raw) == 2:
            papers = paper_dicts(raw[0])
            report = raw[1]
            bulk_report = report.to_dict() if hasattr(report, "to_dict") else dict(report)
        else:
            papers = paper_dicts(raw)
            last = getattr(client, "last_bulk", None)
            if last is not None:
                bulk_report = last.to_dict() if hasattr(last, "to_dict") else dict(last)

    if "jsonl" in fmt_set:
        path = write_jsonl(out_dir / f"{safe_basename}.jsonl", papers)
        written["jsonl"] = str(path)
    if "json" in fmt_set:
        payload: dict[str, Any] = {"count": len(papers), "papers": papers}
        if bulk_report is not None:
            payload["bulk"] = bulk_report
        path = write_json(out_dir / f"{safe_basename}.json", payload)
        written["json"] = str(path)
    if "csv" in fmt_set:
        path = write_csv(out_dir / f"{safe_basename}.csv", papers)
        written["csv"] = str(path)
    if "bib" in fmt_set:
        bib = client.export_bibtex(clean_ids)
        path = write_text(out_dir / f"{safe_basename}.bib", bib)
        written["bib"] = str(path)
    if "ris" in fmt_set:
        ris = client.export_ris(clean_ids)
        path = write_text(out_dir / f"{safe_basename}.ris", ris)
        written["ris"] = str(path)
    if bulk_report is not None:
        written["bulk"] = bulk_report
        # Sidecar for operators who only look at the directory.
        side = write_json(out_dir / f"{safe_basename}.bulk.json", bulk_report)
        written["bulk_json"] = str(side)
    return written
