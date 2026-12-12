"""Filling gaps in existing Zotero items.

Given an item that is missing a PDF or missing creators, these functions
plan and apply a repair: infer metadata from a remote source, upload a
file attachment, and report what changed. Planning is separate from
applying so a caller can dry-run first."""

from __future__ import annotations

import argparse
import json
import mimetypes
import pathlib
import shutil
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from .ai import get_pdf_attachments, make_library_client
from .api import ZoteroAPIClient
from .db import ZoteroDB
from .metadata import dedupe_creators, extract_creators_from_html_file, extract_creators_from_html_text, extract_metadata_from_pdf_file, extract_title_from_html_text, looks_like_url, remote_fetch_result
from .models import safe_int_coerce, safe_str_coerce
from .pdf import hash_file_md5
from . import pdf_guard as _pdf_guard
from .runtime import requests

def primary_creator_type_for_item(item_type: str) -> str:
    """Return the creator type that fits an item type.

    Most types want `author`; a few, such as `film`, want something else.

    Args:
        item_type: Zotero item type.

    Returns:
        The creator type to use.
    """
    if item_type == "presentation":
        return "presenter"
    return "author"


def infer_creators_for_item(
    item: Dict[str, Any],
    *,
    allow_institution_author: bool = True,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Guess an item's creators from its attachments and remote page.

    Args:
        item: The item missing creators.
        zdb: Local database explorer, for reading attachment files.
        session: Session for remote fetches.
        cookie_file: Netscape cookie file for authenticated fetches.

    Returns:
        Suggested creators and a note on where each came from.
    """
    item_type = safe_str_coerce(item.get("itemType"), default="document", source_field="itemType") or "document"
    creator_type = primary_creator_type_for_item(item_type)

    attachments = item.get("attachments", [])
    html_candidates: List[Dict[str, Any]] = []
    for attachment in attachments:
        resolved = safe_str_coerce(attachment.get("resolvedPath"), default=None, source_field="resolvedPath")
        if not resolved:
            continue
        content_type = (safe_str_coerce(attachment.get("contentType"), default="", source_field="contentType") or "").lower()
        if "html" not in content_type and not resolved.lower().endswith((".html", ".htm")):
            continue
        html_candidates.extend(
            extract_creators_from_html_file(pathlib.Path(resolved).expanduser(), creator_type=creator_type)
        )
    html_candidates = dedupe_creators(html_candidates)
    if html_candidates:
        return html_candidates, "html-snapshot"

    fields = item.get("fields", {})
    institution = safe_str_coerce(fields.get("institution"), default="", source_field="institution") or ""
    if allow_institution_author and institution and item_type == "report":
        return [
            {
                "creatorType": creator_type,
                "lastName": institution,
                "fieldMode": 1,
            }
        ], "institution"

    return [], None


def upload_file_attachment_to_parent(
    client: ZoteroAPIClient,
    *,
    parent_key: str,
    file_path: pathlib.Path,
    title: Optional[str] = None,
    content_type: Optional[str] = None,
    link_mode: str = "imported_file",
    identity_review: Optional[Dict[str, Any]] = None,
    completeness_review: Optional[Dict[str, Any]] = None,
    related_version_review: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Attach a verified file; reviewed images are snapshotted before upload.

    A visual review records a human attestation, not automatic identity proof.
    Its target, evidence, page count and SHA-256 are checked by the PDF guard.
    """
    def _upload(file_path: pathlib.Path) -> Dict[str, Any]:
        filename = file_path.name
        attachment_title = title or file_path.stem
        upload_content_type = content_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        stat = file_path.stat()
        filesize = stat.st_size
        mtime_ms = int(stat.st_mtime * 1000)
        md5 = hash_file_md5(file_path)

        is_pdf = upload_content_type.casefold() == "application/pdf" or file_path.suffix.casefold() == ".pdf"
        preflight = None
        if is_pdf:
            if link_mode != "imported_file":
                raise _pdf_guard.PdfVerificationError("PDF uploads must use Zotero-managed imported_file storage")
            preflight = _pdf_guard.pdf_upload_preflight(client, parent_key, file_path, identity_review=identity_review,
                                                        completeness_review=completeness_review,
                                                        related_version_review=related_version_review)
            verification = ("visual-review-and-stored-bytes-verified"
                            if preflight["identity"]["method"] == "visual-review"
                            else "identity-and-stored-bytes-verified")
            if preflight["duplicate_key"]:
                key = preflight["duplicate_key"]
                _pdf_guard.verify_stored_pdf(client, key, md5)
                return {"key": key, "status": "already-attached", "verification": verification, "identity": preflight["identity"], "completeness": preflight["completeness"], "warnings": preflight["warnings"]}

        template = client.get_item_template("attachment", link_mode)
        template["title"] = attachment_title
        template["filename"] = filename
        template["contentType"] = upload_content_type
        template["parentItem"] = parent_key
        created_info = client.create_item(template)
        attachment_key = created_info.get("key") or created_info.get("data", {}).get("key")
        if not attachment_key:
            raise RuntimeError("Failed to determine attachment key from create response.")

        auth = client.request_upload_authorization(
            attachment_key,
            md5=md5,
            filename=filename,
            filesize=filesize,
            mtime_ms=mtime_ms,
            content_type=upload_content_type,
            params=True,
        )
        if auth.get("exists") in (1, True, "1"):
            if is_pdf:
                _pdf_guard.verify_stored_pdf(client, attachment_key, md5)
            return {"key": attachment_key, "status": "exists", "created": created_info,
                    **({"verification": verification, "identity": preflight["identity"], "completeness": preflight["completeness"], "warnings": preflight["warnings"]} if is_pdf else {})}

        upload_url = auth.get("url")
        if not upload_url:
            raise RuntimeError(f"Upload authorization missing url: {auth}")
        params_list = auth.get("params")
        if params_list:
            if isinstance(params_list, dict):
                form = {str(k): str(v) for k, v in params_list.items()}
            else:
                form = {p["name"]: p["value"] for p in params_list if "name" in p and "value" in p}
            with file_path.open("rb") as fh:
                files = {"file": (filename, fh, upload_content_type)}
                resp = requests.post(upload_url, data=form, files=files, timeout=client.upload_timeout)
            resp.raise_for_status()
        else:
            prefix = auth.get("prefix", "")
            suffix = auth.get("suffix", "")
            upload_ct = auth.get("contentType")
            with file_path.open("rb") as fh:
                body = prefix.encode("utf-8") + fh.read() + suffix.encode("utf-8")
            headers = {"Content-Type": upload_ct} if upload_ct else {}
            resp = requests.post(upload_url, data=body, headers=headers, timeout=client.upload_timeout)
            resp.raise_for_status()
        upload_key = auth.get("uploadKey")
        if not upload_key:
            raise RuntimeError(f"Upload authorization missing uploadKey: {auth}")
        client.register_upload(attachment_key, upload_key)
        if is_pdf:
            _pdf_guard.verify_stored_pdf(client, attachment_key, md5)
        return {"key": attachment_key, "status": "uploaded", "uploadKey": upload_key, "created": created_info,
                **({"verification": verification, "identity": preflight["identity"], "completeness": preflight["completeness"], "warnings": preflight["warnings"]} if is_pdf else {})}

    if identity_review is not None or completeness_review is not None or related_version_review is not None:
        with tempfile.TemporaryDirectory(prefix="zot-reviewed-pdf-") as tmp:
            snapshot = pathlib.Path(tmp) / file_path.name
            shutil.copyfile(file_path, snapshot)
            return _upload(snapshot)
    return _upload(file_path)


def plan_remote_pdf_repair(
    item: Dict[str, Any],
    *,
    attachment_key: str,
    cookie_file: Optional[pathlib.Path],
    timeout: float,
) -> Tuple[Optional[Dict[str, Any]], Optional[pathlib.Path], Optional[str]]:
    """Decide how an item's missing PDF could be recovered, without acting.

    Args:
        item: The item missing a PDF.
        session: Session for remote fetches.
        cookie_file: Netscape cookie file for authenticated fetches.

    Returns:
        The candidate source and whether it looks fetchable.
    """
    target_attachment = None
    for attachment in item.get("attachments", []):
        if safe_str_coerce(attachment.get("attachmentKey"), default=None, source_field="attachmentKey") == attachment_key:
            target_attachment = attachment
            break
    if target_attachment is None:
        return None, None, "attachment-not-found-on-item"

    source_url = safe_str_coerce(target_attachment.get("fields", {}).get("url"), default=None, source_field="attachment.url")
    if not source_url:
        return None, None, "broken-attachment-missing-url"

    fetch = remote_fetch_result(source_url, cookie_file=cookie_file, timeout=timeout)
    if fetch.get("status") != "pdf":
        reason = safe_str_coerce(fetch.get("status"), default="remote-fetch-failed", source_field="fetch.status") or "remote-fetch-failed"
        return None, None, reason

    temp_path = pathlib.Path(str(fetch["tempPath"])).expanduser()
    repair_plan = {
        "type": "replace-sole-broken-pdf-attachment",
        "itemKey": item.get("key"),
        "attachmentKey": attachment_key,
        "libraryID": item.get("libraryID"),
        "sourceUrl": source_url,
        "finalUrl": fetch.get("finalUrl"),
        "downloadedFile": str(temp_path),
        "filename": fetch.get("filename") or temp_path.name,
        "contentType": fetch.get("contentType") or "application/pdf",
    }
    return repair_plan, temp_path, None


def infer_remote_metadata_for_item(
    item: Dict[str, Any],
    *,
    cookie_file: Optional[pathlib.Path],
    timeout: float,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Recover missing item metadata from the item's URL.

    Args:
        item: The incomplete item.
        session: Session for remote fetches.
        cookie_file: Netscape cookie file for authenticated fetches.

    Returns:
        Suggested field values and where they came from.
    """
    fields = item.get("fields", {})
    source_url = safe_str_coerce(fields.get("url"), default=None, source_field="fields.url")
    if not source_url:
        return {}, "item-missing-url"

    fetch = remote_fetch_result(source_url, cookie_file=cookie_file, timeout=timeout)
    status = safe_str_coerce(fetch.get("status"), default="remote-fetch-failed", source_field="fetch.status") or "remote-fetch-failed"
    if status == "auth-required":
        return {}, "auth-required"
    if status == "html":
        text = safe_str_coerce(fetch.get("text"), default="", source_field="fetch.text") or ""
        creators = extract_creators_from_html_text(text, creator_type=primary_creator_type_for_item(item.get("itemType", "document")))
        patch: Dict[str, Any] = {}
        if creators:
            patch["creators"] = creators
        current_title = safe_str_coerce(fields.get("title"), default="", source_field="fields.title") or ""
        remote_title = extract_title_from_html_text(text)
        if remote_title and (not current_title or looks_like_url(current_title)):
            patch["title"] = remote_title
        if patch:
            return patch, "remote-html"
        return {}, "remote-html-no-metadata"
    if status == "pdf":
        temp_path = pathlib.Path(str(fetch["tempPath"])).expanduser()
        try:
            metadata = extract_metadata_from_pdf_file(
                temp_path,
                creator_type=primary_creator_type_for_item(item.get("itemType", "document")),
            )
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except Exception:
                pass
        patch = {}
        if metadata.get("creators"):
            patch["creators"] = metadata["creators"]
        current_title = safe_str_coerce(fields.get("title"), default="", source_field="fields.title") or ""
        remote_title = safe_str_coerce(metadata.get("title"), default="", source_field="metadata.title") or ""
        if remote_title and (not current_title or looks_like_url(current_title)):
            patch["title"] = remote_title
        if patch:
            return patch, "remote-pdf-metadata"
        return {}, "remote-pdf-no-metadata"
    return {}, status


def repair_review_report(
    args: argparse.Namespace,
    zdb: ZoteroDB,
) -> Dict[str, Any]:
    """Apply the repairs identified by an earlier review pass.

    Args:
        report_path: Review report to act on.
        client: Authenticated client.
        zdb: Local database explorer.
        apply: Perform the changes; when False, only report them.
        limit: Maximum items to touch.
        cookie_file: Netscape cookie file for authenticated fetches.

    Returns:
        What was repaired, skipped, and failed.
    """
    report_path = pathlib.Path(args.report).expanduser()
    if not report_path.exists():
        raise FileNotFoundError(f"Review report not found: {report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict):
        raise ValueError("Review report must be a JSON object.")

    actions: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    client_cache: Dict[Tuple[str, int], ZoteroAPIClient] = {}
    try:
        for problem in report.get("problems", []):
            if not isinstance(problem, dict):
                continue
            problem_type = safe_str_coerce(problem.get("type"), default="", source_field="problem.type") or ""
            item_key = safe_str_coerce(problem.get("itemKey"), default=None, source_field="problem.itemKey")
            if not item_key:
                skipped.append({"problem": problem, "reason": "missing-item-key"})
                continue

            local_item = zdb.get_item(item_key)
            local_library_id = safe_int_coerce(local_item.get("libraryID"), default=None, source_field="libraryID")
            if local_library_id is None:
                skipped.append({"problem": problem, "reason": "missing-local-library-id"})
                continue

            if problem_type == "pdf-error" and not getattr(args, "skip_broken_pdfs", False):
                error_text = safe_str_coerce(problem.get("error"), default="", source_field="problem.error") or ""
                attachment_key = safe_str_coerce(problem.get("attachmentKey"), default=None, source_field="problem.attachmentKey")
                if not attachment_key:
                    skipped.append({"problem": problem, "reason": "missing-attachment-key"})
                    continue
                if "no resolved local path" not in error_text.lower():
                    skipped.append({"problem": problem, "reason": "unsupported-pdf-error"})
                    continue

                readable_alternates = []
                for attachment in get_pdf_attachments(local_item):
                    att_key = safe_str_coerce(attachment.get("attachmentKey"), default=None, source_field="attachmentKey")
                    if att_key == attachment_key:
                        continue
                    resolved = safe_str_coerce(attachment.get("resolvedPath"), default=None, source_field="resolvedPath")
                    if resolved and pathlib.Path(resolved).expanduser().exists():
                        readable_alternates.append(att_key)

                if not readable_alternates:
                    skipped.append(
                        {
                            "problem": problem,
                            "reason": "no-readable-alternate-pdf",
                        }
                    )
                    continue

                action = {
                    "type": "delete-broken-pdf-attachment",
                    "itemKey": item_key,
                    "attachmentKey": attachment_key,
                    "libraryID": local_library_id,
                    "alternatePDFs": readable_alternates,
                    "status": "planned" if args.dry_run else "applied",
                }
                if not args.dry_run:
                    client = make_library_client(args, zdb, local_library_id, cache=client_cache)
                    client.delete_item(attachment_key)
                actions.append(action)
                continue

            if problem_type == "missing-creators" and not getattr(args, "skip_missing_creators", False):
                if local_item.get("creators"):
                    skipped.append({"problem": problem, "reason": "creators-already-present"})
                    continue
                creators, source = infer_creators_for_item(
                    local_item,
                    allow_institution_author=not getattr(args, "no_institution_author", False),
                )
                if not creators:
                    skipped.append({"problem": problem, "reason": "no-defensible-creator-inference"})
                    continue

                action = {
                    "type": "patch-creators",
                    "itemKey": item_key,
                    "libraryID": local_library_id,
                    "source": source,
                    "creators": creators,
                    "status": "planned" if args.dry_run else "applied",
                }
                if not args.dry_run:
                    client = make_library_client(args, zdb, local_library_id, cache=client_cache)
                    client.patch_item(item_key, {"creators": creators})
                actions.append(action)
                continue

            skipped.append({"problem": problem, "reason": "problem-type-skipped"})
    finally:
        for client in client_cache.values():
            try:
                client.close()
            except Exception:
                pass

    summary = {
        "problemsSeen": len(report.get("problems", [])) if isinstance(report.get("problems", []), list) else 0,
        "actionsPlanned": len(actions) if args.dry_run else 0,
        "actionsApplied": 0 if args.dry_run else len(actions),
        "brokenPdfDeletes": len([a for a in actions if a.get("type") == "delete-broken-pdf-attachment"]),
        "creatorPatches": len([a for a in actions if a.get("type") == "patch-creators"]),
        "skipped": len(skipped),
    }
    return {
        "report": str(report_path),
        "path": report.get("path"),
        "resolvedPath": (report.get("resolved") or {}).get("resolvedPath") if isinstance(report.get("resolved"), dict) else None,
        "dryRun": bool(args.dry_run),
        "summary": summary,
        "actions": actions,
        "skipped": skipped,
    }
