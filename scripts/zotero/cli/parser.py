"""Command-line argument definitions.

One `argparse` parser covering every subcommand. Kept apart from the
handlers so that reading 'what flags exist' does not mean reading 'what
the flags do'."""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from typing import Any, Optional

from ..fulltext import default_fulltext_index_path
from ..projects import list_projects
from ..schema import default_schema_path


def _hoist_global_flags(argv: list[str]) -> list[str]:
    """Move global flags ahead of the subcommand name.

    argparse only accepts options for the parser they were defined on, so
    `zot.py get --key X --verbose` would otherwise fail. Reordering argv
    lets a global flag appear anywhere on the line.

    Args:
        argv: Raw argument list.

    Returns:
        The same arguments with global flags moved to the front.
    """
    # Allow common global flags to appear after subcommands.
    movable_flag_only = {
        "--dry-run",
        "--verbose",
        "--log-headers",
        "--no-install",
        "--no-auth",
        "--progress",
        "--no-progress",
        "--return-metadata",
        "--no-conditional",
        "--no-version-cache",
    }
    movable_with_value = {
        "--library-type",
        "--library-id",
    }
    moved: list[str] = []
    kept: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token in movable_flag_only:
            moved.append(token)
            i += 1
            continue

        matched_value_flag = None
        for flag in movable_with_value:
            if token == flag or token.startswith(f"{flag}="):
                matched_value_flag = flag
                break
        if matched_value_flag is not None:
            moved.append(token)
            if token == matched_value_flag and i + 1 < len(argv):
                moved.append(argv[i + 1])
                i += 2
            else:
                i += 1
            continue

        kept.append(token)
        i += 1
    return moved + kept


def _add_global_options(parser: argparse.ArgumentParser) -> None:
    """Add the flags that apply to every subcommand.

    These may appear before or after the subcommand name; `parse_args`
    reorders the argv it is given so argparse sees them up front."""
    parser.add_argument("--library-type", choices=["user", "group"], default="user", help="Target library type.")
    parser.add_argument("--library-id", type=int, help="Library ID (required for group).")
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds.")
    parser.add_argument("--timeout-connect", type=float, help="HTTP connect timeout in seconds.")
    parser.add_argument("--timeout-read", type=float, help="HTTP read timeout in seconds.")
    parser.add_argument("--max-retries", type=int, default=3, help="Max retries for HTTP requests.")
    parser.add_argument("--backoff", type=float, default=0.5, help="Backoff factor between retries.")
    parser.add_argument("--retry-status", help="Comma-separated HTTP statuses to retry (default: 429,500,502,503,504).")
    parser.add_argument("--write-token", help="Zotero-Write-Token for create requests (optional).")
    parser.add_argument("--library-version", type=int, help="If-Unmodified-Since-Version for create requests (optional).")
    parser.add_argument("--api-version", default=os.environ.get("ZOTERO_API_VERSION", "3"), help="Zotero API version header value.")
    parser.add_argument("--return-metadata", action="store_true", help="Return response objects with metadata wrappers where supported.")
    parser.add_argument("--no-conditional", action="store_true", help="Disable If-Modified-Since-Version conditional requests.")
    parser.add_argument("--no-version-cache", action="store_true", help="Disable response version caching for conditional requests.")
    parser.add_argument("--db-path", type=pathlib.Path, help="Path to zotero.sqlite (for DB/analysis commands).")
    parser.add_argument("--model", default=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"), help="Model alias or id.")
    parser.add_argument("--json", action="store_true", help="Output JSON when possible (legacy; prefer --format json).")
    parser.add_argument("--format", choices=["json", "pretty", "plain"], help="Output format.")
    parser.add_argument("--progress", action="store_true", help="Force-enable progress bars for supported operations.")
    parser.add_argument("--no-progress", action="store_true", help="Disable progress bars for supported operations.")
    parser.add_argument("--profile", help="Analysis profile name.")
    parser.add_argument("--prompt", help="Prompt override for analysis commands.")
    parser.add_argument("--system", help="System prompt override for analysis commands.")
    parser.add_argument("--dry-run", action="store_true", help="Print intended actions without making network calls.")
    parser.add_argument("--verbose", action="store_true", help="Verbose logging to stderr.")
    parser.add_argument("--log-headers", action="store_true", help="Log response headers when verbose is enabled.")
    parser.add_argument("--no-install", action="store_true", help="Do not auto-install missing Python dependencies.")
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Disable Zotero authentication by ignoring API keys, bearer tokens, and auth env sources.",
    )


def _add_read_commands(sub: Any) -> None:
    """Add the read-only Web API subcommands (diagnostics and listings)."""
    p_doctor = sub.add_parser(
        "doctor",
        help="Diagnose Zotero credentials: where the key came from and whether it works",
    )
    p_doctor.add_argument(
        "--no-network",
        action="store_true",
        help="Skip the network ping; only report local credential resolution.",
    )

    sub.add_parser("info", help="Show library info derived from the API key")

    p_list = sub.add_parser("list", help="List items")
    p_list.add_argument("--limit", type=int, default=10)
    p_list.add_argument("--start", type=int, default=0)
    p_list.add_argument("--item-type", dest="item_type")
    p_list.add_argument("--q", dest="query")
    p_list.add_argument("--qmode", choices=["titleCreatorYear", "everything"], help="Search mode for --q")
    p_list.add_argument("--include-trashed", action="store_true", help="Include trashed items")
    p_list.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_list.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_list.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_list.add_argument("--collection")
    p_list.add_argument("--tag")
    p_list.add_argument("--sort")
    p_list.add_argument("--direction", choices=["asc", "desc"])
    p_list.add_argument("--exclude-types", help="Comma-separated item types to exclude.")
    p_list.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_list.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")
    p_list.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_list.add_argument("--since-version", type=int, help="Only items modified since this library version.")

    p_recent = sub.add_parser("recent", help="List recent items (sorted by dateModified desc)")
    p_recent.add_argument("--limit", type=int, default=10)
    p_recent.add_argument("--start", type=int, default=0)
    p_recent.add_argument("--item-type", dest="item_type")
    p_recent.add_argument("--include-trashed", action="store_true", help="Include trashed items")
    p_recent.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_recent.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_recent.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_recent.add_argument("--collection")
    p_recent.add_argument("--tag")
    p_recent.add_argument("--exclude-types", help="Comma-separated item types to exclude.")
    p_recent.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_recent.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")
    p_recent.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_recent.add_argument("--since-version", type=int, help="Only items modified since this library version.")

    p_get = sub.add_parser("get", help="Get a single item")
    p_get.add_argument("--key", required=True)

    p_notes = sub.add_parser("notes", help="List remote notes attached to an item")
    p_notes.add_argument("--parent", required=True, help="Parent Zotero item key.")
    p_notes.add_argument("--limit", type=int, default=100, help="Raw child-item page size (maximum 100).")
    p_notes.add_argument("--start", type=int, default=0, help="Zero-based raw child-item offset.")
    p_notes.add_argument("--all", action="store_true", help="Fetch every raw child page before filtering notes.")

    p_search = sub.add_parser("search", help="Search items (title/fields)")
    p_search.add_argument("--q", required=True)
    p_search.add_argument("--qmode", choices=["titleCreatorYear", "everything"], help="Search mode for --q")
    p_search.add_argument("--include-trashed", action="store_true", help="Include trashed items")
    p_search.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_search.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_search.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_search.add_argument("--limit", type=int, default=10)
    p_search.add_argument("--start", type=int, default=0)
    p_search.add_argument("--collection")
    p_search.add_argument("--tag")
    p_search.add_argument("--sort")
    p_search.add_argument("--direction", choices=["asc", "desc"])
    p_search.add_argument("--exclude-types", help="Comma-separated item types to exclude.")
    p_search.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_search.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")
    p_search.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_search.add_argument("--since-version", type=int, help="Only items modified since this library version.")

    p_top = sub.add_parser("top", help="List top-level items (excludes child items)")
    p_top.add_argument("--limit", type=int, default=10)
    p_top.add_argument("--start", type=int, default=0)
    p_top.add_argument("--item-type", dest="item_type")
    p_top.add_argument("--q", dest="query")
    p_top.add_argument("--qmode", choices=["titleCreatorYear", "everything"], help="Search mode for --q")
    p_top.add_argument("--include-trashed", action="store_true", help="Include trashed items")
    p_top.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_top.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_top.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_top.add_argument("--collection")
    p_top.add_argument("--tag")
    p_top.add_argument("--sort")
    p_top.add_argument("--direction", choices=["asc", "desc"])
    p_top.add_argument("--exclude-types", help="Comma-separated item types to exclude.")
    p_top.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_top.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")
    p_top.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_top.add_argument("--since-version", type=int, help="Only items modified since this library version.")

    p_trash = sub.add_parser("trash", help="List items in trash")
    p_trash.add_argument("--limit", type=int, default=10)
    p_trash.add_argument("--start", type=int, default=0)
    p_trash.add_argument("--item-type", dest="item_type")
    p_trash.add_argument("--q", dest="query")
    p_trash.add_argument("--qmode", choices=["titleCreatorYear", "everything"], help="Search mode for --q")
    p_trash.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_trash.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_trash.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_trash.add_argument("--collection")
    p_trash.add_argument("--tag")
    p_trash.add_argument("--sort")
    p_trash.add_argument("--direction", choices=["asc", "desc"])
    p_trash.add_argument("--exclude-types", help="Comma-separated item types to exclude.")
    p_trash.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_trash.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")
    p_trash.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_trash.add_argument("--since-version", type=int, help="Only items modified since this library version.")

    p_publications = sub.add_parser("publications", help="List items in user publications")
    p_publications.add_argument("--limit", type=int, default=10)
    p_publications.add_argument("--start", type=int, default=0)
    p_publications.add_argument("--item-type", dest="item_type")
    p_publications.add_argument("--q", dest="query")
    p_publications.add_argument("--qmode", choices=["titleCreatorYear", "everything"], help="Search mode for --q")
    p_publications.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_publications.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_publications.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_publications.add_argument("--collection")
    p_publications.add_argument("--tag")
    p_publications.add_argument("--sort")
    p_publications.add_argument("--direction", choices=["asc", "desc"])
    p_publications.add_argument("--exclude-types", help="Comma-separated item types to exclude.")
    p_publications.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_publications.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")
    p_publications.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_publications.add_argument("--since-version", type=int, help="Only items modified since this library version.")


def _add_write_commands(sub: Any) -> None:
    """Add the subcommands that create, update, or delete library content."""
    p_cnote = sub.add_parser("create-note", help="Create a child note under a parent item")
    p_cnote.add_argument("--parent", required=True, help="Parent item key")
    p_cnote.add_argument("--note", help="HTML body for the note")
    p_cnote.add_argument("--note-file", type=pathlib.Path, help="Path to note text/HTML file")

    p_unote = sub.add_parser("update-note", help="Update an existing note item")
    p_unote.add_argument("--key", required=True)
    p_unote.add_argument("--note", help="HTML body for the note")
    p_unote.add_argument("--note-file", type=pathlib.Path, help="Path to note text/HTML file")

    p_update = sub.add_parser("update", help="Update an item with JSON payload")
    p_update.add_argument("--key", required=True)
    p_update.add_argument("--payload", help="Path to JSON file representing the item data")
    p_update.add_argument("--json", dest="legacy_payload", help="Legacy alias for --payload")
    p_update.add_argument("--patch", action="store_true", help="Send a PATCH request with a partial payload")
    p_update.add_argument("--version", type=int, help="Item version for If-Unmodified-Since-Version (optional)")

    p_delete = sub.add_parser("delete", help="Delete an item")
    p_delete.add_argument("--key", required=True)

    p_create_collection = sub.add_parser("create-collection", help="Create a collection")
    p_create_collection.add_argument("--name", help="Collection name")
    p_create_collection.add_argument("--parent", help="Parent collection key")
    p_create_collection.add_argument("--payload", help="Path to JSON file representing the collection data")
    p_create_collection.add_argument("--json", dest="legacy_payload", help="Legacy alias for --payload")

    p_create_items = sub.add_parser(
        "create-items",
        help="Create one or more items from a JSON array of Zotero item dicts.",
    )
    p_create_items.add_argument(
        "--items-json",
        type=pathlib.Path,
        help="Path to a JSON file containing a list of item dicts (reads stdin if omitted).",
    )
    p_create_items.add_argument(
        "--prepare",
        action="store_true",
        help="Coerce each item through its Zotero item template before create "
             "(drops fields the type doesn't accept; preserves collections/tags).",
    )

    p_update_collection = sub.add_parser("update-collection", help="Update a collection")
    p_update_collection.add_argument("--key", required=True)
    p_update_collection.add_argument("--name", help="Rename the collection")
    p_update_collection.add_argument("--parent", help="Move under a parent collection key")
    p_update_collection.add_argument("--clear-parent", action="store_true", help="Move collection to the top level")
    p_update_collection.add_argument("--payload", help="Path to JSON file representing the collection data")
    p_update_collection.add_argument("--json", dest="legacy_payload", help="Legacy alias for --payload")
    p_update_collection.add_argument("--patch", action="store_true", help="Merge payload/flags into the current collection before updating")
    p_update_collection.add_argument("--version", type=int, help="Collection version for If-Unmodified-Since-Version (optional)")

    p_delete_collection = sub.add_parser("delete-collection", help="Delete a collection")
    p_delete_collection.add_argument("--key", required=True)
    p_delete_collection.add_argument("--version", type=int, help="Collection version for If-Unmodified-Since-Version (optional)")


def _add_export_and_attachment_commands(sub: Any) -> None:
    """Add export, item-template, and attachment upload/download subcommands."""
    p_export = sub.add_parser("export", help="Export items in a Zotero-supported format")
    p_export.add_argument("--key", help="Item key to export (single item)")
    p_export.add_argument("--collection", help="Collection key filter")
    p_export.add_argument("--q", dest="query", help="Search query")
    p_export.add_argument("--item-type", dest="item_type")
    p_export.add_argument("--tag")
    p_export.add_argument("--limit", type=int, default=100)
    p_export.add_argument("--start", type=int, default=0)
    p_export.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_export.add_argument(
        "--export-format",
        help=(
            "Zotero API export format (e.g., bib, bibtex, ris, csljson). "
            "For bibtex/biblatex, auto-adds zkey, in-text, in-text_fallback, "
            "in-text_author1_last, in-text_year, and in-text_title_token. "
            "Use in-text_fallback as the deterministic resolver for automation."
        ),
    )
    p_export.add_argument("--style", help="Citation style (when supported by Zotero API).")
    p_export.add_argument("--preset", help="Export preset shorthand (e.g., bibtex or bib:apa).")
    p_export.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_export.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_export.add_argument("--out", type=pathlib.Path, help="Write output to file instead of stdout.")

    p_template = sub.add_parser("item-template", help="Fetch a blank item template")
    p_template.add_argument("--item-type", required=True, help="Zotero item type (e.g., book, journalArticle, attachment)")
    p_template.add_argument("--link-mode", help="Attachment linkMode (e.g., imported_file, linked_file, imported_url)")

    p_upload = sub.add_parser("upload-attachment", help="Create/upload a file attachment")
    p_upload.add_argument("--path", required=True, type=pathlib.Path, help="Path to local file")
    p_upload.add_argument("--parent", help="Parent item key (optional)")
    p_upload.add_argument("--attachment-key", help="Existing attachment key (skip create)")
    p_upload.add_argument("--link-mode", default="imported_file", help="Attachment linkMode (default: imported_file)")
    p_upload.add_argument("--title", help="Attachment title (defaults to filename)")
    p_upload.add_argument("--content-type", help="Content type (guessed if omitted)")
    p_upload.add_argument("--charset", help="Character set (optional)")
    p_upload.add_argument("--identity-review", type=pathlib.Path, help="JSON visual identity attestation for an image-only PDF")
    p_upload.add_argument("--completeness-review", type=pathlib.Path, help="JSON attestation of a PDF's version and completeness")

    p_update_batch = sub.add_parser("update-batch", help="Batch update items from JSON files")
    p_update_batch.add_argument("--dir", type=pathlib.Path, required=True, help="Directory containing item JSON files")
    p_update_batch.add_argument("--pattern", default="*.json", help="Glob pattern for JSON files (default: *.json)")
    p_update_batch.add_argument("--continue-on-error", action="store_true", help="Continue if a file fails to update")
    p_update_batch.add_argument("--patch", action="store_true", help="Send PATCH requests with partial payloads")
    p_update_batch.add_argument("--backup-dir", type=pathlib.Path, help="Save pre-update item JSON to this directory")
    p_update_batch.add_argument("--rollback-on-error", action="store_true", help="Rollback successful updates if any error occurs")
    p_update_batch.add_argument("--report", type=pathlib.Path, help="Write JSON report to file")

    p_tag_add = sub.add_parser("tag-add", help="Add tags to one or more items")
    p_tag_add.add_argument("--key", help="Single item key")
    p_tag_add.add_argument("--keys", help="Comma-separated item keys")
    p_tag_add.add_argument("--keys-file", type=pathlib.Path, help="File with item keys (one per line)")
    p_tag_add.add_argument("--tags", help="Comma-separated tags to add")
    p_tag_add.add_argument("--tags-file", type=pathlib.Path, help="File with tags (one per line)")
    p_tag_add.add_argument("--report", type=pathlib.Path, help="Write JSON report to file")

    p_tag_remove = sub.add_parser("tag-remove", help="Remove tags from one or more items")
    p_tag_remove.add_argument("--key", help="Single item key")
    p_tag_remove.add_argument("--keys", help="Comma-separated item keys")
    p_tag_remove.add_argument("--keys-file", type=pathlib.Path, help="File with item keys (one per line)")
    p_tag_remove.add_argument("--tags", help="Comma-separated tags to remove")
    p_tag_remove.add_argument("--tags-file", type=pathlib.Path, help="File with tags (one per line)")
    p_tag_remove.add_argument("--report", type=pathlib.Path, help="Write JSON report to file")

    p_download = sub.add_parser("download", help="Download an attachment's stored file")
    p_download.add_argument("--key", required=True, help="Attachment item key")
    p_download.add_argument("--out", required=True, help="Destination path")
    p_download.add_argument("--skip-existing", action="store_true", help="Skip download if file exists (or matches checksum).")


def _add_library_listing_commands(sub: Any) -> None:
    """Add collection, tag, group, and cross-library listing subcommands."""
    p_colls = sub.add_parser("collections", help="List collections")
    p_colls.add_argument("--limit", type=int, default=100)
    p_colls.add_argument("--start", type=int, default=0)
    p_colls.add_argument("--parent", help="Optional parent collection key")
    p_colls.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_colls.add_argument("--since-version", type=int, help="Only collections modified since this library version.")

    p_tags = sub.add_parser("tags", help="List tags")
    p_tags.add_argument("--limit", type=int, default=100)
    p_tags.add_argument("--start", type=int, default=0)
    p_tags.add_argument("--all", action="store_true", help="Fetch all pages (ignores --limit as total cap).")
    p_tags.add_argument("--since-version", type=int, help="Only tags modified since this library version.")

    p_all = sub.add_parser("list-all", help="List items across user + all group libraries (per-library limit).")
    p_all.add_argument("--limit", type=int, default=5, help="Per-library item limit.")
    p_all.add_argument("--start", type=int, default=0, help="Start offset per library.")
    p_all.add_argument("--item-type", dest="item_type")
    p_all.add_argument("--q", dest="query")
    p_all.add_argument("--qmode", choices=["titleCreatorYear", "everything"], help="Search mode for --q")
    p_all.add_argument("--include-trashed", action="store_true", help="Include trashed items")
    p_all.add_argument("--item-keys", help="Comma-separated item keys to include")
    p_all.add_argument("--locale", help="Locale for citation/bibliography formatting")
    p_all.add_argument("--linkwrap", action="store_true", help="Wrap citations/bibliography in links")
    p_all.add_argument("--collection")
    p_all.add_argument("--tag")
    p_all.add_argument("--sort")
    p_all.add_argument("--direction", choices=["asc", "desc"])
    p_all.add_argument("--skip-user", action="store_true", help="Skip user library; only groups.")
    p_all.add_argument("--group-ids", help="Comma-separated group IDs to include (defaults to all groups).")
    p_all.add_argument("--since-version", type=int, help="Only items modified since this library version.")
    p_all.add_argument("--api-format", help="Zotero API format override (e.g., keys, versions, csljson).")
    p_all.add_argument("--api-include", help="Zotero API include parameter (comma-separated).")

    p_lgroups = sub.add_parser("list-groups", help="List groups for the current user")
    p_lgroups.add_argument("--limit", type=int, default=100)
    p_lgroups.add_argument("--start", type=int, default=0)
    p_lgroups.add_argument("--since-version", type=int, help="Only groups modified since this library version.")

    p_missing = sub.add_parser("check-missing-pdfs", help="Count items missing PDFs in a group")
    p_missing.add_argument("--group-id", type=int, required=True)


def _add_translation_commands(sub: Any) -> None:
    """Add the translation-server subcommands (identifier and URL resolution)."""
    p_translate_web = sub.add_parser("translate-web", help="Extract Zotero items from a URL via translation-server.")
    p_translate_web.add_argument("--url", required=True, help="Source URL to translate.")
    p_translate_web.add_argument("--translation-server", help="Translation server base URL.")
    p_translate_web.add_argument("--create-items", action="store_true", help="Create translated items in the current Zotero library.")

    p_translate_search = sub.add_parser("translate-search", help="Search/resolve identifiers via translation-server.")
    p_translate_search.add_argument("--query", required=True, help="Identifier query (DOI/PMID/ISBN/URL/etc).")
    p_translate_search.add_argument("--translation-server", help="Translation server base URL.")
    p_translate_search.add_argument("--create-items", action="store_true", help="Create translated items in the current Zotero library.")

    p_translate_import = sub.add_parser("translate-import", help="Import a reference file via translation-server.")
    p_translate_import.add_argument("--path", required=True, type=pathlib.Path, help="Path to source file (RIS/BibTeX/etc).")
    p_translate_import.add_argument("--translation-server", help="Translation server base URL.")
    p_translate_import.add_argument("--create-items", action="store_true", help="Create translated items in the current Zotero library.")

    p_translate_export = sub.add_parser("translate-export", help="Export Zotero items through translation-server.")
    p_translate_export.add_argument("--key", help="Single item key.")
    p_translate_export.add_argument("--keys", help="Comma-separated item keys.")
    p_translate_export.add_argument("--keys-file", type=pathlib.Path, help="File with item keys (one per line).")
    p_translate_export.add_argument(
        "--format",
        required=True,
        dest="export_format",
        help=(
            "Target export format (e.g., bibtex, ris). "
            "For bibtex/biblatex, auto-adds zkey, in-text, in-text_fallback, "
            "in-text_author1_last, in-text_year, and in-text_title_token. "
            "Use in-text_fallback as the deterministic resolver for automation."
        ),
    )
    p_translate_export.add_argument("--translation-server", help="Translation server base URL.")

    p_watch = sub.add_parser("watch", help="Poll library version and report changes.")
    p_watch.add_argument("--interval", type=float, default=10.0, help="Polling interval in seconds.")
    p_watch.add_argument("--since-version", type=int, help="Starting library version (defaults to current version).")
    p_watch.add_argument("--max-events", type=int, help="Stop after this many change events.")
    p_watch.add_argument("--no-keys", action="store_true", help="Do not fetch changed item keys for each event.")

    p_cite = sub.add_parser("cite", help="Render citations/bibliography for Zotero items.")
    p_cite.add_argument("--key", help="Single item key.")
    p_cite.add_argument("--keys", help="Comma-separated item keys.")
    p_cite.add_argument("--keys-file", type=pathlib.Path, help="File with item keys (one per line).")
    p_cite.add_argument("--mode", choices=["bibliography", "citation"], default="bibliography")
    p_cite.add_argument("--style", help="CSL style id.")
    p_cite.add_argument("--locale", help="Locale code (e.g., en-US).")
    p_cite.add_argument("--linkwrap", action="store_true", help="Wrap generated output links when supported.")

    p_thealth = sub.add_parser("translator-health", help="Check translation-server health endpoint.")
    p_thealth.add_argument("--translation-server", help="Translation server base URL.")

    p_ttest = sub.add_parser("translator-test", help="Run URL translation smoke tests.")
    p_ttest.add_argument("--url", help="Single URL to test.")
    p_ttest.add_argument("--urls-file", type=pathlib.Path, help="File of URLs to test (one per line).")
    p_ttest.add_argument("--translation-server", help="Translation server base URL.")
    p_ttest.add_argument("--stop-on-error", action="store_true", help="Stop after first failing URL.")


def _add_schema_and_maintenance_commands(sub: Any) -> None:
    """Add schema sync/validation, signed sharing, linting, and index search."""
    p_schema_sync = sub.add_parser("schema-sync", help="Download and cache Zotero schema JSON.")
    p_schema_sync.add_argument("--schema-url", default="https://api.zotero.org/schema", help="Schema URL.")
    p_schema_sync.add_argument("--out", type=pathlib.Path, default=default_schema_path(), help="Destination schema path.")

    p_schema_validate = sub.add_parser("schema-validate", help="Validate an item payload against cached Zotero schema.")
    p_schema_validate.add_argument("--payload", required=True, type=pathlib.Path, help="Path to item JSON payload.")
    p_schema_validate.add_argument("--schema", type=pathlib.Path, default=default_schema_path(), help="Schema file path.")

    p_share = sub.add_parser("share-attachment", help="Generate an expiring signed attachment URL.")
    p_share.add_argument("--key", required=True, help="Attachment item key.")
    p_share.add_argument("--base-url", default=os.environ.get("ATTACHMENT_PROXY_BASE_URL"), help="Attachment proxy base URL.")
    p_share.add_argument("--secret", default=os.environ.get("ATTACHMENT_PROXY_SECRET"), help="HMAC signing secret.")
    p_share.add_argument("--expires-in", type=int, default=3600, help="Seconds until link expiration.")

    p_tlint = sub.add_parser("translator-lint", help="Lint Zotero translator JS metadata blocks.")
    p_tlint.add_argument("--path", required=True, type=pathlib.Path, help="Translator file or directory.")
    p_tlint.add_argument("--pattern", default="*.js", help="Glob pattern when --path is a directory.")

    p_search_fulltext = sub.add_parser("search-fulltext", help="Search local full-text index.")
    p_search_fulltext.add_argument("--q", required=True, help="FTS query.")
    p_search_fulltext.add_argument("--limit", type=int, default=20, help="Max results.")
    p_search_fulltext.add_argument("--index-path", type=pathlib.Path, default=default_fulltext_index_path(), help="Full-text index path.")

    # DB commands


def _add_local_db_commands(sub: Any) -> None:
    """Add subcommands that read the local zotero.sqlite file instead of the API."""
    sub.add_parser("tables", help="List Zotero tables.")

    dump = sub.add_parser("dump", help="Dump a table.")
    dump.add_argument("--table", required=True, help="Table name.")
    dump.add_argument("--limit", type=int, default=50, help="Row limit (0 for all).")
    dump.add_argument("--where", help="SQL WHERE clause (without 'WHERE').")
    dump.add_argument("--order", help="SQL ORDER BY clause (without 'ORDER BY').")

    item = sub.add_parser("item", help="Show an item with fields/tags/notes/attachments.")
    item.add_argument("--key", required=True, help="Zotero item key.")

    attachments = sub.add_parser("attachments", help="List attachments for an item.")
    attachments.add_argument("--key", required=True, help="Zotero item key.")

    settings = sub.add_parser("settings", help="Show Zotero settings table.")
    settings.add_argument("--key", help="Optional key filter substring.")

    search_local = sub.add_parser("search-local", help="Search local Zotero DB (fields/notes).")
    search_local.add_argument("--q", required=True, help="Search query")
    search_local.add_argument("--limit", type=int, default=50, help="Max results")
    search_local.add_argument("--fields", help="Comma-separated fields to search (default: title,abstractNote,publicationTitle).")
    search_local.add_argument("--include-notes", action="store_true", help="Search in item notes")
    search_local.add_argument("--keys-only", action="store_true", help="Return unique keys only")

    export_notes = sub.add_parser("export-notes-md", help="Export item notes as Markdown.")
    export_notes.add_argument("--key", required=True, help="Parent Zotero item key.")
    export_notes.add_argument("--out", required=True, type=pathlib.Path, help="Output path (file or directory when --split).")
    export_notes.add_argument("--split", action="store_true", help="Write one Markdown file per note.")

    index_fulltext = sub.add_parser("index-fulltext", help="Build/update full-text index from local attachments.")
    index_fulltext.add_argument("--index-path", type=pathlib.Path, default=default_fulltext_index_path(), help="Full-text index path.")
    index_fulltext.add_argument("--overwrite", action="store_true", help="Rebuild index from scratch.")
    index_fulltext.add_argument("--parent-key", help="Optional parent item key filter.")
    index_fulltext.add_argument("--max-pages", type=int, default=20, help="Max PDF pages to extract per file.")
    index_fulltext.add_argument("--chars", type=int, default=250000, help="Max chars per indexed document.")


def _add_project_commands(sub: Any) -> None:
    """Add project-scoped refs export and metadata audit subcommands."""
    project_choices = list_projects() or None
    p_refs = sub.add_parser(
        "refs-export",
        help="Export a registered project's literature collection to its refs bib",
    )
    p_refs.add_argument(
        "--project",
        required=True,
        choices=project_choices,
        help="Registered project alias.",
    )
    p_refs.add_argument(
        "--arm",
        choices=("r", "c", "both"),
        default="both",
        help="Library arm for split projects (default: explicit r+c union).",
    )
    refs_mode = p_refs.add_mutually_exclusive_group()
    refs_mode.add_argument(
        "--apply",
        action="store_true",
        help="Write the bib file (default is dry-run stats only).",
    )
    refs_mode.add_argument(
        "--check",
        action="store_true",
        help="Compare a fresh deterministic export with the bib and fail if stale.",
    )
    p_refs.add_argument(
        "--force",
        action="store_true",
        help="Overwrite even when the existing bib header belongs to another project.",
    )

    p_audit = sub.add_parser(
        "lib-audit",
        help="Read-only metadata quality audit for a registered project collection",
    )
    p_audit.add_argument(
        "--project",
        required=True,
        choices=project_choices,
        help="Registered project alias.",
    )
    p_audit.add_argument(
        "--arm",
        choices=("r", "c", "both"),
        default="both",
        help="Library arm for split projects (default: explicit r+c union).",
    )
    p_audit.add_argument(
        "--json",
        action="store_true",
        help="Emit full JSON report (default is a short markdown summary).",
    )
    p_audit.add_argument(
        "--fail-on",
        action="append",
        default=[],
        metavar="KIND",
        help=(
            "Exit non-zero when the audit reports this finding kind "
            "(repeatable). Use KIND=any to fail on any finding. "
            "Example: --fail-on non_bare_doi"
        ),
    )

    p_status = sub.add_parser(
        "lib-status",
        help="Read-only 'lib status roll-up (PDF/abstract/DOI coverage) for a project",
    )
    p_status.add_argument(
        "--project",
        required=True,
        choices=project_choices,
        help="Registered project alias.",
    )
    p_status.add_argument(
        "--arm",
        choices=("r", "c", "both"),
        default="both",
        help="Library arm for split projects (default: explicit r+c union).",
    )
    p_status.add_argument(
        "--json",
        action="store_true",
        help="Emit full JSON report (default is a short markdown summary).",
    )
    p_status.add_argument(
        "--no-audit",
        action="store_true",
        help="Skip nesting lib-audit counts (faster; coverage table only).",
    )


def _add_ai_commands(sub: Any) -> None:
    """Add the optional OpenAI-backed review and analysis subcommands."""
    review_path = sub.add_parser("review-path", help="Review a local Zotero library/collection path and attached PDFs.")
    review_path.add_argument("--path", required=True, help="Path like /My Library/... or /Group Libraries/<group>/...")
    review_path.add_argument("--max-pages", type=int, default=0, help="Max PDF pages to extract per file (0 = all pages).")
    review_path.add_argument("--chars", type=int, default=0, help="Max chars to extract per PDF (0 = no limit).")
    review_path.add_argument("--preview-chars", type=int, default=300, help="Preview chars to keep per PDF in the report.")
    review_path.add_argument("--no-recursive", action="store_true", help="Do not include descendant collections.")
    review_path.add_argument("--out", type=pathlib.Path, help="Write JSON report to file.")

    repair_report = sub.add_parser("repair-report", help="Repair issues identified by a review-path report.")
    repair_report.add_argument("--report", required=True, type=pathlib.Path, help="Path to a JSON report generated by review-path.")
    repair_report.add_argument("--skip-broken-pdfs", action="store_true", help="Do not repair broken duplicate PDF attachments.")
    repair_report.add_argument("--skip-missing-creators", action="store_true", help="Do not repair items missing creators.")
    repair_report.add_argument("--no-institution-author", action="store_true", help="Do not infer a corporate author from the report institution field.")
    repair_report.add_argument("--out", type=pathlib.Path, help="Write JSON repair results to file.")

    # Analysis commands
    analyze_text = sub.add_parser("analyze-text", help="Analyze textual fields/notes of an item.")
    analyze_text.add_argument("--key", required=True, help="Zotero item key.")
    analyze_text.add_argument("--chunk-size", type=int, default=12000, help="Max chars per chunk sent to the model.")

    analyze_pdf = sub.add_parser("analyze-pdf", help="Analyze a PDF attachment of an item.")
    analyze_pdf.add_argument("--key", required=True, help="Zotero item key.")
    analyze_pdf.add_argument("--attachment-key", help="Specific attachment key to use.")
    analyze_pdf.add_argument("--attachment-index", type=int, help="Index among PDF attachments (1-based preferred; 0-based accepted).")
    analyze_pdf.add_argument("--max-pages", type=int, help="Limit pages read from PDF.")
    analyze_pdf.add_argument("--chars", type=int, help="Limit characters extracted from PDF.")
    analyze_pdf.add_argument("--chunk-size", type=int, default=12000, help="Max chars per chunk sent to the model.")
    analyze_pdf.add_argument("--cache-dir", type=pathlib.Path, help="Directory for cached PDF text.")
    analyze_pdf.add_argument("--no-cache", action="store_true", help="Disable PDF text caching.")

    analyze_file = sub.add_parser("analyze-file", help="Analyze an arbitrary text/PDF file.")
    analyze_file.add_argument("--path", required=True, type=pathlib.Path, help="Path to file.")
    analyze_file.add_argument("--max-pages", type=int, help="Limit pages for PDF.")
    analyze_file.add_argument("--chars", type=int, help="Limit characters read.")
    analyze_file.add_argument("--chunk-size", type=int, default=12000, help="Max chars per chunk sent to the model.")
    analyze_file.add_argument("--cache-dir", type=pathlib.Path, help="Directory for cached extracted text.")
    analyze_file.add_argument("--no-cache", action="store_true", help="Disable caching for extracted text.")

    sub.add_parser("models", help="List model aliases and profiles.")


def _add_research_tool_commands(sub: Any) -> None:
    """Add TeX/Zotero research tool subcommands (translate, fuzzy, quotes, fractal)."""
    p_trans = sub.add_parser(
        "translate-citations",
        help="Translate author-year in-text citations recursively across .tex files into LaTeX/.bib",
    )
    p_trans.add_argument("--path", required=True, type=pathlib.Path, help="Root .tex/.moade/.md/.txt file.")
    p_trans.add_argument("--bib", action="append", type=pathlib.Path, help="Explicit .bib file(s) (repeatable).")
    p_trans.add_argument("--apply", action="store_true", help="Write converted citations back to disk (default: preview only).")
    p_trans.add_argument("--parencite-cmd", default="parencite", help="LaTeX command for parenthetical citations.")
    p_trans.add_argument("--textcite-cmd", default="textcite", help="LaTeX command for narrative citations.")
    p_trans.add_argument("--zotero-fallback", action="store_true", help="Query Zotero Web API for unresolved citations.")
    p_trans.add_argument("--append-bib", type=pathlib.Path, help="Append newly resolved Zotero BibTeX entries here when --apply is set.")

    p_fuzzy = sub.add_parser(
        "fuzzy-search",
        help="Fuzzy-search Zotero and/or .bib files for citations, notes, and quotes matching a passage",
    )
    p_fuzzy.add_argument("--text", help="Inline passage text (or pass --text-file / stdin).")
    p_fuzzy.add_argument("--text-file", type=pathlib.Path, help="File containing passage/section text.")
    p_fuzzy.add_argument("--bib", action="append", type=pathlib.Path, help="Additional .bib file(s) to include.")
    p_fuzzy.add_argument("--collection", help="Optional Zotero collection key filter.")
    p_fuzzy.add_argument("--limit", type=int, default=15, help="Maximum matches to return.")
    p_fuzzy.add_argument("--min-score", type=float, default=4.0, help="Minimum relevance score threshold.")
    p_fuzzy.add_argument("--no-local-db", action="store_true", help="Skip local zotero.sqlite lookup.")
    p_fuzzy.add_argument("--out", type=pathlib.Path, help="Optional .txt output path.")

    p_quotes = sub.add_parser(
        "quotes-report",
        help="Generate a quotes and notes research report in .tex or .log format",
    )
    p_quotes.add_argument("--q", help="Optional topic query to filter items and notes.")
    p_quotes.add_argument("--keys", help="Comma-separated Zotero item keys.")
    p_quotes.add_argument("--bib", action="append", type=pathlib.Path, help="Additional .bib file(s).")
    p_quotes.add_argument("--collection", help="Optional Zotero collection key filter.")
    p_quotes.add_argument("--limit", type=int, default=50, help="Maximum items to inspect.")
    p_quotes.add_argument("--report-format", choices=["tex", "log"], default="tex", help="Output report format (.tex or .log).")
    p_quotes.add_argument("--title", help="Custom report title.")
    p_quotes.add_argument("--no-local-db", action="store_true", help="Skip local zotero.sqlite lookup.")
    p_quotes.add_argument("--out", type=pathlib.Path, help="Write report to file.")

    p_fractal = sub.add_parser(
        "fractal-search",
        help="Multi-scale recursive ('fractal') search across Zotero / bibliography records",
    )
    p_fractal.add_argument("--q", required=True, help="Search query or concept prompt.")
    p_fractal.add_argument("--bib", action="append", type=pathlib.Path, help="Additional .bib file(s).")
    p_fractal.add_argument("--collection", help="Optional Zotero collection key filter.")
    p_fractal.add_argument("--depth", type=int, default=3, help="Maximum fractal decomposition depth (1..5).")
    p_fractal.add_argument("--branching", type=int, default=3, help="Target branching factor per scale.")
    p_fractal.add_argument("--min-cluster", type=int, default=4, help="Minimum items needed to split a node.")
    p_fractal.add_argument("--limit", type=int, default=30, help="Maximum records in macro neighborhood.")
    p_fractal.add_argument("--report-format", choices=["txt", "tex"], default="txt", help="Report format (.txt or .tex).")
    p_fractal.add_argument("--no-local-db", action="store_true", help="Skip local zotero.sqlite lookup.")
    p_fractal.add_argument("--out", type=pathlib.Path, help="Write report to file.")


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    """Parse command-line arguments.

    Args:
        argv: Argument list; defaults to `sys.argv[1:]`.

    Returns:
        The parsed namespace, with `command` naming the chosen subcommand.
    """
    if argv is None:
        argv = sys.argv[1:]
    argv = _hoist_global_flags(argv)

    parser = argparse.ArgumentParser(
        description="Unified Zotero helper (web API + local DB + AI analysis)."
    )
    _add_global_options(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    # Grouped by what the commands touch, in the order the README describes.
    _add_read_commands(sub)
    _add_write_commands(sub)
    _add_export_and_attachment_commands(sub)
    _add_library_listing_commands(sub)
    _add_translation_commands(sub)
    _add_schema_and_maintenance_commands(sub)
    _add_local_db_commands(sub)
    _add_project_commands(sub)
    _add_ai_commands(sub)
    _add_research_tool_commands(sub)

    return parser.parse_args(argv)
