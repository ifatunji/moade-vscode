"""Optional OpenAI-powered reading helpers.

Summarize an item, a PDF attachment, or a whole library path. Everything
here needs `OPENAI_API_KEY` and is inert without it; nothing else in the
package depends on this module."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from .api import ZoteroAPIClient
from .util import EXPORT_PRESETS  # noqa: F401 - re-exported for back-compat
from .db import ZoteroDB
from .models import safe_int_coerce, safe_str_coerce
from .pdf import PDFExtractionResult, chunk_text, extract_pdf_text
from .progress import ProgressTracker
from .runtime import install_python_requirement
from .util import parse_comma_separated_ints

# ---------- OpenAI helpers ----------
REQUIRED_PACKAGES: Dict[str, str] = {
    "openai": "openai>=1.35.10",
    "dotenv": "python-dotenv>=1.0.1",
    "rich": "rich>=13.7.1",
    "pypdf": "pypdf>=4.3.1",
}

MODEL_ALIASES: Dict[str, str] = {
    "gpt-4o": "gpt-4o",
    "gpt-4o-mini": "gpt-4o-mini",
    "gpt-4-turbo": "gpt-4-turbo",
    "gpt-3.5-turbo": "gpt-3.5-turbo",
    "o1": "o1",
    "o1-mini": "o1-mini",
    "o1-preview": "o1-preview",
    "chatgpt-4o": "gpt-4o",
    # Deprecated aliases for backward compatibility
    "gpt-3.5-turbo-0125": "gpt-3.5-turbo",
}


PROFILES: Dict[str, Dict[str, str]] = {
    "white.firms": {
        "system": (
            "You are a concise research assistant focused on firm-level literature. "
            "Prioritize clear takeaways, methods, evidence quality, and implications "
            "for strategy, governance, and inequality. Flag limits and open questions."
        ),
        "prompt": (
            "Summarize firm-level insights, key mechanisms, and empirical evidence. "
            "Highlight causal claims, data sources, and any policy or managerial implications."
        ),
    },
}

DEFAULT_SYSTEM = "You are a careful research assistant. Provide concise, well-structured answers."
DEFAULT_PROMPT = "Summarize the key points and implications from the text."


def ensure_packages(allow_install: bool = True) -> None:
    """Install the OpenAI client if it is missing.

    Args:
        allow_install: Install on demand; when False, raise instead.

    Raises:
        RuntimeError: if the package is unavailable and installing is off.
    """
    for module_name, requirement in REQUIRED_PACKAGES.items():
        if importlib.util.find_spec(module_name) is None:
            if not allow_install:
                raise ImportError(f"Missing dependency: {module_name}. Install {requirement} or rerun without --no-install.")
            install_python_requirement(requirement)


def resolve_model(model: str) -> str:
    """Expand a short model alias to a full model id.

    Args:
        model: Alias (for example `fast`) or a full model id.

    Returns:
        The model id to send to the API.
    """
    return MODEL_ALIASES.get(model.lower(), model)


def build_messages(prompt: str, text: str, system: Optional[str] = None) -> List[Dict[str, str]]:
    """Assemble the chat messages for an analysis request.

    Args:
        prompt: Instruction describing the task.
        text: Source text to analyze.
        system: System message; a default is used when omitted.

    Returns:
        Messages in the order the API expects.
    """
    msgs: List[Dict[str, str]] = []
    if system:
        msgs.append({"role": "system", "content": system})
    msgs.append(
        {
            "role": "user",
            "content": f"{prompt}\n\n=== SOURCE TEXT START ===\n{text}\n=== SOURCE TEXT END ===",
        }
    )
    return msgs


def call_openai(api_key: str, model: str, messages: List[Dict[str, str]]) -> str:
    # Avoid collision with local openai.py
    """Send one chat completion request.

    Args:
        api_key: OpenAI API key.
        model: Model id.
        messages: Messages from `build_messages`.

    Returns:
        The response text.
    """
    script_dir = str(pathlib.Path(__file__).resolve().parent)
    original_sys_path = list(sys.path)
    sys.path = [p for p in sys.path if p != script_dir]
    try:
        openai_sdk = importlib.import_module("openai")
    except ImportError as exc:
        sys.path = original_sys_path
        raise ImportError(
            "Unable to import the OpenAI SDK. Ensure the 'openai' package is installed "
            "and that a local openai.py file is not shadowing it."
        ) from exc
    finally:
        sys.path = original_sys_path

    client = openai_sdk.OpenAI(api_key=api_key)
    resp = client.chat.completions.create(model=model, messages=messages)
    return resp.choices[0].message.content.strip()


def analyze_text_with_model(
    api_key: str,
    model: str,
    text: str,
    prompt: str = DEFAULT_PROMPT,
    system: str = DEFAULT_SYSTEM,
    chunk_size: int = 12000,
) -> str:
    """Analyze text using OpenAI's API with automatic chunking for long texts.

    Args:
        api_key: OpenAI API key
        model: Model name or alias (e.g., 'gpt-4o', 'gpt-4o-mini')
        text: Text content to analyze
        prompt: User prompt describing the analysis task
        system: System prompt setting assistant behavior
        chunk_size: Maximum characters per chunk for long texts

    Returns:
        Analysis result as a string (synthesized if text was chunked)
    """
    chunks = chunk_text(text, chunk_size=chunk_size)
    answers: List[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        msgs = build_messages(f"{prompt}\n\n(Chunk {idx} of {len(chunks)})", chunk, system=system)
        answers.append(call_openai(api_key, model, msgs))
    if len(answers) == 1:
        return answers[0]
    combined = "\n\n".join(f"[Chunk {i+1}] {ans}" for i, ans in enumerate(answers))
    final_msgs = build_messages("Synthesize the following chunked answers into one clear response.", combined, system)
    return call_openai(api_key, model, final_msgs)


def gather_text_from_item(item: Dict[str, Any]) -> str:
    """Collect the readable text of an item: title, abstract, and notes.

    Args:
        item: Item record.

    Returns:
        The concatenated text.
    """
    parts: List[str] = []
    fields = item.get("fields", {})
    for key in ("title", "abstractNote", "url", "publicationTitle", "rights"):
        val = fields.get(key)
        if val:
            parts.append(f"{key}: {val}")
    for note in item.get("notes", []):
        body = note.get("note")
        if body:
            parts.append(f"Note ({note.get('key','')}): {body}")
    return "\n\n".join(parts)


def get_pdf_attachments(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return an item's PDF attachments.

    Args:
        item: Item record including its children.

    Returns:
        Attachment records whose content type is PDF.
    """
    pdfs: List[Dict[str, Any]] = []
    for att in item.get("attachments", []):
        path = (att.get("resolvedPath") or "").lower()
        mime = (att.get("contentType") or "").lower()
        if path.endswith(".pdf") or "pdf" in mime:
            pdfs.append(att)
    return pdfs


def select_pdf_attachment(item: Dict[str, Any], index: Optional[int] = None, key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Pick one PDF attachment from an item.

    Args:
        item: Item record including its children.
        index: Zero-based position among the PDFs.
        key: Attachment key, when a specific one is wanted.

    Returns:
        The chosen attachment, or None if the item has no PDF.
    """
    pdfs = get_pdf_attachments(item)
    if key:
        for att in pdfs:
            if att.get("attachmentKey") == key or att.get("key") == key:
                return att
    if index is not None and 0 <= index < len(pdfs):
        return pdfs[index]
    return pdfs[0] if pdfs else None


def text_preview(text: str, max_chars: int = 300) -> str:
    """Truncate text for display, adding an ellipsis when cut.

    Args:
        text: Text to shorten.
        max_chars: Maximum characters to keep.

    Returns:
        The shortened text.
    """
    if max_chars <= 0:
        return ""
    collapsed = re.sub(r"\s+", " ", text).strip()
    return collapsed[:max_chars]


def review_pdf_attachment(
    attachment: Dict[str, Any],
    *,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
    preview_chars: int = 300,
) -> Dict[str, Any]:
    """Summarize a PDF attachment with a model.

    Args:
        zdb: Local database explorer used to find the file.
        item: Item whose attachment is being reviewed.
        attachment: The attachment record.
        api_key: OpenAI API key.
        model: Model id or alias.
        prompt: Instruction describing the desired output.
        system: System message.
        max_pages: Page limit when extracting text.
        max_chars: Character limit when extracting text.
        cache_dir: Cache directory for extracted text.

    Returns:
        The review text and the extraction details behind it.
    """
    report: Dict[str, Any] = {
        "attachmentKey": attachment.get("attachmentKey") or attachment.get("key"),
        "title": attachment.get("title"),
        "filename": attachment.get("filename"),
        "contentType": attachment.get("contentType"),
        "resolvedPath": attachment.get("resolvedPath"),
        "exists": bool(attachment.get("exists")),
        "filesize": attachment.get("filesize"),
    }
    resolved = safe_str_coerce(attachment.get("resolvedPath"), default=None, source_field="resolvedPath")
    if not resolved:
        report["error"] = "Attachment has no resolved local path."
        return report

    pdf_path = pathlib.Path(resolved).expanduser()
    if not pdf_path.exists():
        report["error"] = f"PDF not found on disk: {pdf_path}"
        return report

    try:
        extracted = extract_pdf_text(
            pdf_path,
            max_pages=max_pages,
            max_chars=max_chars,
            return_detailed=True,
        )
        assert isinstance(extracted, PDFExtractionResult)
        report["extract"] = {
            "summary": extracted.get_summary(),
            "totalPages": extracted.total_pages,
            "extractedPages": extracted.extracted_pages,
            "failedPages": extracted.failed_pages,
            "errorCount": len(extracted.errors),
            "chars": len(extracted.text),
        }
        if extracted.errors:
            report["extract"]["errors"] = extracted.errors
        preview = text_preview(extracted.text, preview_chars)
        if preview:
            report["preview"] = preview
    except Exception as exc:  # noqa: BLE001
        report["error"] = str(exc)
    return report


def review_library_path(
    zdb: ZoteroDB,
    *,
    library_path: str,
    recursive: bool = True,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
    preview_chars: int = 300,
    show_progress: bool = False,
) -> Dict[str, Any]:
    """Review every item under a library path and report on each.

    Args:
        zdb: Local database explorer.
        library_path: Sidebar-style path, for example `/My Library/Papers`.
        api_key: OpenAI API key.
        model: Model id or alias.
        prompt: Instruction describing the desired output.
        system: System message.
        limit: Maximum items to review.
        max_pages: Page limit when extracting text.
        max_chars: Character limit when extracting text.
        cache_dir: Cache directory for extracted text.

    Returns:
        A report with one entry per item reviewed.
    """
    resolved = zdb.resolve_library_path(library_path)
    library = resolved["library"]
    collection = resolved.get("collection")
    collection_id = safe_int_coerce(collection.get("collectionID"), default=None, source_field="collectionID") if isinstance(collection, dict) else None
    item_refs = zdb.list_parent_items(
        library_id=int(library["libraryID"]),
        collection_id=collection_id,
        recursive=recursive,
    )

    items: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {
        "itemsReviewed": 0,
        "itemsWithCreators": 0,
        "itemsWithoutCreators": 0,
        "itemsWithPDFs": 0,
        "itemsWithoutPDFs": 0,
        "itemsWithReadablePDFs": 0,
        "itemsWithOnlyUnreadablePDFs": 0,
        "attachmentsTotal": 0,
        "pdfAttachmentsTotal": 0,
        "pdfFilesPresent": 0,
        "pdfFilesMissing": 0,
        "pdfExtractionErrors": 0,
    }

    progress = ProgressTracker(show_progress=show_progress)
    with progress:
        task_id = progress.add_task("Reviewing Zotero path", total=len(item_refs))
        for ref in item_refs:
            key = safe_str_coerce(ref.get("key"), default=None, source_field="key")
            if not key:
                progress.update(task_id, advance=1)
                continue
            item = zdb.get_item(key)
            summary["itemsReviewed"] += 1
            creators = item.get("creators", [])
            if creators:
                summary["itemsWithCreators"] += 1
            else:
                summary["itemsWithoutCreators"] += 1
                problems.append(
                    {
                        "type": "missing-creators",
                        "itemKey": key,
                        "title": item.get("fields", {}).get("title"),
                    }
                )

            attachments = item.get("attachments", [])
            pdf_attachments = get_pdf_attachments(item)
            summary["attachmentsTotal"] += len(attachments)
            summary["pdfAttachmentsTotal"] += len(pdf_attachments)
            if pdf_attachments:
                summary["itemsWithPDFs"] += 1
            else:
                summary["itemsWithoutPDFs"] += 1

            pdf_reports: List[Dict[str, Any]] = []
            readable_pdf_count = 0
            for pdf_attachment in pdf_attachments:
                pdf_report = review_pdf_attachment(
                    pdf_attachment,
                    max_pages=max_pages,
                    max_chars=max_chars,
                    preview_chars=preview_chars,
                )
                pdf_reports.append(pdf_report)
                if pdf_report.get("error"):
                    if "not found on disk" in str(pdf_report["error"]).lower():
                        summary["pdfFilesMissing"] += 1
                    else:
                        summary["pdfExtractionErrors"] += 1
                    problems.append(
                        {
                            "type": "pdf-error",
                            "itemKey": key,
                            "attachmentKey": pdf_report.get("attachmentKey"),
                            "title": item.get("fields", {}).get("title"),
                            "error": pdf_report.get("error"),
                        }
                    )
                else:
                    summary["pdfFilesPresent"] += 1
                    readable_pdf_count += 1

            if pdf_attachments:
                if readable_pdf_count > 0:
                    summary["itemsWithReadablePDFs"] += 1
                else:
                    summary["itemsWithOnlyUnreadablePDFs"] += 1

            item_report = {
                "key": item.get("key"),
                "libraryID": item.get("libraryID"),
                "itemType": item.get("itemType"),
                "dateAdded": item.get("dateAdded"),
                "dateModified": item.get("dateModified"),
                "version": item.get("version"),
                "fields": item.get("fields", {}),
                "creators": creators,
                "tags": item.get("tags", []),
                "collections": item.get("collections", []),
                "notesCount": len(item.get("notes", [])),
                "attachmentCount": len(attachments),
                "attachments": attachments,
                "pdfCount": len(pdf_attachments),
                "pdfs": pdf_reports,
            }
            items.append(item_report)
            progress.update(task_id, advance=1)

    return {
        "path": library_path,
        "resolved": resolved,
        "recursive": recursive,
        "maxPages": max_pages,
        "maxChars": max_chars,
        "previewChars": preview_chars,
        "dbPath": str(zdb.db_path),
        "dbReadMode": getattr(zdb, "read_mode", "ro"),
        "summary": summary,
        "problems": problems,
        "items": items,
    }


def get_api_library_selector(zdb: ZoteroDB, local_library_id: int) -> Dict[str, Any]:
    """Map a local library id to the Web API's library type and id.

    Args:
        zdb: Local database explorer.
        local_library_id: Local library id from the sqlite file.

    Returns:
        The library type and id the Web API expects.
    """
    library = zdb.get_library(local_library_id)
    if library.get("type") == "group":
        group_id = safe_int_coerce(library.get("groupID"), default=None, source_field="groupID")
        if group_id is None:
            raise ValueError(f"Local group libraryID={local_library_id} is missing its groupID mapping.")
        return {
            "library_type": "group",
            "library_id": group_id,
            "display_name": library.get("displayName"),
        }

    settings = zdb.get_settings()
    user_id = safe_int_coerce(settings.get("userID"), default=None, source_field="settings.userID")
    if user_id is None:
        raise ValueError("Local user library is missing settings.userID; cannot map to Zotero API user library.")
    return {
        "library_type": "user",
        "library_id": user_id,
        "display_name": library.get("displayName"),
    }


def make_library_client(
    args: argparse.Namespace,
    zdb: ZoteroDB,
    local_library_id: int,
    cache: Optional[Dict[Tuple[str, int], ZoteroAPIClient]] = None,
) -> ZoteroAPIClient:
    """Build a Web API client pointed at the same library as a local one.

    Args:
        zdb: Local database explorer.
        local_library_id: Local library id to mirror.
        api_key: Zotero API key.
        timeout: Request timeout in seconds.
        verbose: Log requests to stderr.

    Returns:
        A client for the matching remote library.
    """
    selector = get_api_library_selector(zdb, local_library_id)
    cache_key = (safe_str_coerce(selector["library_type"], default="user"), int(selector["library_id"]))
    if cache is not None and cache_key in cache:
        return cache[cache_key]

    retry_statuses = (429, 500, 502, 503, 504)
    if getattr(args, "retry_status", None):
        parsed_statuses = parse_comma_separated_ints(args.retry_status, "retry status")
        if parsed_statuses:
            retry_statuses = tuple(parsed_statuses)

    client = ZoteroAPIClient(
        library_id=int(selector["library_id"]),
        library_type=safe_str_coerce(selector["library_type"], default="user") or "user",
        timeout=args.timeout,
        timeout_connect=getattr(args, "timeout_connect", None),
        timeout_read=getattr(args, "timeout_read", None),
        max_retries=args.max_retries,
        backoff_factor=args.backoff,
        retry_statuses=retry_statuses,
        verbose=getattr(args, "verbose", False),
        write_token=getattr(args, "write_token", None),
        library_version=getattr(args, "library_version", None),
        api_version=getattr(args, "api_version", "3"),
        return_metadata=getattr(args, "return_metadata", False),
        auto_conditional=not getattr(args, "no_conditional", False),
        cache_versions=not getattr(args, "no_version_cache", False),
        show_progress=False,
    )
    client.log_headers = getattr(args, "log_headers", False)
    if cache is not None:
        cache[cache_key] = client
    return client
