"""Guarded replacement of one stored Zotero PDF with an OCR copy.

This is a building block for a reviewed workflow, not an OCR engine: callers
must establish the work/edition and visually inspect the original and output.
It never creates or deletes Zotero items and uses the caller's scoped client.
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import re
import shutil
import tempfile
import time
import unicodedata
from typing import Any

import requests
from pypdf import PdfReader

from .pdf_guard import PdfVerificationError, verify_pdf_identity, verify_stored_pdf


class OCRReplacementError(PdfVerificationError):
    """A guarded replacement failed after its recoverable original was saved."""

    def __init__(self, *, attachment_key: str, backup_path: pathlib.Path,
                 phase: str, write_status: str, cause: Exception):
        self.attachment_key = attachment_key
        self.backup_path = backup_path
        self.phase = phase
        self.write_status = write_status
        self.cause_type = type(cause).__name__
        super().__init__(
            f'OCR replacement failed at {phase}; write status: {write_status}; '
            f'attachment: {attachment_key}; verified original backup: {backup_path}; '
            f'cause: {self.cause_type}. Re-read Zotero before retrying.'
        )


def _normalized_text(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFKC', text).split())


def _md5(path: pathlib.Path) -> str:
    h = hashlib.md5()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _outlines(reader: PdfReader, entries: Any) -> list[Any]:
    result = []
    for entry in entries:
        if isinstance(entry, list):
            result.append(_outlines(reader, entry))
        else:
            title = str(getattr(entry, 'title', ''))
            page = reader.get_destination_page_number(entry)
            if not title or page is None or page < 0:
                raise PdfVerificationError('Cannot verify PDF outline destination')
            result.append((title, page))
    return result


def validate_ocr_copy(original: pathlib.Path, ocr: pathlib.Path, target_pages: set[int]) -> None:
    """Fail closed when identity-independent page, text, or structure checks fail."""
    if not target_pages:
        raise PdfVerificationError('Identify the pages requiring OCR')
    for path in (original, ocr):
        with path.open('rb') as f:
            if f.read(5) != b'%PDF-':
                raise PdfVerificationError('File is not a PDF')
    try:
        before, after = PdfReader(original), PdfReader(ocr)
        if before.is_encrypted or after.is_encrypted:
            raise PdfVerificationError('Encrypted PDFs require manual review')
        if not before.pages or len(before.pages) != len(after.pages):
            raise PdfVerificationError('PDF page count changed')
        if min(target_pages) < 1 or max(target_pages) > len(before.pages):
            raise PdfVerificationError('OCR target page is out of range')
        for reader in (before, after):
            root = reader.trailer['/Root']
            names = root.get('/Names')
            if names is not None:
                names = names.get_object()
            if root.get('/AcroForm') or (names and names.get('/EmbeddedFiles')):
                raise PdfVerificationError('PDF forms or embedded files require manual review')
            if any(page.get('/Annots') for page in reader.pages):
                raise PdfVerificationError('PDF annotations or links require manual review')
        if _outlines(before, before.outline) != _outlines(after, after.outline):
            raise PdfVerificationError('PDF outlines or destinations changed')
        for index, (old, new) in enumerate(zip(before.pages, after.pages, strict=True), 1):
            if (old.mediabox != new.mediabox or old.cropbox != new.cropbox
                    or old.get('/Rotate', 0) != new.get('/Rotate', 0)):
                raise PdfVerificationError(f'PDF page geometry changed on page {index}')
            old_text = _normalized_text(old.extract_text() or '')
            new_text = _normalized_text(new.extract_text() or '')
            if index in target_pages:
                if len(new_text) < 20 or len(new_text) <= len(old_text):
                    raise PdfVerificationError(f'Page {index} did not gain sufficient searchable text')
                if old_text and old_text not in new_text:
                    raise PdfVerificationError(f'Existing text changed on target page {index}')
            elif old_text != new_text:
                raise PdfVerificationError(f'Existing text lost or changed on page {index}')
    except PdfVerificationError:
        raise
    except Exception as exc:
        raise PdfVerificationError(f'Cannot validate PDF structure or text: {exc}') from exc


def replace_ocr_attachment(
    client: Any, *, parent_key: str, attachment_key: str,
    collection_key: str | None, expected_md5: str, ocr_path: pathlib.Path,
    expected_ocr_sha256: str, target_pages: set[int],
    quiescence_confirmed: bool = False, backup_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Replace bytes of a stored attachment, after scope and backup checks.

    The client must already be bound to the resolved user/group library.
    ``collection_key=None`` means an explicitly resolved whole-library target,
    not an unresolved collection. The caller must confirm exact publication,
    edition, completeness, visual fidelity and quiescence before calling.
    The file hash condition does not atomically lock annotations in Zotero.
    """
    if quiescence_confirmed is not True:
        raise PdfVerificationError('Concurrent annotation editing must be paused and confirmed')
    if not re.fullmatch(r'[A-Za-z0-9]{8}', parent_key) or not re.fullmatch(r'[A-Za-z0-9]{8}', attachment_key):
        raise PdfVerificationError('Invalid Zotero item key')
    if collection_key is not None and not re.fullmatch(r'[A-Za-z0-9]{8}', collection_key):
        raise PdfVerificationError('Invalid Zotero collection key')
    if not re.fullmatch(r'[a-fA-F0-9]{32}', expected_md5):
        raise PdfVerificationError('Expected original MD5 is required')
    expected_md5 = expected_md5.lower()
    if not re.fullmatch(r'[a-fA-F0-9]{64}', expected_ocr_sha256):
        raise PdfVerificationError('SHA-256 of the visually reviewed OCR copy is required')
    ocr_path = pathlib.Path(ocr_path)
    parent = client.get_item(parent_key)
    attachment = client.get_item(attachment_key)
    data = attachment.get('data', {})
    if data.get('parentItem') != parent_key or data.get('itemType') != 'attachment':
        raise PdfVerificationError('Attachment does not belong to the specified parent')
    if data.get('linkMode') not in ('imported_file', 'imported_url') or data.get('contentType') != 'application/pdf':
        raise PdfVerificationError('Only stored Zotero PDF attachments can be replaced')
    if str(data.get('md5') or '').lower() != expected_md5:
        raise PdfVerificationError('Stored attachment hash differs from expected original')
    if collection_key is not None and collection_key not in parent.get('data', {}).get('collections', []):
        raise PdfVerificationError('Parent is outside the requested collection')
    if client.list_children(attachment_key, limit=1, start=0):
        raise PdfVerificationError('Attachment has Zotero children or annotations; review required')
    client.assert_library_writable(action='replace OCR attachment')
    with tempfile.TemporaryDirectory(prefix='moade-add-ocr-') as tmp:
        candidate = pathlib.Path(tmp) / 'ocr.pdf'
        shutil.copyfile(ocr_path, candidate)
        os.chmod(candidate, 0o600)
        digest = hashlib.sha256()
        with candidate.open('rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
        candidate_sha256 = digest.hexdigest()
        if candidate_sha256 != expected_ocr_sha256.lower():
            raise PdfVerificationError('OCR copy differs from the visually reviewed bytes')
        verify_pdf_identity(candidate, parent)
        original = pathlib.Path(tmp) / 'original.pdf'
        client.download_attachment(attachment_key, original, expected_md5=expected_md5)
        if _md5(original) != expected_md5:
            raise PdfVerificationError('Downloaded original does not match expected hash')
        validate_ocr_copy(original, candidate, target_pages)
        new_md5 = _md5(candidate)
        if new_md5 == expected_md5:
            raise PdfVerificationError('OCR copy is identical to original')
        root = pathlib.Path(backup_root) if backup_root is not None else pathlib.Path.home() / 'Library/Application Support/Moade/add-pdf-backups'
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o077:
            raise PdfVerificationError('Backup directory must be private and not a symlink')
        backup_dir = pathlib.Path(tempfile.mkdtemp(prefix=f'{attachment_key}-', dir=root))
        backup = backup_dir / 'original.pdf'
        fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as dest, original.open('rb') as source:
            shutil.copyfileobj(source, dest)
        if _md5(backup) != expected_md5:
            raise PdfVerificationError('Backup hash verification failed')
        phase = 'pre-upload verification'
        write_status = 'not attempted'
        try:
            if client.get_item(parent_key) != parent or client.get_item(attachment_key) != attachment:
                raise PdfVerificationError('Parent or attachment changed during verification; retry')
            if client.list_children(attachment_key, limit=1, start=0):
                raise PdfVerificationError('Attachment gained children or annotations; review required')
            phase = 'upload authorization'
            # Authorization can itself associate an already-stored file.
            write_status = 'may have been applied'
            auth = client.request_upload_authorization(
                attachment_key, md5=new_md5, filename=data['filename'],
                filesize=candidate.stat().st_size, mtime_ms=int(time.time() * 1000),
                content_type='application/pdf', if_match=expected_md5, params=True,
            )
            if auth.get('exists') not in (1, True, '1'):
                url, upload_key = auth.get('url'), auth.get('uploadKey')
                if not url or not upload_key:
                    raise PdfVerificationError('Upload authorization is incomplete')
                # Recheck after authorization, before registering any new file.
                phase = 'annotation recheck after authorization'
                if client.list_children(attachment_key, limit=1, start=0):
                    raise PdfVerificationError('Annotation appeared during upload authorization')
                phase = 'file transfer'
                params = auth.get('params')
                if params:
                    form = params if isinstance(params, dict) else {p['name']: p['value'] for p in params}
                    with candidate.open('rb') as f:
                        response = requests.post(url, data=form, files={'file': (data['filename'], f, 'application/pdf')}, timeout=client.upload_timeout)
                else:
                    body = auth.get('prefix', '').encode() + candidate.read_bytes() + auth.get('suffix', '').encode()
                    response = requests.post(url, data=body, headers={'Content-Type': auth.get('contentType', 'application/octet-stream')}, timeout=client.upload_timeout)
                response.raise_for_status()
                phase = 'annotation recheck before registration'
                if client.list_children(attachment_key, limit=1, start=0):
                    raise PdfVerificationError('Annotation appeared during file transfer')
                phase = 'upload registration'
                client.register_upload(attachment_key, upload_key, if_match=expected_md5)
            phase = 'stored-byte readback'
            verify_stored_pdf(client, attachment_key, new_md5)
            phase = 'post-write state verification'
            fresh_parent = client.get_item(parent_key)
            if fresh_parent != parent:
                raise PdfVerificationError('Parent changed; re-evaluate target')
            fresh = client.get_item(attachment_key).get('data', {})
            if fresh.get('parentItem') != parent_key or str(fresh.get('md5') or '').lower() != new_md5:
                raise PdfVerificationError('Attachment parent or hash did not verify')
            if client.list_children(attachment_key, limit=1, start=0):
                raise PdfVerificationError('Annotation appeared during replacement; review and reconcile')
        except Exception as exc:
            raise OCRReplacementError(attachment_key=attachment_key, backup_path=backup,
                                      phase=phase, write_status=write_status, cause=exc) from exc
        return {'status': 'verified', 'attachment_key': attachment_key, 'md5': new_md5,
                'backup': str(backup), 'backup_md5': expected_md5,
                'concurrency': 'quiescence confirmed; annotation changes are not atomically locked'}
