"""Handlers for local utility subcommands (no network)."""

from __future__ import annotations

import argparse
import json
import pathlib
from typing import Dict, List

from .output import print_dry_run, print_output, resolve_output_format
from ..fulltext import search_fulltext_index
from ..models import safe_int_coerce
from ..env import load_canonical_zotero_api_key
from ..runtime import ensure_http_dependencies, requests
from ..schema import _schema_itemtype_map, download_zotero_schema, load_zotero_schema, validate_payload_against_schema
from ..translate import lint_translator_file
from ..util import generate_signed_attachment_url

def handle_utility_commands(args: argparse.Namespace) -> None:
    """Handle commands that do not require API client or local DB access."""
    if args.command == "schema-sync":
        if args.dry_run:
            print_dry_run(
                "schema-sync",
                {"schema_url": args.schema_url, "out": str(args.out), "timeout": args.timeout},
            )
            return
        schema = download_zotero_schema(args.schema_url, pathlib.Path(args.out).expanduser(), timeout=args.timeout)
        output_format = resolve_output_format(args, default="json")
        print_output(
            {
                "schema_url": args.schema_url,
                "saved_to": str(pathlib.Path(args.out).expanduser()),
                "version": schema.get("version"),
                "item_types": len(_schema_itemtype_map(schema)),
            },
            output_format,
        )
        return

    if args.command == "schema-validate":
        if args.dry_run:
            print_dry_run(
                "schema-validate",
                {"payload": str(args.payload), "schema": str(args.schema)},
            )
            return
        payload_path = pathlib.Path(args.payload).expanduser()
        schema_path = pathlib.Path(args.schema).expanduser()
        if not payload_path.exists():
            raise SystemExit(f"Payload file not found: {payload_path}")
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
        schema = load_zotero_schema(schema_path)
        if not isinstance(payload, dict):
            raise SystemExit("Payload must be a JSON object.")
        report = validate_payload_against_schema(payload, schema)
        report["payload"] = str(payload_path)
        report["schema"] = str(schema_path)
        output_format = resolve_output_format(args, default="json")
        print_output(report, output_format)
        if not report.get("ok", False):
            raise SystemExit(2)
        return

    if args.command == "share-attachment":
        if args.dry_run:
            print_dry_run(
                "share-attachment",
                {
                    "key": args.key,
                    "base_url": args.base_url,
                    "library_type": args.library_type,
                    "library_id": args.library_id,
                    "expires_in": args.expires_in,
                },
            )
            return
        if not args.base_url:
            raise SystemExit("share-attachment requires --base-url (or ATTACHMENT_PROXY_BASE_URL).")
        if not args.secret:
            raise SystemExit("share-attachment requires --secret (or ATTACHMENT_PROXY_SECRET).")
        library_id = args.library_id
        if library_id is None and args.library_type == "user":
            api_key = load_canonical_zotero_api_key()
            if api_key:
                ensure_http_dependencies("share-attachment library-id inference")
                headers: Dict[str, str] = {}
                headers["Zotero-API-Key"] = str(api_key)
                try:
                    resp = requests.get("https://api.zotero.org/keys/current", headers=headers, timeout=15.0)
                    resp.raise_for_status()
                    library_id = safe_int_coerce(resp.json().get("userID"), default=None, source_field="userID")
                except Exception:  # noqa: BLE001
                    library_id = None
        if library_id is None:
            raise SystemExit("share-attachment requires --library-id when it cannot be inferred.")

        signed = generate_signed_attachment_url(
            base_url=args.base_url,
            secret=args.secret,
            library_type=args.library_type,
            library_id=library_id,
            key=args.key,
            expires_in=args.expires_in,
        )
        output_format = resolve_output_format(args, default="json")
        print_output(signed, output_format)
        return

    if args.command == "translator-lint":
        path = pathlib.Path(args.path).expanduser()
        if args.dry_run:
            print_dry_run("translator-lint", {"path": str(path), "pattern": args.pattern})
            return
        files: List[pathlib.Path] = []
        if path.is_dir():
            files = sorted(path.glob(args.pattern))
        elif path.is_file():
            files = [path]
        else:
            raise SystemExit(f"Path not found: {path}")
        reports = [lint_translator_file(p) for p in files]
        summary = {
            "total": len(reports),
            "ok": len([r for r in reports if r.get("status") == "ok"]),
            "warning": len([r for r in reports if r.get("status") == "warning"]),
            "error": len([r for r in reports if r.get("status") == "error"]),
        }
        output_format = resolve_output_format(args, default="json")
        print_output({"summary": summary, "results": reports}, output_format)
        if summary["error"] > 0:
            raise SystemExit(2)
        return

    if args.command == "search-fulltext":
        if args.dry_run:
            print_dry_run(
                "search-fulltext",
                {"q": args.q, "limit": args.limit, "index_path": str(args.index_path)},
            )
            return
        result = search_fulltext_index(index_path=args.index_path, query=args.q, limit=args.limit)
        output_format = resolve_output_format(args, default="json")
        print_output(result, output_format)
        return

    raise SystemExit(f"Unsupported utility command: {args.command}")
