"""A local full-text search index over attachment text.

Builds a SQLite FTS table from extracted PDF text so you can grep your
library's contents, not just its metadata."""

from __future__ import annotations

import pathlib
import sqlite3
from typing import Any, Dict, List, Optional

from .db import ZoteroDB
from .models import safe_str_coerce
from .pdf import PDFExtractionResult, default_cache_dir, extract_pdf_text, read_text_file
from .progress import ProgressTracker
from .util import html_to_markdown

def default_fulltext_index_path() -> pathlib.Path:
    """Return the default location of the local full-text index."""
    return default_cache_dir() / "fulltext_index.sqlite"


def ensure_fulltext_tables(conn: sqlite3.Connection) -> bool:
    """Create the full-text search tables if they are missing.

    Args:
        conn: Open sqlite3 connection to the index database.

    Returns:
        True if FTS is available, False when this sqlite build lacks it.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS docs_plain (
            attachment_key TEXT PRIMARY KEY,
            parent_key TEXT,
            path TEXT,
            mtime REAL,
            content TEXT
        )
        """
    )
    fts_available = True
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
                attachment_key,
                parent_key,
                path,
                content
            )
            """
        )
    except sqlite3.OperationalError:
        fts_available = False
    conn.commit()
    return fts_available


def build_fulltext_index(
    zdb: ZoteroDB,
    *,
    index_path: pathlib.Path,
    max_pages: Optional[int] = 20,
    max_chars: Optional[int] = 250000,
    overwrite: bool = False,
    parent_key: Optional[str] = None,
    show_progress: bool = False,
) -> Dict[str, Any]:
    """Extract text from attachments and index it for searching.

    Incremental: attachments already indexed at their current version are
    skipped, so re-running after adding a few PDFs is cheap.

    Args:
        zdb: Local database explorer.
        index_path: Where the index lives.
        library_id: Restrict to one library.
        collection_ids: Restrict to these collections.
        limit: Maximum attachments to process.
        max_pages: Page limit per PDF.
        max_chars: Character limit per document.
        cache_dir: Cache directory for extracted text.
        rebuild: Discard the existing index first.

    Returns:
        A report of documents indexed, skipped, and failed.
    """
    attachments = zdb.list_attachment_records(parent_key=parent_key)
    index_file = pathlib.Path(index_path).expanduser()
    index_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(index_file)
    try:
        fts_available = ensure_fulltext_tables(conn)
        if overwrite:
            conn.execute("DELETE FROM docs_plain")
            if fts_available:
                conn.execute("DELETE FROM docs_fts")
            conn.commit()

        indexed = 0
        skipped = 0
        errors = 0
        err_rows: List[Dict[str, Any]] = []
        exts = {".pdf", ".txt", ".md", ".markdown", ".html", ".htm"}
        iter_records = attachments
        progress = ProgressTracker(show_progress=show_progress)
        with progress:
            task_id = progress.add_task("Indexing full-text", total=len(iter_records))
            for rec in iter_records:
                try:
                    attachment_key = safe_str_coerce(rec.get("attachmentKey"), default=None, source_field="attachmentKey")
                    parent = safe_str_coerce(rec.get("parentKey"), default="", source_field="parentKey") or ""
                    resolved = safe_str_coerce(rec.get("resolvedPath"), default=None, source_field="resolvedPath")
                    if not attachment_key or not resolved:
                        skipped += 1
                        progress.update(task_id, advance=1)
                        continue
                    p = pathlib.Path(resolved).expanduser()
                    if not p.exists() or not p.is_file():
                        skipped += 1
                        progress.update(task_id, advance=1)
                        continue
                    if p.suffix.lower() not in exts:
                        skipped += 1
                        progress.update(task_id, advance=1)
                        continue

                    mtime = p.stat().st_mtime
                    row = conn.execute(
                        "SELECT mtime FROM docs_plain WHERE attachment_key = ?",
                        (attachment_key,),
                    ).fetchone()
                    if row is not None and float(row[0] or 0.0) >= mtime:
                        skipped += 1
                        progress.update(task_id, advance=1)
                        continue

                    if p.suffix.lower() == ".pdf":
                        extracted = extract_pdf_text(p, max_pages=max_pages, max_chars=max_chars)
                        text = extracted.text if isinstance(extracted, PDFExtractionResult) else extracted
                    elif p.suffix.lower() in {".html", ".htm"}:
                        text = html_to_markdown(read_text_file(p, max_chars=max_chars))
                    else:
                        text = read_text_file(p, max_chars=max_chars)
                    if not text.strip():
                        skipped += 1
                        progress.update(task_id, advance=1)
                        continue

                    conn.execute(
                        """
                        INSERT INTO docs_plain(attachment_key, parent_key, path, mtime, content)
                        VALUES(?, ?, ?, ?, ?)
                        ON CONFLICT(attachment_key) DO UPDATE SET
                            parent_key = excluded.parent_key,
                            path = excluded.path,
                            mtime = excluded.mtime,
                            content = excluded.content
                        """,
                        (attachment_key, parent, str(p), mtime, text),
                    )
                    if fts_available:
                        conn.execute("DELETE FROM docs_fts WHERE attachment_key = ?", (attachment_key,))
                        conn.execute(
                            "INSERT INTO docs_fts(attachment_key, parent_key, path, content) VALUES (?, ?, ?, ?)",
                            (attachment_key, parent, str(p), text),
                        )
                    indexed += 1
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    err_rows.append(
                        {
                            "attachmentKey": rec.get("attachmentKey"),
                            "path": rec.get("resolvedPath"),
                            "error": str(exc),
                        }
                    )
                finally:
                    progress.update(task_id, advance=1)

        conn.commit()
        return {
            "index_path": str(index_file),
            "attachments_total": len(attachments),
            "indexed": indexed,
            "skipped": skipped,
            "errors": errors,
            "fts_available": fts_available,
            "error_samples": err_rows[:20],
        }
    finally:
        conn.close()


def search_fulltext_index(
    *,
    index_path: pathlib.Path,
    query: str,
    limit: int = 20,
) -> Dict[str, Any]:
    """Search the local full-text index.

    Args:
        index_path: Index database.
        query: Search text, in sqlite FTS syntax.
        limit: Maximum hits to return.

    Returns:
        Matching documents with a snippet of surrounding text.
    """
    index_file = pathlib.Path(index_path).expanduser()
    if not index_file.exists():
        raise FileNotFoundError(f"Index file not found: {index_file}")
    conn = sqlite3.connect(index_file)
    conn.row_factory = sqlite3.Row
    try:
        has_fts = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs_fts'"
        ).fetchone() is not None
        rows: List[Dict[str, Any]] = []
        if has_fts:
            sql = """
                SELECT
                    attachment_key,
                    parent_key,
                    path,
                    snippet(docs_fts, 3, '[', ']', ' ... ', 20) AS snippet,
                    bm25(docs_fts) AS rank
                FROM docs_fts
                WHERE docs_fts MATCH ?
                ORDER BY rank
                LIMIT ?
            """
            data = conn.execute(sql, (query, max(limit, 1))).fetchall()
            rows = [dict(r) for r in data]
        else:
            like = f"%{query}%"
            sql = """
                SELECT attachment_key, parent_key, path, substr(content, 1, 300) AS snippet
                FROM docs_plain
                WHERE content LIKE ?
                LIMIT ?
            """
            data = conn.execute(sql, (like, max(limit, 1))).fetchall()
            rows = [dict(r) for r in data]
        return {"index_path": str(index_file), "query": query, "count": len(rows), "results": rows}
    finally:
        conn.close()
