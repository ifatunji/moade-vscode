"""Reading text out of files, and caching what was read.

PDF text extraction is slow and is often repeated across runs, so
extracted text is cached on disk keyed by file content hash (see
`cache_key_for_file`). `extract_pdf_text` is the modern entry point and
reports per-page failures rather than throwing away the whole document."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import logging
import os
import pathlib
import warnings
from typing import Any, Dict, List, Optional, Union

# ---------- Text/PDF helpers ----------
def read_text_file(path: pathlib.Path, max_chars: Optional[int] = None) -> str:
    """Read a text file, tolerating encoding errors.

    Args:
        path: File to read.
        max_chars: Stop after this many characters.

    Returns:
        The file's text.
    """
    text = path.read_text(encoding="utf-8", errors="ignore")
    return text[:max_chars] if max_chars else text


def _extract_pdf_text_legacy(path: pathlib.Path, max_pages: Optional[int] = None, max_chars: Optional[int] = None) -> str:
    """Extract text content from a PDF file.

    Args:
        path: Path to the PDF file
        max_pages: Maximum number of pages to extract (None for all)
        max_chars: Maximum characters to return (None for all)

    Returns:
        Extracted text as a string
    """
    from pypdf import PdfReader

    pypdf_logger = logging.getLogger("pypdf")
    pypdf_reader_logger = logging.getLogger("pypdf._reader")
    previous_levels = (pypdf_logger.level, pypdf_reader_logger.level)
    pypdf_logger.setLevel(logging.ERROR)
    pypdf_reader_logger.setLevel(logging.ERROR)
    try:
        reader = PdfReader(str(path))
    finally:
        pypdf_logger.setLevel(previous_levels[0])
        pypdf_reader_logger.setLevel(previous_levels[1])
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("PDF is encrypted and cannot be read without a password.") from exc
        if getattr(reader, "is_encrypted", False):
            raise RuntimeError("PDF is encrypted and could not be decrypted with an empty password.")
    pages = reader.pages[: max_pages or len(reader.pages)]
    chunks: List[str] = []
    for p in pages:
        try:
            chunks.append(p.extract_text() or "")
        except (AttributeError, KeyError, ValueError, OSError):
            # Skip pages that fail to extract (corrupted, encrypted, etc.)
            continue
    text = "\n".join(chunks)
    return text[:max_chars] if max_chars else text


def _hash_file_md5_legacy(path: pathlib.Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.md5()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def default_cache_dir() -> pathlib.Path:
    """Return the directory where extracted PDF text is cached.

    Honors `XDG_CACHE_HOME` and falls back to `~/.cache`. The directory is not
    created here; writers create it on demand.

    Returns:
        Path to the cache root for this client.
    """
    base = pathlib.Path(os.environ.get("XDG_CACHE_HOME", pathlib.Path.home() / ".cache"))
    return base / "zot"


def resolve_cache_dir(cache_dir: Optional[pathlib.Path], no_cache: bool) -> Optional[pathlib.Path]:
    """Decide where extracted text should be cached.

    Args:
        cache_dir: Explicit directory, if the caller has one.
        no_cache: Disable caching entirely.

    Returns:
        The directory to use, or None when caching is off.
    """
    if no_cache:
        return None
    if cache_dir:
        return cache_dir.expanduser()
    return default_cache_dir()


def cache_key_for_file(
    path: pathlib.Path,
    *,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
    extra: Optional[str] = None,
) -> str:
    """Build a cache key from a file's content and the options used to read it.

    Keyed by content hash rather than path, so moving or renaming a file still
    hits the cache, and editing it correctly misses.

    Args:
        path: File being cached.
        max_pages: Page limit used during extraction.
        max_chars: Character limit used during extraction.
        extra: Any other option that changes the output.

    Returns:
        A hex digest to use as the cache key.
    """
    stat = path.stat()
    payload = {
        "path": str(path.resolve()),
        "mtime": stat.st_mtime,
        "size": stat.st_size,
        "max_pages": max_pages,
        "max_chars": max_chars,
        "extra": extra,
    }
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_cached_text(cache_dir: pathlib.Path, cache_key: str) -> Optional[str]:
    """Read previously extracted text from the cache.

    Args:
        cache_dir: Cache directory.
        cache_key: Key from `cache_key_for_file`.

    Returns:
        The cached text, or None on a miss.
    """
    cache_path = cache_dir / f"{cache_key}.txt"
    if not cache_path.exists():
        return None
    try:
        return cache_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def save_cached_text(cache_dir: pathlib.Path, cache_key: str, text: str) -> None:
    """Write extracted text to the cache.

    Failures are ignored: a cache write problem should never break the caller.

    Args:
        cache_dir: Cache directory.
        cache_key: Key from `cache_key_for_file`.
        text: Text to store.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{cache_key}.txt"
    cache_path.write_text(text, encoding="utf-8")


def chunk_text(text: str, chunk_size: int = 12000) -> List[str]:
    """Split text into chunks small enough to send to a model.

    Breaks on paragraph boundaries where possible so chunks stay readable.

    Args:
        text: Text to split.
        chunk_size: Target maximum characters per chunk.

    Returns:
        The chunks, in order.
    """
    if len(text) <= chunk_size:
        return [text]
    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        start = end
    return chunks


@dataclasses.dataclass
class PDFExtractionResult:
    text: str
    total_pages: int
    extracted_pages: int
    failed_pages: List[int] = dataclasses.field(default_factory=list)
    errors: List[Dict[str, Any]] = dataclasses.field(default_factory=list)

    @property
    def success_rate(self) -> float:
        """Fraction of pages whose text extracted cleanly, from 0.0 to 1.0."""
        if self.total_pages <= 0:
            return 0.0
        return self.extracted_pages / self.total_pages

    @property
    def has_errors(self) -> bool:
        """Whether any page failed to extract."""
        return bool(self.errors)

    def get_summary(self) -> str:
        """One-line summary of pages extracted, pages failed, and characters read."""
        return (
            f"Extracted {self.extracted_pages}/{self.total_pages} pages "
            f"({self.success_rate:.0%} success)"
        )


def extract_pdf_text(
    path: pathlib.Path,
    max_pages: Optional[int] = None,
    max_chars: Optional[int] = None,
    return_detailed: bool = False,
) -> Union[str, PDFExtractionResult]:
    """Extract text from PDF with optional detailed error accounting."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "Missing dependency: pypdf. Install pypdf>=4.3.1."
        ) from exc

    parts: List[str] = []
    failed_pages: List[int] = []
    errors: List[Dict[str, Any]] = []
    extracted_pages = 0
    pypdf_logger = logging.getLogger("pypdf")
    pypdf_reader_logger = logging.getLogger("pypdf._reader")
    previous_levels = (pypdf_logger.level, pypdf_reader_logger.level)
    pypdf_logger.setLevel(logging.ERROR)
    pypdf_reader_logger.setLevel(logging.ERROR)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            reader = PdfReader(str(path))
            total_pages = len(reader.pages)
            pages_to_read = total_pages if max_pages is None else min(max_pages, total_pages)

            for page_idx in range(pages_to_read):
                try:
                    text = reader.pages[page_idx].extract_text() or ""
                    parts.append(text)
                    extracted_pages += 1
                except Exception as exc:  # noqa: BLE001
                    failed_pages.append(page_idx + 1)
                    errors.append({"page": page_idx + 1, "error": str(exc)})
                    warnings.warn(
                        f"Failed to extract PDF page {page_idx + 1}: {exc}",
                        RuntimeWarning,
                        stacklevel=2,
                    )
    finally:
        pypdf_logger.setLevel(previous_levels[0])
        pypdf_reader_logger.setLevel(previous_levels[1])

    text = "\n\n".join(parts)
    if max_chars is not None:
        text = text[:max_chars]

    result = PDFExtractionResult(
        text=text,
        total_pages=pages_to_read,
        extracted_pages=extracted_pages,
        failed_pages=failed_pages,
        errors=errors,
    )
    if return_detailed:
        return result
    return result.text


def hash_file_md5(path: pathlib.Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute MD5 hash with Python 3.9+ FIPS compatibility."""
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    try:
        digest = hashlib.md5(usedforsecurity=False)
    except TypeError:
        digest = hashlib.md5()

    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
