"""Handlers for every Web API subcommand.

Dispatched by name from `COMMAND_HANDLERS` in `cli.main`."""

from __future__ import annotations

import argparse
import json
import mimetypes
import pathlib
import sys
import time
from collections.abc import Callable
from typing import Any, Optional

from ..api import ZoteroAPIClient, is_json_like_format, paginate_all, paginate_api_results
from ..bibexport import (
    augment_bib_text_with_custom_fields,
    build_bib_custom_field_map,
    collect_export_keys,
    collect_item_data_by_keys,
    export_text_by_keys,
    export_via_zotero_api,
    is_translation_server_unavailable,
    sort_bib_entries_alphabetically,
    supports_custom_bib_fields,
)
from ..local_access import (
    attach_file_local,
    get_local_item,
    is_web_access_failure,
    probe_local_access,
    search_local_items,
    web_failure_summary,
)
from ..models import safe_str_coerce
from ..pdf import hash_file_md5
from .. import pdf_guard as _pdf_guard
from ..runtime import ensure_http_dependencies, requests
from ..translate import (
    normalize_translated_items,
    parse_local_reference_items,
    prepare_item_for_create,
    resolve_translation_server_url,
    translation_server_request,
)
from ..util import (
    build_collection_data,
    collect_values,
    derive_update_payload,
    extract_item_data,
    normalize_limit,
    parse_comma_separated_ints,
    parse_comma_separated_str,
    parse_exclude_types,
    resolve_export_params,
    resolve_note_body,
)
from .output import print_dry_run, print_output, resolve_output_format


def _cmd_info(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `info` subcommand."""
    fmt = resolve_output_format(args, default="json")
    if client is None:
        print_output(
            {
                "library_type": args.library_type,
                "library_id": args.library_id,
                "dry_run": True,
            },
            fmt,
        )
    else:
        print_output({"library_type": client.library_type, "library_id": client.library_id}, fmt)


def _cmd_list(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle `list`, `recent`, `search`, `top`, `trash`, `publications` (they share one implementation)."""
    exclude = parse_exclude_types(args.exclude_types)
    # When using --all with --exclude-types, defer client-side filtering
    # until after pagination completes. Otherwise, filtered batch sizes
    # may be smaller than the page size, causing paginate_all to stop early.
    deferred_exclude = None
    if getattr(args, "all", False) and exclude:
        deferred_exclude = exclude
        exclude = None
    api_format = getattr(args, "api_format", None)
    api_include = getattr(args, "api_include", None)
    limit = normalize_limit(args.limit, api_format)
    if args.dry_run:
        details = {
            "limit": limit,
            "start": args.start,
            "exclude_types": exclude,
            "since_version": getattr(args, "since_version", None),
        }
        if args.command != "recent":
            details.update({
                "item_type": getattr(args, "item_type", None),
                "query": getattr(args, "query", None),
                "qmode": getattr(args, "qmode", None),
                "collection": getattr(args, "collection", None),
                "tag": getattr(args, "tag", None),
                "sort": getattr(args, "sort", None),
                "direction": getattr(args, "direction", None),
                "item_keys": getattr(args, "item_keys", None),
            })
        if args.command == "recent":
            details["item_keys"] = getattr(args, "item_keys", None)
            details["include_trashed"] = getattr(args, "include_trashed", False)
        else:
            details["include_trashed"] = getattr(args, "include_trashed", False)
        details["api_format"] = api_format
        details["api_include"] = api_include
        details["locale"] = getattr(args, "locale", None)
        details["linkwrap"] = getattr(args, "linkwrap", False)
        details["all"] = getattr(args, "all", False)
        if args.command == "search":
            details["q"] = args.q
        print_dry_run(args.command, details)
        return

    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")

    item_keys = parse_comma_separated_str(getattr(args, "item_keys", None))
    def fetch_fn(limit: int, start: int):
        if args.command == "list":
            return client.list_items(
                limit=limit, start=start, item_type=getattr(args, "item_type", None),
                query=getattr(args, "query", None), collection=getattr(args, "collection", None),
                tag=getattr(args, "tag", None), sort=getattr(args, "sort", None),
                direction=getattr(args, "direction", None), exclude_types=exclude,
                since_version=getattr(args, "since_version", None),
                api_format=api_format, api_include=api_include,
                qmode=getattr(args, "qmode", None),
                include_trashed=getattr(args, "include_trashed", False),
                item_keys=item_keys,
                locale=getattr(args, "locale", None),
                linkwrap=getattr(args, "linkwrap", False),
            )
        if args.command == "recent":
            return client.list_items(
                limit=limit, start=start, item_type=getattr(args, "item_type", None),
                collection=getattr(args, "collection", None), tag=getattr(args, "tag", None),
                sort="dateModified", direction="desc", exclude_types=exclude,
                since_version=getattr(args, "since_version", None),
                api_format=api_format, api_include=api_include,
                include_trashed=getattr(args, "include_trashed", False),
                item_keys=item_keys,
                locale=getattr(args, "locale", None),
                linkwrap=getattr(args, "linkwrap", False),
            )
        if args.command == "top":
            return client.list_top_items(
                limit=limit, start=start, item_type=getattr(args, "item_type", None),
                query=getattr(args, "query", None), collection=getattr(args, "collection", None),
                tag=getattr(args, "tag", None), sort=getattr(args, "sort", None),
                direction=getattr(args, "direction", None), exclude_types=exclude,
                since_version=getattr(args, "since_version", None),
                api_format=api_format, api_include=api_include,
                qmode=getattr(args, "qmode", None),
                item_keys=item_keys,
                locale=getattr(args, "locale", None),
                linkwrap=getattr(args, "linkwrap", False),
            )
        if args.command == "trash":
            return client.list_trash_items(
                limit=limit, start=start, item_type=getattr(args, "item_type", None),
                query=getattr(args, "query", None), collection=getattr(args, "collection", None),
                tag=getattr(args, "tag", None), sort=getattr(args, "sort", None),
                direction=getattr(args, "direction", None), exclude_types=exclude,
                since_version=getattr(args, "since_version", None),
                api_format=api_format, api_include=api_include,
                qmode=getattr(args, "qmode", None),
                item_keys=item_keys,
                locale=getattr(args, "locale", None),
                linkwrap=getattr(args, "linkwrap", False),
            )
        if args.command == "publications":
            return client.list_publications_items(
                limit=limit, start=start, item_type=getattr(args, "item_type", None),
                query=getattr(args, "query", None), collection=getattr(args, "collection", None),
                tag=getattr(args, "tag", None), sort=getattr(args, "sort", None),
                direction=getattr(args, "direction", None), exclude_types=exclude,
                since_version=getattr(args, "since_version", None),
                api_format=api_format, api_include=api_include,
                qmode=getattr(args, "qmode", None),
                item_keys=item_keys,
                locale=getattr(args, "locale", None),
                linkwrap=getattr(args, "linkwrap", False),
            )
        return client.search(
            args.q, limit=limit, start=start, collection=getattr(args, "collection", None),
            tag=getattr(args, "tag", None), sort=getattr(args, "sort", None),
            direction=getattr(args, "direction", None), exclude_types=exclude,
            since_version=getattr(args, "since_version", None),
            api_format=api_format, api_include=api_include,
            qmode=getattr(args, "qmode", None),
            include_trashed=getattr(args, "include_trashed", False),
            item_keys=item_keys,
            locale=getattr(args, "locale", None),
            linkwrap=getattr(args, "linkwrap", False),
        )

    try:
        if getattr(args, "all", False):
            items = paginate_api_results(fetch_fn, limit=limit, start=args.start, api_format=api_format)
        else:
            items = fetch_fn(limit, args.start)
    except Exception as exc:  # noqa: BLE001 - intentional web→local gate
        if args.command != "search" or not is_web_access_failure(exc):
            raise
        items = search_local_items(
            args.q,
            limit=limit,
            db_path=getattr(args, "db_path", None),
            library_type=getattr(client, "library_type", "user"),
            library_id=getattr(client, "library_id", None),
        )
        print(
            f"zot: Web API search failed ({web_failure_summary(exc)}); "
            "fell back to local zotero.sqlite.",
            file=sys.stderr,
        )
    # Apply deferred exclude_types filter after pagination is complete.
    if deferred_exclude and isinstance(items, list):
        excluded_set = set(deferred_exclude)
        items = [it for it in items if it.get("data", {}).get("itemType") not in excluded_set]
    fmt = resolve_output_format(args, default="json", api_format=api_format)
    print_output(items, fmt)


def _cmd_get(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `get` subcommand."""
    if args.dry_run:
        print_dry_run("get", {"key": args.key})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    try:
        item_obj = client.get_item(args.key)
    except Exception as exc:  # noqa: BLE001
        if not is_web_access_failure(exc):
            raise
        item_obj = get_local_item(args.key, db_path=getattr(args, "db_path", None))
        item_obj["fallback"] = "local-db"
        item_obj["web_error"] = web_failure_summary(exc)
        print(
            f"zot: Web API get failed ({web_failure_summary(exc)}); "
            "fell back to local zotero.sqlite.",
            file=sys.stderr,
        )
    fmt = resolve_output_format(args, default="json")
    print_output(item_obj, fmt)


def _cmd_notes(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the ``notes`` subcommand without skipping notes after attachments.

    Zotero pages a parent's *raw* children, not its filtered notes.  When a
    caller asks for all notes, page raw children first and filter only after
    pagination so an attachment-heavy first page cannot terminate early.
    """
    if args.dry_run:
        print_dry_run(
            "notes",
            {"parent": args.parent, "limit": args.limit, "start": args.start, "all": args.all},
        )
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")

    limit = normalize_limit(args.limit)
    if args.all:
        children = paginate_all(
            lambda limit, start: client.list_children(
                args.parent, limit=limit, start=start
            ),
            limit=limit,
            start=args.start,
        )
        notes = [
            item
            for item in children
            if item.get("data", {}).get("itemType") == "note"
        ]
    else:
        notes = client.list_notes(args.parent, limit=limit, start=args.start)
    fmt = resolve_output_format(args, default="json")
    print_output(notes, fmt)


def _cmd_create_note(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `create-note` subcommand."""
    note_body = resolve_note_body(getattr(args, "note", None), getattr(args, "note_file", None))
    if args.dry_run:
        print_dry_run("create-note", {"parent": args.parent, "note": note_body})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    note = client.create_note(args.parent, note_body)
    fmt = resolve_output_format(args, default="json")
    print_output(note, fmt)


def _cmd_update_note(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `update-note` subcommand."""
    note_body = resolve_note_body(getattr(args, "note", None), getattr(args, "note_file", None))
    if args.dry_run:
        print_dry_run("update-note", {"key": args.key, "note": note_body})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    note = client.update_note(args.key, note_body)
    fmt = resolve_output_format(args, default="json")
    print_output(note, fmt)


def _cmd_update(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `update` subcommand."""
    payload_path = getattr(args, "payload", None) or getattr(args, "legacy_payload", None)
    if not payload_path:
        raise SystemExit("Update requires --payload <file> (or legacy --json <file>).")
    if args.dry_run:
        print_dry_run("update", {"key": args.key, "payload": str(payload_path), "patch": args.patch})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    payload = json.loads(pathlib.Path(payload_path).read_text())
    item_data = extract_item_data(payload)
    if args.patch:
        updated = client.patch_item(args.key, item_data, version=getattr(args, "version", None))
    else:
        updated = client.update_item(args.key, item_data, version=getattr(args, "version", None))
    fmt = resolve_output_format(args, default="json")
    print_output(updated, fmt)


def _cmd_delete(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `delete` subcommand."""
    if args.dry_run:
        print_dry_run("delete", {"key": args.key})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    client.delete_item(args.key)
    fmt = resolve_output_format(args, default="json")
    print_output({"deleted": args.key}, fmt)


def _cmd_create_collection(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `create-collection` subcommand."""
    payload_path = getattr(args, "payload", None) or getattr(args, "legacy_payload", None)
    payload = None
    if payload_path:
        payload = json.loads(pathlib.Path(payload_path).read_text(encoding="utf-8"))
    collection_data = build_collection_data(
        payload=payload,
        name=getattr(args, "name", None),
        parent=getattr(args, "parent", None),
    )
    if not collection_data.get("name"):
        raise SystemExit("Create collection requires --name or a payload containing 'name'.")
    if args.dry_run:
        print_dry_run(
            "create-collection",
            {
                "name": collection_data.get("name"),
                "parent": collection_data.get("parentCollection"),
                "payload": str(payload_path) if payload_path else None,
            },
        )
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    created = client.create_collection(collection_data)
    fmt = resolve_output_format(args, default="json")
    print_output(created, fmt)


def _cmd_create_items(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `create-items` subcommand."""
    if args.items_json:
        raw_items = pathlib.Path(args.items_json).read_text(encoding="utf-8")
    else:
        raw_items = sys.stdin.read()
    items_payload = json.loads(raw_items or "[]")
    if isinstance(items_payload, dict):
        items_payload = [items_payload]
    if not isinstance(items_payload, list):
        raise SystemExit("create-items expects a JSON array of item objects.")
    if args.dry_run:
        print_dry_run("create-items", {"count": len(items_payload)})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    created_items: list[dict[str, Any]] = []
    item_errors: list[dict[str, Any]] = []
    for raw_item in items_payload:
        data = extract_item_data(raw_item)
        if not isinstance(data, dict):
            item_errors.append({"error": "item is not a JSON object", "item": raw_item})
            continue
        payload = data
        if getattr(args, "prepare", False):
            payload = prepare_item_for_create(client, data)
            # prepare keeps only template fields; re-assert membership/tags.
            for field_name in ("collections", "tags"):
                if data.get(field_name) and not payload.get(field_name):
                    payload[field_name] = data[field_name]
        try:
            created_items.append(client.create_item(payload))
        except Exception as exc:  # noqa: BLE001
            item_errors.append(
                {"error": str(exc), "title": str(data.get("title", ""))[:80]}
            )
    report = {
        "created_count": len(created_items),
        "error_count": len(item_errors),
        "created": created_items,
        "errors": item_errors,
    }
    fmt = resolve_output_format(args, default="json")
    print_output(report, fmt)


def _cmd_update_collection(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `update-collection` subcommand."""
    payload_path = getattr(args, "payload", None) or getattr(args, "legacy_payload", None)
    payload = None
    if payload_path:
        payload = json.loads(pathlib.Path(payload_path).read_text(encoding="utf-8"))
    if payload is None and getattr(args, "name", None) is None and getattr(args, "parent", None) is None and not getattr(args, "clear_parent", False):
        raise SystemExit(
            "Update collection requires --payload <file> (or legacy --json <file>) "
            "or one of --name/--parent/--clear-parent."
        )
    collection_data = build_collection_data(
        payload=payload,
        name=getattr(args, "name", None),
        parent=getattr(args, "parent", None),
        clear_parent=getattr(args, "clear_parent", False),
    )
    use_patch = bool(
        getattr(args, "patch", False)
        or getattr(args, "name", None) is not None
        or getattr(args, "parent", None) is not None
        or getattr(args, "clear_parent", False)
        or payload is None
    )
    if args.dry_run:
        print_dry_run(
            "update-collection",
            {
                "key": args.key,
                "payload": str(payload_path) if payload_path else None,
                "patch": use_patch,
                "name": getattr(args, "name", None),
                "parent": collection_data.get("parentCollection"),
                "version": getattr(args, "version", None),
            },
        )
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    if use_patch:
        updated = client.patch_collection(args.key, collection_data, version=getattr(args, "version", None))
    else:
        updated = client.update_collection(args.key, collection_data, version=getattr(args, "version", None))
    fmt = resolve_output_format(args, default="json")
    print_output(updated, fmt)


def _cmd_delete_collection(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `delete-collection` subcommand."""
    if args.dry_run:
        print_dry_run("delete-collection", {"key": args.key, "version": getattr(args, "version", None)})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    client.delete_collection(args.key, version=getattr(args, "version", None))
    fmt = resolve_output_format(args, default="json")
    print_output({"deleted": args.key}, fmt)


def _cmd_export(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `export` subcommand."""
    export_format, style = resolve_export_params(args)
    add_custom_bib_fields = supports_custom_bib_fields(export_format)
    params: dict[str, Any] = {"format": export_format}
    if getattr(args, "collection", None):
        params["collection"] = args.collection
    if getattr(args, "query", None):
        params["q"] = args.query
    if getattr(args, "item_type", None):
        params["itemType"] = args.item_type
    if getattr(args, "tag", None):
        params["tag"] = args.tag
    if style:
        params["style"] = style
    if getattr(args, "locale", None):
        params["locale"] = args.locale
    if getattr(args, "linkwrap", False):
        params["linkwrap"] = 1

    if args.dry_run:
        limit = normalize_limit(args.limit, export_format)
        details = {"key": args.key, "params": params, "limit": limit, "start": args.start, "all": args.all}
        print_dry_run("export", details)
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    limit = normalize_limit(args.limit, export_format)

    if not is_json_like_format(export_format):
        keys = collect_export_keys(
            client,
            key=getattr(args, "key", None),
            limit=limit,
            start=args.start,
            fetch_all_pages=getattr(args, "all", False),
            collection=getattr(args, "collection", None),
            query=getattr(args, "query", None),
            item_type=getattr(args, "item_type", None),
            tag=getattr(args, "tag", None),
        )
        export_keys = keys
        custom_fields_by_key: dict[str, dict[str, str]] = {}
        if add_custom_bib_fields:
            item_data_by_key = collect_item_data_by_keys(client, keys)
            export_keys, custom_fields_by_key = build_bib_custom_field_map(keys, item_data_by_key)
        data = export_text_by_keys(
            client,
            keys=export_keys,
            params=params,
            batch_size=1 if add_custom_bib_fields else 50,
        )
        if add_custom_bib_fields and isinstance(data, str):
            data = augment_bib_text_with_custom_fields(
                data,
                ordered_keys=export_keys,
                fields_by_key=custom_fields_by_key,
            )
    elif args.key:
        url = f"{client.base}/items/{args.key}"
        resp = client.session.get(url, params=params, timeout=client.timeout)
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError:
            data = resp.text
    else:
        url = f"{client.base}/items"

        def fetch_page(limit: int, start: int) -> Any:
            page_params = dict(params)
            page_params["limit"] = limit
            page_params["start"] = start
            resp = client.session.get(url, params=page_params, timeout=client.timeout)
            resp.raise_for_status()
            try:
                return resp.json()
            except ValueError:
                return resp.text

        data = paginate_api_results(fetch_page, limit=limit, start=args.start, api_format=export_format) if args.all else fetch_page(limit, args.start)

    if add_custom_bib_fields and isinstance(data, str):
        data = sort_bib_entries_alphabetically(data)
        data = client.prepend_bib_library_title(data)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, (dict, list)):
            args.out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        else:
            args.out.write_text(str(data), encoding="utf-8")
        default_fmt = "json" if export_format.lower().endswith("json") or export_format.lower() == "json" else "plain"
        fmt = resolve_output_format(args, default=default_fmt, api_format=export_format)
        print_output({"exported": str(args.out)}, fmt)
        return

    default_fmt = "json" if export_format.lower().endswith("json") or export_format.lower() == "json" else "plain"
    fmt = resolve_output_format(args, default=default_fmt, api_format=export_format)
    if fmt == "json" and not isinstance(data, (dict, list)):
        print(json.dumps({"result": data}, indent=2, ensure_ascii=False))
    else:
        print_output(data, fmt)


def _cmd_item_template(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `item-template` subcommand."""
    if args.dry_run:
        print_dry_run("item-template", {"item_type": args.item_type, "link_mode": args.link_mode})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    template = client.get_item_template(args.item_type, getattr(args, "link_mode", None))
    fmt = resolve_output_format(args, default="json")
    print_output(template, fmt)


def _cmd_upload_attachment(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `upload-attachment` subcommand."""
    file_path = args.path.expanduser()
    if not file_path.exists():
        raise SystemExit(f"File not found: {file_path}")
    filename = file_path.name
    title = args.title or file_path.stem
    content_type = args.content_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    stat = file_path.stat()
    filesize = stat.st_size
    mtime_ms = int(stat.st_mtime * 1000)
    md5 = hash_file_md5(file_path)

    if args.dry_run:
        details = {
            "path": str(file_path),
            "parent": args.parent,
            "attachment_key": args.attachment_key,
            "link_mode": args.link_mode,
            "title": title,
            "filename": filename,
            "content_type": content_type,
            "charset": getattr(args, "charset", None),
            "filesize": filesize,
            "mtime_ms": mtime_ms,
            "md5": md5,
        }
        print_dry_run("upload-attachment", details)
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")

    is_pdf = content_type.casefold() == "application/pdf" or file_path.suffix.casefold() == ".pdf"
    review_paths = {name: getattr(args, name, None) for name in ("identity_review", "completeness_review")}
    if any(review_paths.values()):
        if not is_pdf or args.attachment_key or not args.parent:
            raise _pdf_guard.PdfVerificationError("Review attestations require a new PDF attachment and parent")
        if getattr(args, "charset", None):
            raise _pdf_guard.PdfVerificationError("Review attestations do not support an attachment charset")
        reviews = {}
        for name, review_path in review_paths.items():
            if review_path:
                try:
                    reviews[name] = json.loads(review_path.expanduser().read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise _pdf_guard.PdfVerificationError(f"Cannot read {name} JSON: {exc}") from exc
        from ..repair import upload_file_attachment_to_parent
        client.assert_library_writable(action="upload-attachment")
        result = upload_file_attachment_to_parent(client, parent_key=args.parent, file_path=file_path,
            title=title, content_type=content_type, link_mode=args.link_mode, **reviews)
        print_output(result, resolve_output_format(args, default="json"))
        return
    preflight = None
    if is_pdf:
        if getattr(args, "link_mode", None) not in (None, "imported_file"):
            raise _pdf_guard.PdfVerificationError("PDF uploads must use Zotero-managed imported_file storage")
        parent_key = args.parent
        if args.attachment_key:
            existing = client.get_item(args.attachment_key).get("data", {})
            existing_parent = existing.get("parentItem")
            if parent_key and existing_parent != parent_key:
                raise _pdf_guard.PdfVerificationError("Attachment parent conflicts with requested parent")
            parent_key = existing_parent
        if not parent_key:
            raise _pdf_guard.PdfVerificationError("A parent reference is required to verify a PDF")
        preflight = _pdf_guard.pdf_upload_preflight(client, parent_key, file_path)
        if preflight["duplicate_key"] and not args.attachment_key:
            key = preflight["duplicate_key"]
            _pdf_guard.verify_stored_pdf(client, key, md5)
            print_output({"key": key, "status": "already-attached", "verification": "identity-and-stored-bytes-verified", "identity": preflight["identity"], "completeness": preflight["completeness"], "warnings": preflight["warnings"]},
                         resolve_output_format(args, default="json"))
            return

    web_error: Optional[BaseException] = None
    try:
        client.assert_library_writable(action="upload-attachment")
        attachment_key = args.attachment_key
        previous_md5 = None
        created_info = None
        if attachment_key:
            existing = client.get_item(attachment_key)
            previous_md5 = existing.get("data", {}).get("md5")
        else:
            template = client.get_item_template("attachment", getattr(args, "link_mode", None))
            template["title"] = title
            template["filename"] = filename
            template["contentType"] = content_type
            if getattr(args, "charset", None):
                template["charset"] = args.charset
            if args.parent:
                template["parentItem"] = args.parent
            created_info = client.create_item(template)
            attachment_key = created_info.get("key") or created_info.get("data", {}).get("key")
            if not attachment_key:
                raise SystemExit("Failed to determine attachment key from create response.")

        auth = client.request_upload_authorization(
            attachment_key,
            md5=md5,
            filename=filename,
            filesize=filesize,
            mtime_ms=mtime_ms,
            content_type=content_type,
            charset=getattr(args, "charset", None),
            if_match=previous_md5,
            params=True,
        )
        if auth.get("exists") in (1, True, "1"):
            result = {"key": attachment_key, "status": "exists"}
        else:
            upload_url = auth.get("url")
            if not upload_url:
                raise SystemExit(f"Upload authorization missing url: {auth}")
            params_list = auth.get("params")
            if params_list:
                if isinstance(params_list, dict):
                    form = {str(k): str(v) for k, v in params_list.items()}
                else:
                    form = {
                        p["name"]: p["value"]
                        for p in params_list
                        if "name" in p and "value" in p
                    }
                with file_path.open("rb") as fh:
                    files = {"file": (filename, fh, content_type)}
                    resp = requests.post(
                        upload_url, data=form, files=files, timeout=client.upload_timeout
                    )
                resp.raise_for_status()
            else:
                prefix = auth.get("prefix", "")
                suffix = auth.get("suffix", "")
                upload_ct = auth.get("contentType")
                with file_path.open("rb") as fh:
                    body = prefix.encode("utf-8") + fh.read() + suffix.encode("utf-8")
                headers = {"Content-Type": upload_ct} if upload_ct else {}
                resp = requests.post(
                    upload_url, data=body, headers=headers, timeout=client.upload_timeout
                )
                resp.raise_for_status()
            upload_key = auth.get("uploadKey")
            if not upload_key:
                raise SystemExit(f"Upload authorization missing uploadKey: {auth}")
            client.register_upload(attachment_key, upload_key, if_match=previous_md5)
            result = {"key": attachment_key, "status": "uploaded", "uploadKey": upload_key}

        if is_pdf:
            _pdf_guard.verify_stored_pdf(client, attachment_key, md5)
            result["verification"] = "identity-and-stored-bytes-verified"
            result["identity"] = preflight["identity"]
            result["completeness"] = preflight["completeness"]
            result["warnings"] = preflight["warnings"]
        if created_info:
            result["created"] = created_info
        fmt = resolve_output_format(args, default="json")
        print_output(result, fmt)
        return
    except Exception as exc:  # noqa: BLE001
        if not is_web_access_failure(exc):
            raise
        web_error = exc

    # Do not bypass readback/identity safety through a local fallback.
    if is_pdf:
        raise _pdf_guard.PdfVerificationError(f"PDF upload could not be verified through Zotero: {web_failure_summary(web_error)}")
    # Web API denied / unreachable — probe local DB and attach there.
    if not args.parent:
        raise SystemExit(
            f"Web upload-attachment failed ({web_failure_summary(web_error)}); "
            "local fallback requires --parent <itemKey>."
        )
    probe = probe_local_access(
        getattr(args, "db_path", None),
        group_id=(
            int(client.library_id)
            if client.library_type == "group" and client.library_id is not None
            else None
        ),
    )
    if not probe.get("readable"):
        raise SystemExit(
            f"Web upload-attachment failed ({web_failure_summary(web_error)}); "
            f"local Zotero database unavailable: {probe.get('error') or 'not found'}"
        )
    local_mode = getattr(args, "link_mode", None) or "imported_file"
    if local_mode not in {"imported_file", "linked_file"}:
        local_mode = "imported_file"
    try:
        result = attach_file_local(
            parent_key=args.parent,
            file_path=file_path,
            title=title,
            content_type=content_type,
            library_type=client.library_type,
            library_id=client.library_id if client.library_type == "group" else None,
            db_path=getattr(args, "db_path", None),
            link_mode=local_mode,
        )
    except Exception as local_exc:  # noqa: BLE001
        raise SystemExit(
            f"Web upload-attachment failed ({web_failure_summary(web_error)}); "
            f"local fallback also failed: {local_exc}\n"
            f"local probe: readable={probe.get('readable')} "
            f"writable={probe.get('writable')} db={probe.get('db_path')}"
        ) from local_exc
    result["web_error"] = web_failure_summary(web_error)
    print(
        f"zot: Web API upload failed ({result['web_error']}); "
        f"attached via local DB ({result.get('status')}).",
        file=sys.stderr,
    )
    fmt = resolve_output_format(args, default="json")
    print_output(result, fmt)


def _cmd_update_batch(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `update-batch` subcommand."""
    directory = args.dir.expanduser()
    if not directory.exists():
        raise SystemExit(f"Directory not found: {directory}")
    files = sorted(directory.glob(args.pattern))
    if not files:
        raise SystemExit(f"No files matched pattern '{args.pattern}' in {directory}")
    if client is None and not args.dry_run:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    active_client = client
    results = []
    updated_keys: list[str] = []
    backups: dict[str, dict[str, Any]] = {}
    backup_dir = args.backup_dir.expanduser() if args.backup_dir else None
    if backup_dir:
        backup_dir.mkdir(parents=True, exist_ok=True)
    do_backup = bool(backup_dir or args.rollback_on_error)
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            key, item_data = derive_update_payload(payload, path)
            if do_backup:
                if active_client is None:
                    raise RuntimeError("Client unavailable for backup operation.")
                current = active_client.get_item(key)
                current_data = current.get("data", {})
                backups[key] = current_data
                if backup_dir:
                    backup_path = backup_dir / f"{key}.json"
                    backup_path.write_text(json.dumps(current_data, indent=2, ensure_ascii=False), encoding="utf-8")
            if args.dry_run:
                results.append({"file": str(path), "key": key, "status": "dry-run"})
                continue
            if active_client is None:
                raise RuntimeError("Client unavailable for update operation.")
            if args.patch:
                updated = active_client.patch_item(key, item_data)
            else:
                updated = active_client.update_item(key, item_data)
            updated_keys.append(key)
            results.append({"file": str(path), "key": key, "status": "updated", "result": updated})
        except Exception as exc:  # noqa: BLE001
            results.append({"file": str(path), "status": "error", "error": str(exc)})
            if args.rollback_on_error and not args.dry_run and updated_keys:
                rollback_results = []
                for key in reversed(updated_keys):
                    try:
                        original = backups.get(key)
                        if not original:
                            raise RuntimeError("No backup available for rollback")
                        if active_client is None:
                            raise RuntimeError("Client unavailable for rollback operation.")
                        active_client.update_item(key, original)
                        rollback_results.append({"key": key, "status": "rolled-back"})
                    except Exception as rollback_exc:  # noqa: BLE001
                        rollback_results.append({"key": key, "status": "rollback-failed", "error": str(rollback_exc)})
                results.append({"status": "rollback", "results": rollback_results})
                break
            if not args.continue_on_error:
                break
    report = {
        "summary": {
            "total_files": len(files),
            "updated": len(updated_keys),
            "errors": len([r for r in results if r.get("status") == "error"]),
            "rolled_back": any(r.get("status") == "rollback" for r in results),
        },
        "results": results,
    }
    if args.report:
        report_path = args.report.expanduser()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    fmt = resolve_output_format(args, default="json")
    print_output(report, fmt)


def _cmd_tag_add(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle `tag-add`, `tag-remove` (they share one implementation)."""
    keys = collect_values(args.key, args.keys, args.keys_file, name="key")
    tags = collect_values(None, args.tags, args.tags_file, name="tag")
    action = "add" if args.command == "tag-add" else "remove"
    if client is None and not args.dry_run:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    active_client = client
    results = []
    for key in keys:
        try:
            if args.dry_run:
                results.append({"key": key, "action": action, "tags": tags, "status": "dry-run"})
                continue
            if active_client is None:
                raise RuntimeError("Client unavailable for tag operation.")
            item_obj = active_client.get_item(key)
            data = item_obj.get("data", {})
            existing = data.get("tags", []) or []
            existing_names = [t.get("tag") for t in existing if isinstance(t, dict) and t.get("tag")]
            existing_set = set(existing_names)
            if action == "add":
                for tag in tags:
                    if tag not in existing_set:
                        existing.append({"tag": tag})
                        existing_set.add(tag)
            else:
                existing = [t for t in existing if t.get("tag") not in set(tags)]
            data["tags"] = existing
            updated = active_client.update_item(key, data)
            results.append({"key": key, "action": action, "tags": tags, "status": "updated", "result": updated})
        except Exception as exc:  # noqa: BLE001
            results.append({"key": key, "action": action, "status": "error", "error": str(exc)})
    report = {
        "summary": {
            "total_keys": len(keys),
            "updated": len([r for r in results if r.get("status") == "updated"]),
            "errors": len([r for r in results if r.get("status") == "error"]),
            "dry_run": any(r.get("status") == "dry-run" for r in results),
        },
        "results": results,
    }
    if args.report:
        report_path = args.report.expanduser()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    fmt = resolve_output_format(args, default="json")
    print_output(report, fmt)


def _cmd_download(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `download` subcommand."""
    if args.dry_run:
        print_dry_run("download", {"key": args.key, "out": args.out})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    expected_md5 = None
    expected_size = None
    try:
        meta = client.get_item(args.key)
        expected_md5 = meta.get("data", {}).get("md5")
        enc = meta.get("links", {}).get("enclosure", {})
        if enc:
            expected_size = enc.get("length")
            try:
                expected_size = int(expected_size) if expected_size is not None else None
            except (TypeError, ValueError):
                expected_size = None
    except (requests.HTTPError, KeyError, RuntimeError):
        expected_md5 = None
        expected_size = None
    dest = client.download_attachment(
        args.key, pathlib.Path(args.out),
        skip_existing=args.skip_existing,
        expected_md5=expected_md5,
        expected_size=expected_size,
        show_progress=(False if getattr(args, "no_progress", False) else (True if getattr(args, "progress", False) else None)),
    )
    fmt = resolve_output_format(args, default="json")
    print_output({"downloaded": str(dest)}, fmt)


def _cmd_collections(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `collections` subcommand."""
    if args.dry_run:
        limit = normalize_limit(args.limit)
        print_dry_run("collections", {
            "limit": limit, "start": args.start,
            "parent": getattr(args, "parent", None),
            "all": getattr(args, "all", False),
            "since_version": getattr(args, "since_version", None),
        })
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    limit = normalize_limit(args.limit)
    def fetch(limit: int, start: int):
        return client.list_collections(
            limit=limit, start=start,
            parent=getattr(args, "parent", None),
            since_version=getattr(args, "since_version", None),
        )
    if getattr(args, "all", False):
        collections = paginate_all(fetch, limit=limit, start=args.start)
    else:
        collections = fetch(limit, args.start)
    fmt = resolve_output_format(args, default="json")
    print_output(collections, fmt)


def _cmd_tags(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `tags` subcommand."""
    if args.dry_run:
        limit = normalize_limit(args.limit)
        print_dry_run("tags", {
            "limit": limit, "start": args.start,
            "all": getattr(args, "all", False),
            "since_version": getattr(args, "since_version", None),
        })
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    limit = normalize_limit(args.limit)
    def fetch(limit: int, start: int):
        return client.list_tags(
            limit=limit, start=start,
            since_version=getattr(args, "since_version", None),
        )
    if getattr(args, "all", False):
        tags = paginate_all(fetch, limit=limit, start=args.start)
    else:
        tags = fetch(limit, args.start)
    fmt = resolve_output_format(args, default="json")
    print_output(tags, fmt)


def _cmd_list_all(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `list-all` subcommand."""
    if args.dry_run:
        limit = normalize_limit(args.limit, getattr(args, "api_format", None))
        print_dry_run("list-all", {
            "limit": limit, "start": args.start,
            "item_type": getattr(args, "item_type", None),
            "query": getattr(args, "query", None),
            "qmode": getattr(args, "qmode", None),
            "collection": getattr(args, "collection", None),
            "tag": getattr(args, "tag", None),
            "sort": getattr(args, "sort", None),
            "direction": getattr(args, "direction", None),
            "skip_user": args.skip_user,
            "group_ids": getattr(args, "group_ids", None),
            "api_format": getattr(args, "api_format", None),
            "api_include": getattr(args, "api_include", None),
            "include_trashed": getattr(args, "include_trashed", False),
            "item_keys": getattr(args, "item_keys", None),
            "locale": getattr(args, "locale", None),
            "linkwrap": getattr(args, "linkwrap", False),
        })
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    limit = normalize_limit(args.limit, getattr(args, "api_format", None))
    if getattr(args, "all", False) and getattr(args, "api_format", None):
        fmt = str(args.api_format).lower()
        if not (fmt == "json" or fmt.endswith("json")):
            raise SystemExit("--all is only supported for JSON formats. Use --format json or omit --all.")
    group_ids = parse_comma_separated_ints(getattr(args, "group_ids", None), "group id")
    item_keys = parse_comma_separated_str(getattr(args, "item_keys", None))
    results = client.list_items_all_libraries(
        limit_per_library=limit, start=args.start,
        item_type=getattr(args, "item_type", None),
        query=getattr(args, "query", None),
        qmode=getattr(args, "qmode", None),
        collection=getattr(args, "collection", None),
        tag=getattr(args, "tag", None),
        sort=getattr(args, "sort", None),
        direction=getattr(args, "direction", None),
        include_user=not args.skip_user,
        group_ids=group_ids,
        since_version=getattr(args, "since_version", None),
        api_format=getattr(args, "api_format", None),
        api_include=getattr(args, "api_include", None),
        include_trashed=getattr(args, "include_trashed", False),
        item_keys=item_keys,
        locale=getattr(args, "locale", None),
        linkwrap=getattr(args, "linkwrap", False),
    )
    fmt = resolve_output_format(args, default="json")
    print_output(results, fmt)


def _cmd_list_groups(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `list-groups` subcommand."""
    if args.dry_run:
        limit = normalize_limit(args.limit)
        print_dry_run("list-groups", {
            "limit": limit, "start": args.start,
            "since_version": getattr(args, "since_version", None),
        })
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    limit = normalize_limit(args.limit)
    groups = client.list_groups(
        limit=limit, start=args.start,
        since_version=getattr(args, "since_version", None),
    )
    fmt = resolve_output_format(args, default="json")
    print_output(groups, fmt)


def _cmd_check_missing_pdfs(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `check-missing-pdfs` subcommand."""
    if args.dry_run:
        print_dry_run("check-missing-pdfs", {"group_id": args.group_id})
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    stats = client.count_missing_pdfs(args.group_id)
    fmt = resolve_output_format(args, default="json")
    print_output(stats, fmt)


def _cmd_translate_web(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle `translate-web`, `translate-import`, `translate-search` (they share one implementation)."""
    server_url = resolve_translation_server_url(getattr(args, "translation_server", None))
    translated_via = "translation-server"
    fallback_reason: Optional[str] = None
    if args.command == "translate-web":
        details = {"url": args.url, "translation_server": server_url, "create_items": args.create_items}
    elif args.command == "translate-search":
        details = {"query": args.query, "translation_server": server_url, "create_items": args.create_items}
    else:
        details = {"path": str(args.path), "translation_server": server_url, "create_items": args.create_items}
    if args.dry_run:
        print_dry_run(args.command, details)
        return

    if args.command == "translate-web":
        translated = translation_server_request(
            server_url,
            "web",
            payload={"url": args.url},
            timeout=args.timeout,
        )
    elif args.command == "translate-search":
        translated = None
        last_error: Optional[Exception] = None
        for payload in ({"q": args.query}, {"text": args.query}, {"identifier": args.query}, {"doi": args.query}, {"url": args.query}):
            try:
                translated = translation_server_request(
                    server_url,
                    "search",
                    payload=payload,
                    timeout=args.timeout,
                )
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
        if translated is None:
            if last_error:
                raise RuntimeError(f"translate-search failed: {last_error}") from last_error
            raise RuntimeError("translate-search failed.")
    else:
        import_path = pathlib.Path(args.path).expanduser()
        if not import_path.exists():
            raise SystemExit(f"File not found: {import_path}")
        ctype = mimetypes.guess_type(str(import_path))[0] or "text/plain"
        try:
            translated = translation_server_request(
                server_url,
                "import",
                payload=import_path.read_bytes(),
                timeout=args.timeout,
                headers={"Content-Type": ctype},
            )
        except Exception as exc:  # noqa: BLE001
            if not is_translation_server_unavailable(exc):
                raise
            translated = parse_local_reference_items(import_path)
            translated_via = "local-parser"
            fallback_reason = str(exc)

    result: dict[str, Any] = {
        "translation_server": server_url,
        "result": translated,
    }
    if args.command == "translate-import":
        result["translated_via"] = translated_via
    if fallback_reason is not None:
        result["fallback_reason"] = fallback_reason
    translated_items = normalize_translated_items(translated)
    result["translated_item_count"] = len(translated_items)
    if args.create_items:
        if client is None:
            raise RuntimeError("Creating items requires API credentials.")
        created = []
        for item in translated_items:
            try:
                item_data = extract_item_data(item)
                if not isinstance(item_data, dict):
                    raise RuntimeError("Translated item is not a JSON object.")
                payload = item_data
                if args.command == "translate-import" and translated_via == "local-parser":
                    payload = prepare_item_for_create(client, item_data)
                created_info = client.create_item(payload)
                created.append({"status": "created", "item": created_info})
            except Exception as exc:  # noqa: BLE001
                created.append({"status": "error", "error": str(exc), "item": item})
        result["created"] = created
    fmt = resolve_output_format(args, default="json")
    print_output(result, fmt)


def _cmd_translate_export(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `translate-export` subcommand."""
    server_url = resolve_translation_server_url(getattr(args, "translation_server", None))
    add_custom_bib_fields = supports_custom_bib_fields(args.export_format)
    keys = collect_values(args.key, args.keys, args.keys_file, name="key")
    if args.dry_run:
        print_dry_run(
            "translate-export",
            {
                "keys": keys,
                "format": args.export_format,
                "translation_server": server_url,
            },
        )
        return
    if client is None:
        raise RuntimeError("translate-export requires API credentials.")
    items: list[dict[str, Any]] = []
    for key in keys:
        item = client.get_item(key)
        item_data = item.get("data", item)
        if isinstance(item_data, dict):
            items.append(item_data)
    exported_via = "translation-server"
    fallback_reason: Optional[str] = None
    try:
        exported = translation_server_request(
            server_url,
            "export",
            payload={"items": items, "format": args.export_format},
            timeout=args.timeout,
        )
    except Exception as exc:  # noqa: BLE001
        if not is_translation_server_unavailable(exc):
            raise
        exported = export_via_zotero_api(
            client,
            keys=keys,
            export_format=args.export_format,
            batch_size=1 if add_custom_bib_fields else 50,
        )
        exported_via = "zotero-api"
        fallback_reason = str(exc)
    if add_custom_bib_fields and isinstance(exported, str):
        item_data_by_key: dict[str, dict[str, Any]] = {}
        for item_data in items:
            if not isinstance(item_data, dict):
                continue
            item_key = safe_str_coerce(item_data.get("key"), default=None, source_field="item.key")
            if item_key:
                item_data_by_key[item_key] = item_data
        ordered_keys, custom_fields_by_key = build_bib_custom_field_map(keys, item_data_by_key)
        exported = augment_bib_text_with_custom_fields(
            exported,
            ordered_keys=ordered_keys,
            fields_by_key=custom_fields_by_key,
        )
        exported = sort_bib_entries_alphabetically(exported)
        exported = client.prepend_bib_library_title(exported)
    fmt = resolve_output_format(args, default="plain")
    result: dict[str, Any] = {
        "translation_server": server_url,
        "exported": exported,
        "exported_via": exported_via,
    }
    if fallback_reason is not None:
        result["fallback_reason"] = fallback_reason
    print_output(result, fmt)


def _cmd_watch(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `watch` subcommand."""
    if args.dry_run:
        print_dry_run(
            "watch",
            {
                "interval": args.interval,
                "since_version": args.since_version,
                "max_events": args.max_events,
                "include_keys": not args.no_keys,
            },
        )
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    if args.max_events:
        events = client.watch_changes(
            interval=args.interval,
            since_version=args.since_version,
            max_events=args.max_events,
            include_keys=not args.no_keys,
        )
        fmt = resolve_output_format(args, default="json")
        print_output(events, fmt)
        return
    current = args.since_version if args.since_version is not None else client.get_library_version()
    fmt = resolve_output_format(args, default="json")
    start_msg = {
        "watching": True,
        "from_version": current,
        "interval": args.interval,
        "message": "Press Ctrl-C to stop.",
    }
    print_output(start_msg, fmt)
    while True:
        time.sleep(max(args.interval, 0.1))
        latest = client.get_library_version()
        if latest <= current:
            continue
        keys: list[str] = []
        if not args.no_keys:
            changed = client.list_items(
                limit=100,
                start=0,
                since_version=current,
                api_format="versions",
            )
            if isinstance(changed, dict):
                keys = sorted(str(k) for k in changed.keys())
        event = {
            "from_version": current,
            "to_version": latest,
            "changed_count": len(keys),
            "keys": keys,
            "timestamp": int(time.time()),
        }
        print_output(event, fmt)
        current = latest


def _cmd_cite(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `cite` subcommand."""
    keys = collect_values(args.key, args.keys, args.keys_file, name="key")
    if args.dry_run:
        print_dry_run(
            "cite",
            {
                "keys": keys,
                "mode": args.mode,
                "style": args.style,
                "locale": args.locale,
                "linkwrap": args.linkwrap,
            },
        )
        return
    if client is None:
        raise RuntimeError("Internal error: client is required for non-dry-run web commands.")
    rendered = client.render_citation(
        keys,
        mode=args.mode,
        style=getattr(args, "style", None),
        locale=getattr(args, "locale", None),
        linkwrap=getattr(args, "linkwrap", False),
    )
    default_fmt = "plain" if isinstance(rendered, str) else "json"
    fmt = resolve_output_format(args, default=default_fmt)
    print_output(rendered, fmt)


def _cmd_translator_health(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `translator-health` subcommand."""
    server_url = resolve_translation_server_url(getattr(args, "translation_server", None))
    if args.dry_run:
        print_dry_run("translator-health", {"translation_server": server_url, "timeout": args.timeout})
        return
    ensure_http_dependencies("translator-health")
    health_result: dict[str, Any] = {"translation_server": server_url}
    health_error: Optional[str] = None
    for endpoint in ("health", "status"):
        url = f"{server_url}/{endpoint}"
        try:
            resp = requests.get(url, timeout=args.timeout)
            health_result[endpoint] = {
                "status_code": resp.status_code,
                "ok": resp.ok,
                "body": resp.text[:1000],
            }
            if resp.ok:
                health_result["ok"] = True
                fmt = resolve_output_format(args, default="json")
                print_output(health_result, fmt)
                return
        except Exception as exc:  # noqa: BLE001
            health_error = str(exc)
            health_result[endpoint] = {"ok": False, "error": str(exc)}
    health_result["ok"] = False
    if health_error:
        health_result["error"] = health_error
    fmt = resolve_output_format(args, default="json")
    print_output(health_result, fmt)
    raise SystemExit(1)


def _cmd_translator_test(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Handle the `translator-test` subcommand."""
    server_url = resolve_translation_server_url(getattr(args, "translation_server", None))
    urls = collect_values(args.url, None, args.urls_file, name="url")
    if args.dry_run:
        print_dry_run(
            "translator-test",
            {
                "translation_server": server_url,
                "urls": urls,
                "timeout": args.timeout,
                "stop_on_error": args.stop_on_error,
            },
        )
        return
    results: list[dict[str, Any]] = []
    for url in urls:
        try:
            translated = translation_server_request(
                server_url,
                "web",
                payload={"url": url},
                timeout=args.timeout,
            )
            items = normalize_translated_items(translated)
            status = "ok" if items else "empty"
            results.append(
                {
                    "url": url,
                    "status": status,
                    "item_count": len(items),
                }
            )
        except Exception as exc:  # noqa: BLE001
            results.append({"url": url, "status": "error", "error": str(exc)})
            if args.stop_on_error:
                break
    summary = {
        "total": len(results),
        "ok": len([r for r in results if r.get("status") == "ok"]),
        "empty": len([r for r in results if r.get("status") == "empty"]),
        "errors": len([r for r in results if r.get("status") == "error"]),
    }
    fmt = resolve_output_format(args, default="json")
    print_output({"translation_server": server_url, "summary": summary, "results": results}, fmt)

# Command name -> handler. Adding a subcommand means adding a function
# above and one line here; nothing else in this module needs to change.
WEB_COMMAND_HANDLERS: dict[str, Callable[[argparse.Namespace, Optional[ZoteroAPIClient]], None]] = {
    "info": _cmd_info,
    "list": _cmd_list,
    "recent": _cmd_list,
    "search": _cmd_list,
    "top": _cmd_list,
    "trash": _cmd_list,
    "publications": _cmd_list,
    "get": _cmd_get,
    "notes": _cmd_notes,
    "create-note": _cmd_create_note,
    "update-note": _cmd_update_note,
    "update": _cmd_update,
    "delete": _cmd_delete,
    "create-collection": _cmd_create_collection,
    "create-items": _cmd_create_items,
    "update-collection": _cmd_update_collection,
    "delete-collection": _cmd_delete_collection,
    "export": _cmd_export,
    "item-template": _cmd_item_template,
    "upload-attachment": _cmd_upload_attachment,
    "update-batch": _cmd_update_batch,
    "tag-add": _cmd_tag_add,
    "tag-remove": _cmd_tag_add,
    "download": _cmd_download,
    "collections": _cmd_collections,
    "tags": _cmd_tags,
    "list-all": _cmd_list_all,
    "list-groups": _cmd_list_groups,
    "check-missing-pdfs": _cmd_check_missing_pdfs,
    "translate-web": _cmd_translate_web,
    "translate-import": _cmd_translate_web,
    "translate-search": _cmd_translate_web,
    "translate-export": _cmd_translate_export,
    "watch": _cmd_watch,
    "cite": _cmd_cite,
    "translator-health": _cmd_translator_health,
    "translator-test": _cmd_translator_test,
}


def handle_web_commands(args: argparse.Namespace, client: Optional[ZoteroAPIClient]) -> None:
    """Run the handler registered for `args.command`.

    Args:
        args: Parsed arguments; `args.command` selects the handler.
        client: An authenticated client, or None under --dry-run.

    Raises:
        SystemExit: if no handler is registered for the command.
    """
    handler = WEB_COMMAND_HANDLERS.get(args.command)
    if handler is None:
        raise SystemExit(f"Unknown web command: {args.command}")
    handler(args, client)
