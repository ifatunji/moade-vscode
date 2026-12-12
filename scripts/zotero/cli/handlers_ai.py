"""Handlers for the optional OpenAI analysis subcommands."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
from typing import Optional

from ..ai import DEFAULT_PROMPT, DEFAULT_SYSTEM, MODEL_ALIASES, PROFILES, analyze_text_with_model, ensure_packages, gather_text_from_item, get_pdf_attachments, resolve_model, select_pdf_attachment
from .output import print_dry_run, print_output, resolve_output_format
from ..db import ZoteroDB
from ..pdf import PDFExtractionResult, cache_key_for_file, extract_pdf_text, load_cached_text, read_text_file, resolve_cache_dir, save_cached_text

def handle_ai_commands(args: argparse.Namespace, zdb: Optional[ZoteroDB]) -> None:
    """Handle all AI analysis commands."""
    if args.dry_run:
        print_dry_run("ai-command", {"command": args.command, "args": vars(args)})
        return

    if args.command == "models":
        output_format = resolve_output_format(args, default="pretty")
        print_output({"aliases": MODEL_ALIASES, "profiles": PROFILES}, output_format)
        return

    if zdb is None:
        raise SystemExit("Local Zotero DB is required for analysis commands. Set --db-path or ZOTERO_DB_PATH.")

    # For other AI commands, ensure dependencies and get API key
    ensure_packages(allow_install=not args.no_install)
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise SystemExit("Error: set OPENAI_API_KEY.")
    model = resolve_model(args.model)

    system_prompt = args.system or DEFAULT_SYSTEM
    user_prompt = args.prompt or DEFAULT_PROMPT
    if args.profile:
        profile = PROFILES.get(args.profile)
        if not profile:
            raise SystemExit(f"Unknown profile: {args.profile}")
        system_prompt = profile.get("system", system_prompt)
        user_prompt = profile.get("prompt", user_prompt)

    if args.command == "analyze-text":
        item_obj = zdb.get_item(args.key)
        text = gather_text_from_item(item_obj)
        if not text.strip():
            raise SystemExit("No textual content found for this item.")
        result = analyze_text_with_model(
            api_key=api_key, model=model, text=text,
            prompt=user_prompt, system=system_prompt,
            chunk_size=args.chunk_size,
        )
        output_format = resolve_output_format(args, default="plain")
        if output_format == "json":
            print(json.dumps({"result": result}, indent=2, ensure_ascii=False))
        else:
            print(result)

    elif args.command == "analyze-pdf":
        item_obj = zdb.get_item(args.key)
        pdfs = get_pdf_attachments(item_obj)
        if not pdfs:
            raise SystemExit("No PDF attachments found for this item.")

        attachment_key = getattr(args, "attachment_key", None)
        if attachment_key:
            att = select_pdf_attachment(item_obj, key=attachment_key)
            if not att:
                keys = [a.get("attachmentKey") or a.get("key") for a in pdfs]
                raise SystemExit(f"Attachment key not found among PDF attachments. Available: {keys}")
        elif args.attachment_index is not None:
            if args.attachment_index < 0:
                raise SystemExit("Attachment index must be 0 or greater (1-based preferred).")
            idx = args.attachment_index - 1 if args.attachment_index > 0 else args.attachment_index
            if idx < 0 or idx >= len(pdfs):
                raise SystemExit(f"Attachment index out of range. PDFs available: {len(pdfs)}.")
            att = pdfs[idx]
        else:
            att = pdfs[0]

        if not att or not att.get("resolvedPath"):
            raise SystemExit("No PDF attachment found for this item.")
        pdf_path = pathlib.Path(att["resolvedPath"]).expanduser()
        if not pdf_path.exists():
            raise SystemExit(f"PDF not found on disk: {pdf_path}")
        cache_dir = resolve_cache_dir(getattr(args, "cache_dir", None), getattr(args, "no_cache", False))
        cache_key = None
        text = None
        if cache_dir:
            cache_key = cache_key_for_file(
                pdf_path,
                max_pages=getattr(args, "max_pages", None),
                max_chars=getattr(args, "chars", None),
                extra="pdf",
            )
            text = load_cached_text(cache_dir, cache_key)
        if text is None:
            extracted = extract_pdf_text(
                pdf_path,
                max_pages=getattr(args, "max_pages", None),
                max_chars=getattr(args, "chars", None),
            )
            text = extracted.text if isinstance(extracted, PDFExtractionResult) else extracted
            if cache_dir and cache_key:
                save_cached_text(cache_dir, cache_key, text)
        if not text.strip():
            raise SystemExit("No extractable text found in PDF.")
        result = analyze_text_with_model(
            api_key=api_key, model=model, text=text,
            prompt=user_prompt, system=system_prompt,
            chunk_size=args.chunk_size,
        )
        output_format = resolve_output_format(args, default="plain")
        if output_format == "json":
            print(json.dumps({"result": result}, indent=2, ensure_ascii=False))
        else:
            print(result)

    elif args.command == "analyze-file":
        file_path = args.path.expanduser()
        if not file_path.exists():
            raise SystemExit(f"File not found: {file_path}")
        ext = file_path.suffix.lower()
        cache_dir = resolve_cache_dir(getattr(args, "cache_dir", None), getattr(args, "no_cache", False))
        cache_key = None
        text = None
        if cache_dir:
            cache_key = cache_key_for_file(
                file_path,
                max_pages=getattr(args, "max_pages", None),
                max_chars=getattr(args, "chars", None),
                extra=f"file:{ext}",
            )
            text = load_cached_text(cache_dir, cache_key)
        if text is None:
            if ext == ".pdf":
                extracted = extract_pdf_text(
                    file_path,
                    max_pages=getattr(args, "max_pages", None),
                    max_chars=getattr(args, "chars", None),
                )
                text = extracted.text if isinstance(extracted, PDFExtractionResult) else extracted
            else:
                text = read_text_file(file_path, max_chars=getattr(args, "chars", None))
            if cache_dir and cache_key:
                save_cached_text(cache_dir, cache_key, text)
        if not text.strip():
            raise SystemExit("No text found to analyze.")
        result = analyze_text_with_model(
            api_key=api_key, model=model, text=text,
            prompt=user_prompt, system=system_prompt,
            chunk_size=args.chunk_size,
        )
        output_format = resolve_output_format(args, default="plain")
        if output_format == "json":
            print(json.dumps({"result": result}, indent=2, ensure_ascii=False))
        else:
            print(result)
