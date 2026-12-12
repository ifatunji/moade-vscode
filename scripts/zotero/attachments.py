"""Attachment classification, transfer, and the files behind items.

Zotero uploads are a three-step handshake rather than a single POST: create the
attachment item, ask the server for authorization (which may report the file is
already stored), send the bytes to the returned storage URL, then register the
upload. `ZoteroAPIClient` mixes these methods in, so call them on a client
rather than importing them directly.

Downloads reuse an existing file only when its checksum matches, unless the
caller explicitly requests an unchecked skip. New bytes are verified in a
temporary file before replacing the destination.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import tempfile
from collections.abc import Mapping
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import unquote, urlparse

from .models import safe_int_coerce
from .pdf import hash_file_md5
from .progress import FileProgressTracker, ProgressTracker
from .runtime import requests

PdfAttachmentKind = Literal[
    "non-pdf",
    "stored-pdf",
    "linked-file-pdf",
    "linked-url-pdf",
    "unclassified-pdf",
]
PdfAttachmentDetail = Literal[
    "non_pdf",
    "stored_imported_file",
    "stored_imported_url",
    "linked_file",
    "broken_linked_file",
    "unresolved_linked_file",
    "linked_url",
    "metadata_only_or_other",
]
LinkedFileState = Literal["available", "broken", "unresolved"]


class BulkDownloadResult(list[pathlib.Path]):
    """Successful paths, with per-item errors; remains compatible with lists."""

    def __init__(self) -> None:
        super().__init__()
        self.failures: list[dict[str, str]] = []

STORED_FILE_LINK_MODES = frozenset({"imported_file", "imported_url"})
PDF_ATTACHMENT_DETAIL_CATEGORIES: tuple[PdfAttachmentDetail, ...] = (
    "stored_imported_file",
    "stored_imported_url",
    "linked_file",
    "broken_linked_file",
    "unresolved_linked_file",
    "linked_url",
    "metadata_only_or_other",
)


def attachment_data(item: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return data from either a Web API wrapper or a raw attachment record."""
    data = item.get("data")
    return data if isinstance(data, Mapping) else item


def attachment_link_mode(item: Mapping[str, Any]) -> str:
    """Return a normalized Zotero attachment link mode, or an empty string."""
    return str(attachment_data(item).get("linkMode") or "").casefold()


def is_pdf_typed_attachment(item: Mapping[str, Any]) -> bool:
    """Return whether MIME or filename/path metadata identifies a PDF.

    This is type evidence only. It does not establish whether Zotero stores
    bytes, whether a linked file exists on this device, or whether a linked
    URL is downloadable.
    """
    data = attachment_data(item)
    content_type = str(data.get("contentType") or "").casefold()
    names = (
        str(data.get("filename") or "").casefold(),
        str(data.get("resolvedPath") or "").casefold(),
        str(data.get("path") or "").casefold(),
        str(data.get("title") or "").casefold(),
    )
    return "pdf" in content_type or any(name.endswith(".pdf") for name in names)


def _concrete_linked_file_path(item: Mapping[str, Any]) -> pathlib.Path | None:
    """Resolve a concrete local linked-file path without guessing Zotero bases."""
    data = attachment_data(item)
    raw = str(data.get("resolvedPath") or data.get("path") or "").strip()
    if not raw:
        return None
    if raw.casefold().startswith("attachments:"):
        # Zotero's relative linked-attachment base is device configuration,
        # which the Web API does not expose. Treat it as unresolved here.
        return None
    parsed = urlparse(raw)
    if parsed.scheme:
        if parsed.scheme.casefold() != "file":
            return None
        raw = unquote(parsed.path)
    path = pathlib.Path(raw).expanduser()
    if not path.is_absolute():
        return None
    return path


def linked_file_state_on_device(item: Mapping[str, Any]) -> LinkedFileState:
    """Report whether a linked PDF path is available on this device.

    Missing, relative, or Zotero-base-relative paths are ``unresolved`` rather
    than falsely declared broken. A concrete absolute/file-URI path is
    ``available`` only when it resolves to a regular file; otherwise it is
    ``broken`` on the current device.
    """
    if attachment_link_mode(item) != "linked_file":
        return "unresolved"
    path = _concrete_linked_file_path(item)
    if path is None:
        return "unresolved"
    try:
        return "available" if path.is_file() else "broken"
    except OSError:
        return "broken"


def classify_pdf_attachment_detail(item: Mapping[str, Any]) -> PdfAttachmentDetail:
    """Classify one child by storage semantics and current-device availability."""
    if not is_pdf_typed_attachment(item):
        return "non_pdf"
    link_mode = attachment_link_mode(item)
    if link_mode == "imported_file":
        return "stored_imported_file"
    if link_mode == "imported_url":
        return "stored_imported_url"
    if link_mode == "linked_file":
        state = linked_file_state_on_device(item)
        if state == "available":
            return "linked_file"
        if state == "broken":
            return "broken_linked_file"
        return "unresolved_linked_file"
    if link_mode == "linked_url":
        return "linked_url"
    return "metadata_only_or_other"


def classify_pdf_attachment(item: Mapping[str, Any]) -> PdfAttachmentKind:
    """Return the compatibility-preserving coarse PDF classification."""
    detail = classify_pdf_attachment_detail(item)
    if detail == "non_pdf":
        return "non-pdf"
    if detail in {"stored_imported_file", "stored_imported_url"}:
        return "stored-pdf"
    if detail in {
        "linked_file",
        "broken_linked_file",
        "unresolved_linked_file",
    }:
        return "linked-file-pdf"
    if detail == "linked_url":
        return "linked-url-pdf"
    return "unclassified-pdf"


def is_stored_pdf_attachment(item: Mapping[str, Any]) -> bool:
    """Return whether link mode denotes Zotero-managed PDF storage.

    This classification does not verify that bytes are downloadable, readable,
    parseable, or the correct content for the bibliographic parent.
    """
    return classify_pdf_attachment(item) == "stored-pdf"


def is_linked_url_pdf_attachment(item: Mapping[str, Any]) -> bool:
    """Return whether a PDF-looking attachment is a remote URL reference."""
    return classify_pdf_attachment(item) == "linked-url-pdf"


def is_linked_file_pdf_attachment(item: Mapping[str, Any]) -> bool:
    """Return whether a PDF-looking attachment uses linked-file semantics."""
    return classify_pdf_attachment(item) == "linked-file-pdf"


def is_broken_linked_file_pdf_attachment(item: Mapping[str, Any]) -> bool:
    """Return whether a concrete linked PDF path is broken on this device."""
    return classify_pdf_attachment_detail(item) == "broken_linked_file"


class _AttachmentsMixin:
    """Attachment methods for `ZoteroAPIClient`.

    Split out of `api.py` to keep that module readable; this is not a
    standalone class and relies on the client for `_make_request`, `base`,
    `_log`, and the timeout settings.
    """

    def request_upload_authorization(
        self,
        key: str,
        *,
        md5: str,
        filename: str,
        filesize: int,
        mtime_ms: int,
        content_type: Optional[str] = None,
        charset: Optional[str] = None,
        if_match: Optional[str] = None,
        params: bool = True,
    ) -> Dict[str, Any]:
        """Ask Zotero for permission to upload a file, step one of two.

        Zotero uploads are a handshake: authorize, upload the bytes to the returned
        storage URL, then call `register_upload`. If the server already has a file
        with this checksum it short-circuits and reports the file as present.

        Args:
            key: Attachment item key the file belongs to.
            md5: MD5 checksum of the file.
            filename: Name to store the file under.
            filesize: Size in bytes.
            mtime_ms: Modification time in milliseconds since the epoch.
            content_type: MIME type, for example `application/pdf`.
            charset: Character set for text files.
            if_match: Previous MD5 when replacing an existing file.
            params: Extra form parameters.

        Returns:
            The authorization payload, including upload URL and parameters.
        """
        headers: Dict[str, str] = {}
        # Override the session's JSON default for Zotero's form-encoded file API.
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        if if_match:
            headers["If-Match"] = if_match
        else:
            headers["If-None-Match"] = "*"

        data: Dict[str, Any] = {
            "md5": md5,
            "filename": filename,
            "filesize": str(filesize),
            "mtime": str(mtime_ms),
        }
        if content_type:
            data["contentType"] = content_type
        if charset:
            data["charset"] = charset

        query = {"params": 1} if params else None
        resp = self._make_request(
            "POST",
            f"{self.base}/items/{key}/file",
            headers=headers,
            params=query,
            data=data,
            timeout=self.upload_timeout,
        )
        return resp.json()

    def register_upload(self, key: str, upload_key: str, if_match: Optional[str] = None) -> None:
        """Tell Zotero an upload finished, step two of two.

        Args:
            key: Attachment item key.
            upload_key: `uploadKey` from `request_upload_authorization`.
            if_match: Previous MD5 when replacing an existing file.
        """
        headers: Dict[str, str] = {}
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        if if_match:
            headers["If-Match"] = if_match
        else:
            headers["If-None-Match"] = "*"

        self._make_request(
            "POST",
            f"{self.base}/items/{key}/file",
            headers=headers,
            data={"upload": upload_key},
            timeout=self.upload_timeout,
        )

    def list_attachments(self, parent: Optional[str] = None, limit: int = 25, start: int = 0) -> List[Dict[str, Any]]:
        # Zotero Web API does NOT support `parentItem` as a query param on /items.
        # When a parent is supplied we must use /items/<key>/children and filter to
        # attachments; otherwise this returns library-wide attachments.
        """List attachment items, optionally only those under one parent.

        Args:
            parent: Parent item key; omit for library-wide attachments.
            limit: Page size (Zotero's maximum is 100).
            start: Zero-based offset.

        Returns:
            Attachment item records.
        """
        if parent:
            resp = self._make_request("GET", f"{self.base}/items/{parent}/children", params={"limit": limit, "start": start})
            items = resp.json()
            return [it for it in items if it.get("data", {}).get("itemType") == "attachment"]
        params = {"itemType": "attachment", "limit": limit, "start": start}
        resp = self._make_request("GET", f"{self.base}/items", params=params)
        return resp.json()

    def download_attachment(
        self,
        key: str,
        dest: pathlib.Path,
        *,
        skip_existing: bool = False,
        expected_md5: Optional[str] = None,
        expected_size: Optional[int] = None,
        show_progress: Optional[bool] = None,
    ) -> pathlib.Path:
        """Download an attachment's stored file.

        Reuses a local file when its checksum matches. Size alone is not proof
        of identity. A failed transfer or verification leaves the destination
        untouched.

        Args:
            key: Attachment item key.
            dest: Where to write the file.
            skip_existing: Reuse an existing destination without verification
                only when no expected checksum is supplied.
            expected_md5: Verify the download against this checksum.
            expected_size: Verify the download against this byte count.
            show_progress: Render a progress bar (needs `rich`).

        Returns:
            The path written.

        Raises:
            RuntimeError: if no file is stored or verification fails.
        """
        dest = pathlib.Path(dest)
        use_progress = self.show_progress if show_progress is None else bool(show_progress)

        if dest.exists() and expected_md5:
            current = hash_file_md5(dest)
            if current.casefold() == expected_md5.casefold():
                self._log(f"Skipping download; checksum matches for {dest}")
                return dest
        elif skip_existing and dest.exists():
            self._log(f"Skipping download without checksum verification: {dest}")
            return dest

        if expected_size is None:
            head_resp = self._make_request(
                "HEAD",
                f"{self.base}/items/{key}/file",
                raise_for_status=False,
            )
            try:
                if head_resp.ok:
                    expected_size = safe_int_coerce(
                        head_resp.headers.get("Content-Length"),
                        default=None,
                        source_field="Content-Length header",
                    )
            finally:
                close = getattr(head_resp, "close", None)
                if close is not None:
                    close()

        resp = self._make_request(
            "GET",
            f"{self.base}/items/{key}/file",
            stream=True,
            raise_for_status=False,
        )
        try:
            if resp.status_code == 204:
                raise RuntimeError("No stored file for this attachment (maybe a linked URL).")
            resp.raise_for_status()
        except BaseException:
            close = getattr(resp, "close", None)
            if close is not None:
                close()
            raise

        temp_path: pathlib.Path | None = None
        try:
            total = safe_int_coerce(
                resp.headers.get("Content-Length"),
                default=expected_size,
                source_field="Content-Length header",
            )
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent, delete=False) as fh:
                temp_path = pathlib.Path(fh.name)
                if use_progress and total and total > 0:
                    with FileProgressTracker(show_progress=True) as progress:
                        task_id = progress.add_file(dest.name, total)
                        for chunk in resp.iter_content(chunk_size=8192):
                            if chunk:
                                fh.write(chunk)
                                progress.update(task_id, advance=len(chunk))
                else:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())

            if expected_size is not None and temp_path.stat().st_size != expected_size:
                raise RuntimeError(
                    f"Size mismatch for {dest} (expected {expected_size}, got {temp_path.stat().st_size})"
                )
            if expected_md5:
                got_md5 = hash_file_md5(temp_path)
                if got_md5.casefold() != expected_md5.casefold():
                    raise RuntimeError(
                        f"Checksum mismatch for {dest} (expected {expected_md5}, got {got_md5})"
                    )
            os.replace(temp_path, dest)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            close = getattr(resp, "close", None)
            if close is not None:
                close()
        return dest

    def download_attachments_bulk(
        self,
        attachments: List[Dict[str, Any]],
        output_dir: pathlib.Path,
        *,
        skip_existing: bool = False,
        show_progress: Optional[bool] = None,
    ) -> BulkDownloadResult:
        """Download attachments into key-specific subdirectories.

        Continues past individual failures so one bad attachment does not abort the
        batch; inspect the returned report to see what failed.

        Args:
            attachments: Attachment records to download.
            output_dir: Destination directory, created if missing.
            skip_existing: Skip attachments whose file is already present.
            show_progress: Render a progress bar (needs `rich`).

        Returns:
            A list-compatible object of successful paths; its ``failures``
            attribute contains a key, filename, and error for every failure.
        """
        output_dir = pathlib.Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        use_progress = self.show_progress if show_progress is None else bool(show_progress)

        downloaded = BulkDownloadResult()

        def download_one(att: Dict[str, Any]) -> None:
            key, filename = "", ""
            try:
                if not isinstance(att, Mapping):
                    raise ValueError("Attachment record is not a mapping")
                data = attachment_data(att)
                key = str(att.get("key") or att.get("attachmentKey") or data.get("key") or "")
                filename = str(data.get("filename") or att.get("filename") or f"{key}.bin")
                if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                    raise ValueError("Missing or invalid attachment key")
                if filename in {"", ".", ".."} or pathlib.PurePath(filename).name != filename or "\\" in filename:
                    raise ValueError("Invalid attachment filename")
                key_dir = output_dir / key
                if key_dir.is_symlink():
                    raise ValueError("Attachment key directory is a symlink")
                if (key_dir / filename).is_symlink():
                    raise ValueError("Attachment destination is a symlink")
                links = att.get("links") or {}
                enclosure = links.get("enclosure") or {} if isinstance(links, Mapping) else {}
                size_value = data.get("filesize")
                if size_value is None and isinstance(enclosure, Mapping):
                    size_value = enclosure.get("length")
                size = safe_int_coerce(size_value, default=None, source_field="attachment filesize")
                path = self.download_attachment(
                    key, key_dir / filename, skip_existing=skip_existing,
                    expected_md5=data.get("md5") or None, expected_size=size,
                    show_progress=False,
                )
                downloaded.append(path)
            except Exception as exc:  # A bad record must not abort the batch.
                downloaded.failures.append({"key": key, "filename": filename, "error": str(exc)})

        if not use_progress:
            for att in attachments:
                download_one(att)
            return downloaded
        with ProgressTracker(show_progress=True) as progress:
            task_id = progress.add_task("Downloading", total=len(attachments))
            for att in attachments:
                download_one(att)
                progress.update(task_id, advance=1)
        return downloaded
