"""CLI entry point: parse arguments, build clients, dispatch to a handler."""

from __future__ import annotations

import os
from typing import Optional

from .. import runtime
from ..api import ZoteroAPIClient
from ..db import ZoteroDB, find_zotero_db
from ..env import load_env_files
from ..projects import get_project
from ..util import parse_comma_separated_ints
from .doctor import handle_doctor_command
from .handlers_ai import handle_ai_commands
from .handlers_db import handle_db_commands
from .handlers_projects import handle_lib_audit, handle_lib_status, handle_refs_export
from .handlers_utility import handle_utility_commands
from .handlers_web import handle_web_commands
from .parser import parse_args


def main(argv: Optional[list[str]] = None) -> None:
    """Main entry point for the Zotero CLI tool."""
    load_env_files()
    args = parse_args(argv)
    # These two are process-wide switches owned by `runtime`. Setting them on
    # that module (rather than on a local global) is what makes them visible to
    # the other modules that consult them.
    runtime.AUTO_INSTALL_PYTHON_DEPS = not getattr(args, "no_install", False)
    runtime.AUTH_DISABLED = bool(getattr(args, "no_auth", False))
    if runtime.AUTH_DISABLED:
        for env_name in ("ZOTERO_API_KEY", "ZOTERO_DEFAULT_API_KEY", "ZOTERO_BEARER_TOKEN", "ZOTERO_LIBRARY_ID"):
            os.environ.pop(env_name, None)
        # Parser no longer exposes --api-key/--bearer-token; setattr keeps
        # --no-auth safe even when those attributes are absent.
        args.api_key = None
        args.bearer_token = None

    if args.command == "doctor":
        raise SystemExit(handle_doctor_command(args))

    web_commands = {
        "info",
        "list",
        "recent",
        "get",
        "notes",
        "search",
        "top",
        "trash",
        "publications",
        "create-note",
        "update-note",
        "update",
        "create-collection",
        "create-items",
        "update-collection",
        "update-batch",
        "item-template",
        "upload-attachment",
        "delete",
        "delete-collection",
        "export",
        "download",
        "collections",
        "tags",
        "list-all",
        "list-groups",
        "check-missing-pdfs",
        "tag-add",
        "tag-remove",
        "translate-web",
        "translate-search",
        "translate-import",
        "translate-export",
        "watch",
        "cite",
        "translator-health",
        "translator-test",
    }

    utility_commands = {
        "schema-sync",
        "schema-validate",
        "share-attachment",
        "translator-lint",
        "search-fulltext",
    }

    db_commands = {
        "tables",
        "dump",
        "settings",
        "item",
        "attachments",
        "search-local",
        "export-notes-md",
        "index-fulltext",
        "review-path",
        "repair-report",
    }
    ai_commands = {"analyze-text", "analyze-pdf", "analyze-file", "models"}
    project_commands = {"refs-export", "lib-audit", "lib-status"}
    research_commands = {"translate-citations", "fuzzy-search", "quotes-report", "fractal-search"}

    client: Optional[ZoteroAPIClient] = None
    if args.command in web_commands or args.command in project_commands:
        if args.command in {"translator-health", "translator-test"}:
            needs_client = False
        elif args.command in {"translate-web", "translate-search", "translate-import"}:
            needs_client = (not args.dry_run) and bool(getattr(args, "create_items", False))
        else:
            needs_client = not args.dry_run
        if needs_client:
            retry_statuses = (429, 500, 502, 503, 504)
            if args.retry_status:
                parsed_statuses = parse_comma_separated_ints(args.retry_status, "retry status")
                if parsed_statuses:
                    retry_statuses = tuple(parsed_statuses)
            show_progress: Optional[bool]
            if getattr(args, "no_progress", False):
                show_progress = False
            elif getattr(args, "progress", False):
                show_progress = True
            else:
                show_progress = None
            library_type = args.library_type
            library_id = args.library_id
            if args.command in project_commands:
                spec = get_project(args.project)
                library_type = spec.library_type
                library_id = spec.library_id
            client = ZoteroAPIClient(
                library_id=library_id,
                library_type=library_type,
                timeout=args.timeout,
                timeout_connect=args.timeout_connect,
                timeout_read=args.timeout_read,
                max_retries=args.max_retries,
                backoff_factor=args.backoff,
                retry_statuses=retry_statuses,
                verbose=args.verbose,
                write_token=getattr(args, "write_token", None),
                library_version=getattr(args, "library_version", None),
                api_version=getattr(args, "api_version", "3"),
                return_metadata=getattr(args, "return_metadata", False),
                auto_conditional=not getattr(args, "no_conditional", False),
                cache_versions=not getattr(args, "no_version_cache", False),
                show_progress=show_progress,
            )
            client.log_headers = args.log_headers

    if args.command in web_commands:
        handle_web_commands(args, client)
        return

    if args.command == "refs-export":
        handle_refs_export(args, client)
        return

    if args.command == "lib-audit":
        handle_lib_audit(args, client)
        return

    if args.command == "lib-status":
        handle_lib_status(args, client)
        return

    if args.command in research_commands:
        from .handlers_research import handle_research_commands

        optional_client: Optional[ZoteroAPIClient] = None
        if not args.dry_run and not runtime.AUTH_DISABLED:
            try:
                optional_client = ZoteroAPIClient(
                    library_id=args.library_id,
                    library_type=args.library_type,
                    timeout=args.timeout,
                    max_retries=args.max_retries,
                    backoff_factor=args.backoff,
                    verbose=args.verbose,
                )
            except Exception:
                optional_client = None
        handle_research_commands(args, optional_client)
        return

    if args.command in utility_commands:
        handle_utility_commands(args)
        return

    if args.command == "models":
        handle_ai_commands(args, None)
        return

    # DB and analysis require the local DB path
    db_path = find_zotero_db(args.db_path)
    with ZoteroDB(db_path) as zdb:
        if args.command in db_commands:
            handle_db_commands(args, zdb)
            return

        if args.command in ai_commands:
            handle_ai_commands(args, zdb)
            return

    raise SystemExit(f"Unknown command: {args.command}")
