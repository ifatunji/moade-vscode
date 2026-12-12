"""CLI handlers for Zotero/TeX research tools:
`translate-citations`, `fuzzy-search`, `quotes-report`, and `fractal-search`.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from typing import Optional

from ..api import ZoteroAPIClient
from ..db import ZoteroDB, find_zotero_db
from ..research_tools import (
    build_quotes_notes_dataset,
    format_fractal_search_report,
    format_fuzzy_search_txt,
    format_quotes_notes_report,
    fractal_search_corpus,
    fuzzy_search_corpus,
    load_records_from_sources,
    parse_bib_entries_with_keys,
    translate_tex_tree,
)
from ..util import parse_comma_separated_str
from .output import print_dry_run, print_output, resolve_output_format


def _open_optional_local_db(args: argparse.Namespace) -> Optional[ZoteroDB]:
    if getattr(args, "no_local_db", False):
        return None
    try:
        db_path = find_zotero_db(getattr(args, "db_path", None))
        return ZoteroDB(db_path)
    except Exception:
        return None


def _parse_bib_paths(raw: Optional[list[pathlib.Path]]) -> list[pathlib.Path]:
    return [pathlib.Path(p).expanduser() for p in (raw or []) if p]


def _make_zotero_fallback_lookup(client: Optional[ZoteroAPIClient]):
    if client is None:
        return None

    def _lookup(probe):
        authors = probe.get("authors") or []
        year = probe.get("year") or ""
        if not authors or not year:
            return None
        q = f"{authors[0]} {year}"
        try:
            hits = client.search(q, limit=10)
        except (AttributeError, TypeError):
            raise
        except Exception:
            return None
        if not hits:
            return None
        matched_keys = []
        for item in hits:
            data = item.get("data") or {}
            item_year = str(data.get("date") or "")
            if year not in item_year:
                continue
            creators = data.get("creators") or []
            lasts = [str(c.get("lastName") or c.get("name") or "").lower() for c in creators]
            if any(authors[0] in last for last in lasts):
                matched_keys.append(item.get("key"))
        if len(matched_keys) != 1 or not matched_keys[0]:
            return None
        try:
            bib_text = client.list_items(item_keys=[matched_keys[0]], api_format="bibtex")
        except (AttributeError, TypeError):
            raise
        except Exception:
            return None
        if isinstance(bib_text, str) and "@" in bib_text:
            parsed = parse_bib_entries_with_keys(bib_text, source_path="zotero-web")
            return parsed[0] if parsed else None
        return None

    return _lookup


def handle_research_commands(args: argparse.Namespace, client: Optional[ZoteroAPIClient] = None) -> None:
    """Dispatch the four Zotero/TeX research tool subcommands."""
    if args.dry_run:
        print_dry_run("research-command", {"command": args.command, "args": vars(args)})
        return

    output_format = resolve_output_format(args, default="pretty")

    if args.command == "translate-citations":
        bib_paths = _parse_bib_paths(getattr(args, "bib", None))
        fallback = _make_zotero_fallback_lookup(client) if getattr(args, "zotero_fallback", False) else None
        result = translate_tex_tree(
            args.path,
            bib_paths=bib_paths,
            apply=bool(getattr(args, "apply", False)),
            parencite_cmd=getattr(args, "parencite_cmd", "parencite") or "parencite",
            textcite_cmd=getattr(args, "textcite_cmd", "textcite") or "textcite",
            fallback_lookup=fallback,
            append_bib_path=getattr(args, "append_bib", None),
        )
        print_output(result, output_format)
        return

    zdb = _open_optional_local_db(args)
    try:
        bib_paths = _parse_bib_paths(getattr(args, "bib", None))

        if args.command == "fuzzy-search":
            text = getattr(args, "text", None) or ""
            if getattr(args, "text_file", None):
                text = pathlib.Path(args.text_file).expanduser().read_text(encoding="utf-8", errors="replace")
            elif not text and not sys.stdin.isatty():
                text = sys.stdin.read()
            if not text.strip():
                raise SystemExit("fuzzy-search requires --text, --text-file, or stdin text")

            records = load_records_from_sources(
                bib_paths=bib_paths,
                zdb=zdb,
                client=client,
                query=text,
                collection=getattr(args, "collection", None),
                limit=max(100, getattr(args, "limit", 15) * 6),
            )
            result = fuzzy_search_corpus(
                text,
                records,
                limit=getattr(args, "limit", 15),
                min_score=getattr(args, "min_score", 4.0),
            )
            out_path = getattr(args, "out", None)
            if out_path:
                txt_report = format_fuzzy_search_txt(result)
                target = pathlib.Path(out_path).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(txt_report, encoding="utf-8")
                result["saved_to"] = str(target)
            if output_format == "json":
                print_output(result, "json")
            else:
                print(format_fuzzy_search_txt(result), end="")
            return

        if args.command == "quotes-report":
            keys = parse_comma_separated_str(getattr(args, "keys", None)) or []
            query = getattr(args, "q", None)
            records = load_records_from_sources(
                bib_paths=bib_paths,
                zdb=zdb,
                client=client,
                query=query,
                item_keys=keys or None,
                collection=getattr(args, "collection", None),
                limit=getattr(args, "limit", 50),
            )
            dataset = build_quotes_notes_dataset(records, query=query)
            report_fmt = getattr(args, "report_format", "tex") or "tex"
            rendered = format_quotes_notes_report(dataset, fmt=report_fmt, title=getattr(args, "title", None))
            out_path = getattr(args, "out", None)
            if out_path:
                target = pathlib.Path(out_path).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(rendered, encoding="utf-8")
                dataset["saved_to"] = str(target)
            if output_format == "json":
                dataset["rendered"] = rendered
                print_output(dataset, "json")
            else:
                print(rendered, end="")
            return

        if args.command == "fractal-search":
            records = load_records_from_sources(
                bib_paths=bib_paths,
                zdb=zdb,
                client=client,
                query=args.q,
                collection=getattr(args, "collection", None),
                limit=max(120, getattr(args, "limit", 30) * 4),
            )
            result = fractal_search_corpus(
                args.q,
                records,
                max_depth=getattr(args, "depth", 3),
                branching=getattr(args, "branching", 3),
                min_cluster_size=getattr(args, "min_cluster", 4),
                limit=getattr(args, "limit", 30),
            )
            report_fmt = getattr(args, "report_format", "txt") or "txt"
            rendered = format_fractal_search_report(result, fmt=report_fmt)
            out_path = getattr(args, "out", None)
            if out_path:
                target = pathlib.Path(out_path).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(rendered, encoding="utf-8")
                result["saved_to"] = str(target)
            if output_format == "json":
                result["rendered"] = rendered
                print_output(result, "json")
            else:
                print(rendered, end="")
            return
    finally:
        if zdb is not None:
            zdb.close()
