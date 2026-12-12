"""Handlers for local `zotero.sqlite` subcommands."""

from __future__ import annotations

import argparse
import json
import pathlib
from typing import List

from ..ai import review_library_path
from .output import print_dry_run, print_output, resolve_output_format
from ..db import ZoteroDB
from ..fulltext import build_fulltext_index
from ..models import safe_str_coerce
from ..repair import repair_review_report
from ..util import html_to_markdown, parse_comma_separated_str

def handle_db_commands(args: argparse.Namespace, zdb: ZoteroDB) -> None:
    """Handle all local database commands."""
    if args.dry_run and args.command != "repair-report":
        print_dry_run("db-command", {"command": args.command, "args": vars(args)})
        return

    output_format = resolve_output_format(args, default=("json" if args.command in {"review-path", "repair-report"} else "pretty"))
    if args.command == "tables":
        print_output(zdb.list_tables(), output_format)
    elif args.command == "dump":
        rows = zdb.dump_table(args.table, limit=args.limit, where=getattr(args, "where", None), order=getattr(args, "order", None))
        print_output(rows, output_format)
    elif args.command == "settings":
        settings_obj = zdb.get_settings()
        if getattr(args, "key", None):
            settings_obj = {k: v for k, v in settings_obj.items() if args.key in k}
        print_output(settings_obj, output_format)
    elif args.command == "item":
        item_obj = zdb.get_item(args.key)
        print_output(item_obj, output_format)
    elif args.command == "attachments":
        item_obj = zdb.get_item(args.key)
        print_output(item_obj.get("attachments", []), output_format)
    elif args.command == "search-local":
        fields = parse_comma_separated_str(getattr(args, "fields", None))
        results = zdb.search_local(
            args.q,
            limit=args.limit,
            fields=fields,
            include_notes=getattr(args, "include_notes", False),
            keys_only=getattr(args, "keys_only", False),
        )
        print_output(results, output_format)
    elif args.command == "export-notes-md":
        notes = zdb.list_notes_for_item(args.key)
        out_path = pathlib.Path(args.out).expanduser()
        if args.split:
            out_path.mkdir(parents=True, exist_ok=True)
            files: List[str] = []
            for idx, note in enumerate(notes, start=1):
                note_key = safe_str_coerce(note.get("noteKey"), default=f"note-{idx}", source_field="noteKey") or f"note-{idx}"
                note_html = safe_str_coerce(note.get("noteHtml"), default="", source_field="noteHtml") or ""
                note_md = html_to_markdown(note_html)
                note_file = out_path / f"{idx:03d}_{note_key}.md"
                note_file.write_text(note_md + "\n", encoding="utf-8")
                files.append(str(note_file))
            print_output({"exported": len(files), "files": files}, output_format)
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            parts: List[str] = []
            for idx, note in enumerate(notes, start=1):
                note_key = safe_str_coerce(note.get("noteKey"), default=f"note-{idx}", source_field="noteKey") or f"note-{idx}"
                note_html = safe_str_coerce(note.get("noteHtml"), default="", source_field="noteHtml") or ""
                note_md = html_to_markdown(note_html)
                parts.append(f"## Note {idx} ({note_key})\n\n{note_md}")
            out_path.write_text("\n\n".join(parts).strip() + "\n", encoding="utf-8")
            print_output({"exported": len(notes), "file": str(out_path)}, output_format)
    elif args.command == "index-fulltext":
        result = build_fulltext_index(
            zdb,
            index_path=args.index_path,
            max_pages=getattr(args, "max_pages", None),
            max_chars=getattr(args, "chars", None),
            overwrite=getattr(args, "overwrite", False),
            parent_key=getattr(args, "parent_key", None),
            show_progress=(False if getattr(args, "no_progress", False) else (True if getattr(args, "progress", False) else False)),
        )
        print_output(result, output_format)
    elif args.command == "review-path":
        max_pages = getattr(args, "max_pages", None)
        if max_pages == 0:
            max_pages = None
        max_chars = getattr(args, "chars", None)
        if max_chars == 0:
            max_chars = None
        report = review_library_path(
            zdb,
            library_path=args.path,
            recursive=not getattr(args, "no_recursive", False),
            max_pages=max_pages,
            max_chars=max_chars,
            preview_chars=getattr(args, "preview_chars", 300),
            show_progress=(False if getattr(args, "no_progress", False) else (True if getattr(args, "progress", False) else False)),
        )
        out_path = getattr(args, "out", None)
        if out_path:
            out_file = pathlib.Path(out_path).expanduser()
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print_output({"saved_to": str(out_file), "summary": report.get("summary", {}), "problems": report.get("problems", [])[:20]}, output_format)
        else:
            print_output(report, output_format)
    elif args.command == "repair-report":
        repair_result = repair_review_report(args, zdb)
        out_path = getattr(args, "out", None)
        if out_path:
            out_file = pathlib.Path(out_path).expanduser()
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(json.dumps(repair_result, indent=2, ensure_ascii=False), encoding="utf-8")
            print_output(
                {
                    "saved_to": str(out_file),
                    "summary": repair_result.get("summary", {}),
                    "actions": repair_result.get("actions", [])[:20],
                    "skipped": repair_result.get("skipped", [])[:20],
                },
                output_format,
            )
        else:
            print_output(repair_result, output_format)
