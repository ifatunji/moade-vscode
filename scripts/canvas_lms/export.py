"""Export Canvas courses to a Markdown directory tree.

Given a CanvasClient and a course id, `pull_course` materializes the course's
syllabus, assignments, modules, and published pages as Markdown files under a
destination directory whose name sorts naturally by academic term.

Layout written:

    <dest_root>/<term-prefix>--<course-code-slug>--<name-slug>/
        README.md                 # course metadata + manifest of pulled items
        syllabus.md               # course.syllabus_body (HTML -> Markdown)
        assignments/
            NNNN-<slug>.md        # one file per assignment (NNNN = pull order)
        modules/
            NNNN-<slug>.md        # one file per module, items listed inline
        pages/
            NNNN-<slug>.md        # one file per published page (if requested)

Each Markdown file carries a YAML frontmatter block with Canvas identifiers,
URLs, and a `pulled_at` timestamp so the snapshot is self-describing.

The pull is atomic: contents are written to a hidden staging directory and
swapped into place via rename. A killed pull leaves the previous snapshot
untouched.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import yaml
from markdownify import markdownify as _markdownify

try:
    from .canvas import CanvasClient
    from .exceptions import (
        CanvasAuthenticationError,
        CanvasHTTPError,
        CanvasNotFoundError,
        CanvasRateLimitError,
        CanvasValidationError,
    )
except ImportError:
    from canvas import CanvasClient  # type: ignore
    from exceptions import (  # type: ignore
        CanvasAuthenticationError,
        CanvasHTTPError,
        CanvasNotFoundError,
        CanvasRateLimitError,
        CanvasValidationError,
    )


_TERM_RE = re.compile(
    r"^(spring|summer|fall|winter|sp|su|fa|wi)[\s\-_]*([0-9]{2,4})\b",
    re.IGNORECASE,
)
_TERM_CODE = {
    "spring": "SP", "sp": "SP",
    "summer": "SU", "su": "SU",
    "fall": "FA", "fa": "FA",
    "winter": "WI", "wi": "WI",
}
_FULL_SEASON = {"sp": "spring", "su": "summer", "fa": "fall", "wi": "winter"}

# Stale staging dirs older than this are removed at the start of each pull.
_STAGING_TTL_SECONDS = 24 * 60 * 60


def slugify(value: str, *, max_len: int = 80) -> str:
    """Lowercase, ASCII, hyphen-separated slug.

    Truncation snaps back to the last word boundary so words are not cut
    mid-character. Empty input maps to 'untitled'.
    """
    if not value:
        return "untitled"
    normalized = unicodedata.normalize("NFKD", str(value))
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    lowered = ascii_only.lower()
    collapsed = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if not collapsed:
        return "untitled"
    if len(collapsed) <= max_len:
        return collapsed
    if collapsed[max_len:max_len + 1] == "-":
        return collapsed[:max_len]
    boundary = collapsed.rfind("-", 0, max_len)
    if boundary > 0:
        return collapsed[:boundary]
    return collapsed[:max_len].rstrip("-") or "untitled"


def _alnum(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _strip_alnum_prefix(later: str, earlier: str) -> str:
    """Strip the longest leading alphanumeric run that `later` shares with `earlier`.

    Comparison ignores hyphens. Returns `later` unchanged if no shared prefix.
    """
    if not later or not earlier:
        return later
    later_alnum = _alnum(later)
    earlier_alnum = _alnum(earlier)
    if not later_alnum or not earlier_alnum:
        return later
    common = 0
    while (
        common < len(later_alnum)
        and common < len(earlier_alnum)
        and later_alnum[common] == earlier_alnum[common]
    ):
        common += 1
    if common == 0:
        return later
    consumed = 0
    cut = 0
    while cut < len(later) and consumed < common:
        if later[cut].isalnum():
            consumed += 1
        cut += 1
    stripped = later[cut:].lstrip("-")
    return stripped or later


def _term_tokens(term_prefix: str) -> List[str]:
    """Yield candidate alphanumeric tokens for a term, ordered most-specific first.

    Example: '2025-FA' -> ['fall2025', 'fa2025', 'fall25', 'fa25', '2025fall', '2025fa', '25fall', '25fa']
    """
    match = re.match(r"^(\d{4})-([A-Z]{2})$", term_prefix or "")
    if not match:
        return []
    year, season = match.group(1), match.group(2).lower()
    yy = year[2:]
    full = _FULL_SEASON.get(season, season)
    seen = []
    for tok in (
        f"{full}{year}", f"{season}{year}",
        f"{full}{yy}", f"{season}{yy}",
        f"{year}{full}", f"{year}{season}",
        f"{yy}{full}", f"{yy}{season}",
    ):
        if tok not in seen:
            seen.append(tok)
    return seen


def parse_term_prefix(term: Optional[Dict[str, Any]]) -> str:
    """Return a sortable YYYY-XX prefix from a Canvas term dict.

    Falls back to the term name slug, then to "0000-XX" if nothing parses.
    """
    if not term:
        return "0000-XX"

    name = (term.get("name") or "").strip()
    if name:
        match = _TERM_RE.match(name)
        if match:
            season_raw, year_raw = match.group(1), match.group(2)
            code = _TERM_CODE.get(season_raw.lower(), season_raw.upper()[:2])
            year = year_raw if len(year_raw) == 4 else f"20{year_raw}"
            return f"{year}-{code}"

    start = term.get("start_at") or ""
    if isinstance(start, str) and len(start) >= 4 and start[:4].isdigit():
        return f"{start[:4]}-XX"

    if name:
        return slugify(name, max_len=20) or "0000-XX"
    return "0000-XX"


def course_dirname(course: Dict[str, Any]) -> str:
    """Compose the destination directory name for a course.

    Avoids repeating term tokens already present in course_code, and avoids
    repeating course_code tokens already present in name.
    """
    term_prefix = parse_term_prefix(course.get("term"))
    code_slug = slugify(course.get("course_code") or "", max_len=40)
    for token in _term_tokens(term_prefix):
        if _alnum(code_slug).startswith(token):
            code_slug = _strip_alnum_prefix(code_slug, token)
            break
    name_slug = slugify(course.get("name") or "", max_len=60)
    if code_slug:
        name_slug = _strip_alnum_prefix(name_slug, code_slug)
    parts = [p for p in (term_prefix, code_slug, name_slug) if p]
    return "--".join(parts)


def html_to_markdown(html: Optional[str]) -> str:
    """Convert Canvas HTML to Markdown. Returns empty string for falsy input."""
    if not html:
        return ""
    text = _markdownify(html, heading_style="ATX", bullets="*-+").strip()
    return re.sub(r"\n{3,}", "\n\n", text)


# Markdownify drops Canvas-specific HTML constructs that LLMs reading the
# rendered Markdown would otherwise have no way to know about. Detecting them
# lets the frontmatter advertise that the source had richer references than
# the body preserves, so a downstream tool can fall back to the html_url.
_LOSSY_PATTERNS = (
    ("math", re.compile(r"<math\b|class\s*=\s*[\"']?[^\"'>]*\bmath\b", re.IGNORECASE)),
    ("file_link", re.compile(r"instructure_file_link", re.IGNORECASE)),
    ("video", re.compile(r"instructure_video_thumbnail|<video\b", re.IGNORECASE)),
    ("audio", re.compile(r"instructure_audio_link|<audio\b", re.IGNORECASE)),
    ("module_redirect", re.compile(r"module_item_redirect", re.IGNORECASE)),
    ("iframe", re.compile(r"<iframe\b", re.IGNORECASE)),
    ("canvas_api_ref", re.compile(r"data-api-endpoint", re.IGNORECASE)),
)


def detect_lossy_constructs(html: Optional[str]) -> List[str]:
    """Return a sorted list of Canvas-specific constructs the HTML carried.

    These are the kinds of references that markdownify silently drops or
    flattens. The result is suitable for storage as a frontmatter field so
    LLM-mediated tooling can branch on the original richness.
    """
    if not html:
        return []
    return sorted({name for name, pattern in _LOSSY_PATTERNS if pattern.search(html)})


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _frontmatter(fields: Dict[str, Any]) -> str:
    """Render a flat dict as a YAML frontmatter block via PyYAML safe_dump."""
    body = yaml.safe_dump(
        dict(fields),
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
        width=10_000,
    )
    return f"---\n{body}---\n"


def _md_doc(
    fm_fields: Dict[str, Any],
    title: str,
    body: str,
    *,
    empty_body_text: str,
    lossy_html: Optional[str] = None,
) -> str:
    """Compose a Markdown document with frontmatter, H1 title, and body.

    If `lossy_html` is provided and contains Canvas-specific constructs that
    markdownify drops, a `lossy_constructs` field is injected into the
    frontmatter (only when non-empty) so LLM-mediated tooling knows the
    rendered body is a partial view of the source.
    """
    fields = dict(fm_fields)
    if lossy_html is not None:
        constructs = detect_lossy_constructs(lossy_html)
        if constructs:
            fields["lossy_constructs"] = constructs
    fm = _frontmatter(fields)
    body_block = body if body else empty_body_text
    return f"{fm}\n# {title}\n\n{body_block}\n"


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _course_html_url(domain: str, course_id: Any, suffix: str = "") -> str:
    base = f"https://{domain}/courses/{course_id}"
    return base + (suffix if suffix.startswith("/") else f"/{suffix}" if suffix else "")


def render_syllabus(course: Dict[str, Any], domain: str) -> str:
    raw = course.get("syllabus_body")
    body = html_to_markdown(raw)
    title = (course.get("name") or "").strip() or "Syllabus"
    return _md_doc(
        {
            "kind": "syllabus",
            "course_id": course.get("id"),
            "course_code": course.get("course_code"),
            "name": course.get("name"),
            "html_url": _course_html_url(domain, course.get("id"), "assignments/syllabus"),
            "pulled_at": _now_iso(),
        },
        f"Syllabus — {title}",
        body,
        empty_body_text="_(no syllabus body set on this course)_",
        lossy_html=raw,
    )


def render_assignment(assignment: Dict[str, Any], course_id: Any, domain: str) -> str:
    raw = assignment.get("description")
    body = html_to_markdown(raw)
    title = (assignment.get("name") or "").strip() or f"Assignment {assignment.get('id')}"
    return _md_doc(
        {
            "kind": "assignment",
            "canvas_id": assignment.get("id"),
            "course_id": course_id,
            "name": assignment.get("name"),
            "due_at": assignment.get("due_at"),
            "unlock_at": assignment.get("unlock_at"),
            "lock_at": assignment.get("lock_at"),
            "points_possible": assignment.get("points_possible"),
            "submission_types": list(assignment.get("submission_types") or []) or None,
            "published": assignment.get("published"),
            "html_url": assignment.get("html_url"),
            "pulled_at": _now_iso(),
        },
        title,
        body,
        empty_body_text="_(no description)_",
        lossy_html=raw,
    )


def _module_item_record(item: Dict[str, Any]) -> Dict[str, Any]:
    """Project a Canvas module item to the LLM-friendly fields we surface."""
    return {
        "canvas_id": item.get("id"),
        "type": item.get("type"),
        "title": (item.get("title") or "").strip() or None,
        "url": item.get("html_url") or item.get("url"),
        "indent": int(item.get("indent") or 0),
        "position": item.get("position"),
        "published": item.get("published"),
    }


def render_module(module: Dict[str, Any], course_id: Any, domain: str) -> str:
    items = module.get("items") or []
    fm = _frontmatter({
        "kind": "module",
        "canvas_id": module.get("id"),
        "course_id": course_id,
        "name": module.get("name"),
        "position": module.get("position"),
        "items_count": module.get("items_count"),
        "state": module.get("state"),
        "published": module.get("published"),
        "items": [_module_item_record(i) for i in items] or None,
        "pulled_at": _now_iso(),
    })
    title = (module.get("name") or "").strip() or f"Module {module.get('id')}"
    lines = [fm, f"# {title}", ""]
    if not items:
        lines.append("_(no items returned — pass include=['items'] to fetch them)_")
    else:
        for item in items:
            label = (item.get("title") or "").strip() or f"Item {item.get('id')}"
            kind = item.get("type") or "Item"
            url = item.get("html_url") or item.get("url") or ""
            indent = "    " * max(0, int(item.get("indent") or 0))
            link = f"[{label}]({url})" if url else label
            lines.append(f"{indent}* **{kind}** — {link}")
    lines.append("")
    return "\n".join(lines)


def render_page(page: Dict[str, Any], course_id: Any, domain: str) -> str:
    raw = page.get("body")
    body = html_to_markdown(raw)
    title = (page.get("title") or page.get("url") or "Untitled page").strip()
    return _md_doc(
        {
            "kind": "page",
            "page_id": page.get("page_id") or page.get("url"),
            "course_id": course_id,
            "title": page.get("title"),
            "url_slug": page.get("url"),
            "published": page.get("published"),
            "front_page": page.get("front_page"),
            "updated_at": page.get("updated_at"),
            "html_url": page.get("html_url"),
            "pulled_at": _now_iso(),
        },
        title,
        body,
        empty_body_text="_(no body)_",
        lossy_html=raw,
    )


def render_readme(
    course: Dict[str, Any],
    domain: str,
    counts: Dict[str, int],
    manifest: List[Dict[str, Any]],
    errors: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> str:
    fm = _frontmatter({
        "kind": "course",
        "canvas_id": course.get("id"),
        "course_code": course.get("course_code"),
        "name": course.get("name"),
        "term": (course.get("term") or {}).get("name"),
        "workflow_state": course.get("workflow_state"),
        "html_url": _course_html_url(domain, course.get("id")),
        "pulled_at": _now_iso(),
    })

    title = (course.get("name") or "").strip() or f"Course {course.get('id')}"
    code = course.get("course_code") or ""
    term = (course.get("term") or {}).get("name") or "(no term)"

    lines = [
        fm,
        f"# {title}",
        "",
        f"- **Course code:** {code}",
        f"- **Term:** {term}",
        f"- **Canvas ID:** {course.get('id')}",
        f"- **Canvas URL:** {_course_html_url(domain, course.get('id'))}",
        "",
        "## Snapshot summary",
        "",
        f"- assignments: {counts.get('assignments', 0)}",
        f"- modules: {counts.get('modules', 0)}",
        f"- pages: {counts.get('pages', 0)}",
        f"- syllabus_body: {'yes' if course.get('syllabus_body') else 'no'}",
    ]
    page_errors = (errors or {}).get("pages") or []
    if page_errors:
        lines.append(f"- page_fetch_errors: {len(page_errors)}")
    lines.extend([
        "",
        "Machine-readable manifest: [`MANIFEST.json`](MANIFEST.json) "
        "(stable schema for LLM/tooling consumption).",
        "",
        "## Manifest",
        "",
    ])
    for entry in manifest:
        kind = entry.get("kind", "")
        rel = entry.get("path", "")
        name = entry.get("name", "")
        lines.append(f"- `{rel}` — **{kind}** — {name}")
    if page_errors:
        lines.extend([
            "",
            "## Page fetch errors",
            "",
            "These pages were listed by Canvas but could not be retrieved.",
            "",
        ])
        for err in page_errors:
            slug = err.get("url_slug", "")
            title_e = err.get("title") or ""
            msg = err.get("error", "")
            label = f"{title_e} ({slug})" if title_e else slug
            lines.append(f"- {label}: {msg}")
    lines.append("")
    return "\n".join(lines)


def _index_prefix(index: int) -> str:
    return f"{index:04d}"


# Transient-failure retry: 5xx, rate-limit, and connection-level errors are
# retried with exponential backoff. 4xx (auth, not-found, validation) are not
# retried — they will not become success on a re-roll.
_RETRY_MAX_ATTEMPTS = 3
_RETRY_BASE_SECONDS = 1.0
_RETRY_CAP_SECONDS = 8.0


def _is_transient_canvas_error(err: BaseException) -> bool:
    """Return True if `err` is the kind of failure that's worth retrying."""
    if isinstance(err, CanvasRateLimitError):
        return True
    if isinstance(err, (CanvasAuthenticationError, CanvasNotFoundError)):
        return False
    if isinstance(err, CanvasHTTPError):
        status = getattr(err, "status_code", None)
        return isinstance(status, int) and status >= 500
    # requests-level connection/timeout exceptions surface as RuntimeError
    # subclasses through the Canvas client wrappers; their type names are the
    # most reliable signal across requests versions.
    name = type(err).__name__
    return name in {"ConnectionError", "Timeout", "ConnectTimeout", "ReadTimeout", "ChunkedEncodingError"}


def _retry_canvas(fn: Callable[[], Any], *, sleep: Callable[[float], None] = time.sleep) -> Any:
    """Call `fn()` with retry on transient Canvas errors.

    `sleep` is injectable so tests can run without real delays.
    """
    last_err: Optional[BaseException] = None
    for attempt in range(_RETRY_MAX_ATTEMPTS):
        try:
            return fn()
        except BaseException as err:  # noqa: BLE001
            if not _is_transient_canvas_error(err):
                raise
            last_err = err
            if attempt == _RETRY_MAX_ATTEMPTS - 1:
                break
            backoff = min(_RETRY_CAP_SECONDS, _RETRY_BASE_SECONDS * (2 ** attempt))
            sleep(backoff)
    assert last_err is not None
    raise last_err


def _check_writable(dest_root: Path) -> None:
    """Fail fast if `dest_root` is not writable.

    Tries to actually create + remove a temp file rather than trusting
    `os.access`, which is misleading on networked filesystems and inside
    sandboxes that lie about permissions.
    """
    dest_root.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".canvas-pull-writetest-",
            dir=str(dest_root),
            delete=True,
        ) as probe:
            probe.write(b"\0")
            probe.flush()
    except OSError as err:
        raise OSError(
            f"Destination not writable: {dest_root} ({err.__class__.__name__}: {err})"
        ) from err


def _validate_export_destination(dest_root: Path) -> None:
    """Reject broad or repository-root destinations before any export write.

    A pull replaces a generated course snapshot beneath ``dest_root``. The
    root filesystem, a home directory, and a Git worktree root are too broad
    to accept as that parent directory. A dedicated child export directory
    remains valid, including one nested inside a repository.
    """
    resolved = dest_root.expanduser().resolve()
    if resolved == resolved.parent:
        raise CanvasValidationError(
            "Canvas export destination cannot be a filesystem root."
        )
    if resolved == Path.home().resolve():
        raise CanvasValidationError(
            "Canvas export destination cannot be the home directory; use a dedicated child directory."
        )
    if (resolved / ".git").exists():
        raise CanvasValidationError(
            "Canvas export destination cannot be a Git worktree root; use a dedicated child directory."
        )


def _cleanup_stale_staging(dest_root: Path, dirname: str) -> None:
    """Remove staging directories left behind by killed previous pulls."""
    if not dest_root.exists():
        return
    cutoff = time.time() - _STAGING_TTL_SECONDS
    prefix = f".{dirname}.pulling-"
    try:
        entries = list(dest_root.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith(prefix):
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue


_MANIFEST_SCHEMA_VERSION = 1


def build_manifest_index(manifest: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    """Group manifest entries into {kind: {canvas_id: path}} for O(1) lookup.

    Skips entries without a canvas_id (e.g. the syllabus pseudo-entry) — they
    can be addressed by their well-known path. Canvas IDs are stringified so
    the JSON object is round-trippable across languages that lack int keys.
    """
    index: Dict[str, Dict[str, str]] = {}
    for entry in manifest:
        kind = entry.get("kind")
        canvas_id = entry.get("canvas_id")
        if not kind or canvas_id is None:
            continue
        index.setdefault(kind, {})[str(canvas_id)] = entry.get("path", "")
    return index


def build_lossy_index(manifest: List[Dict[str, Any]]) -> Dict[str, Dict[str, List[str]]]:
    """Group entries with lossy_constructs into {kind: {canvas_id: [...]}}.

    Lets a downstream tool answer "which assignments need html_url fallback?"
    without parsing every Markdown file's frontmatter.
    """
    index: Dict[str, Dict[str, List[str]]] = {}
    for entry in manifest:
        kind = entry.get("kind")
        canvas_id = entry.get("canvas_id")
        constructs = entry.get("lossy_constructs") or []
        if not kind or canvas_id is None or not constructs:
            continue
        index.setdefault(kind, {})[str(canvas_id)] = list(constructs)
    return index


def build_manifest_json(
    course: Dict[str, Any],
    domain: str,
    counts: Dict[str, int],
    manifest: List[Dict[str, Any]],
    errors: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Compose the MANIFEST.json payload for downstream tooling.

    Stable schema; bump _MANIFEST_SCHEMA_VERSION on any breaking change.
    """
    return {
        "schema_version": _MANIFEST_SCHEMA_VERSION,
        "pulled_at": _now_iso(),
        "course": {
            "canvas_id": course.get("id"),
            "course_code": course.get("course_code"),
            "name": course.get("name"),
            "term": (course.get("term") or {}).get("name"),
            "workflow_state": course.get("workflow_state"),
            "html_url": _course_html_url(domain, course.get("id")),
        },
        "counts": dict(counts),
        "manifest": list(manifest),
        "id_index": build_manifest_index(manifest),
        "lossy_index": build_lossy_index(manifest),
        "errors": dict(errors or {}),
    }


def _write_recovery_note(
    parent: Path, final: Path, tomb: Path, swap_err: BaseException, rollback_err: BaseException
) -> None:
    """Drop a note describing where the previous snapshot ended up.

    Called only when both the swap-in and the rollback failed — the user's
    previous data is intact at `tomb` but the expected path is empty.
    """
    note_path = parent / f".canvas-pull-recovery-{int(time.time())}.txt"
    body = (
        f"Canvas pull atomic swap failed at {_now_iso()}.\n"
        f"\n"
        f"Expected location:    {final}\n"
        f"Previous snapshot at: {tomb}\n"
        f"\n"
        f"To recover, rename the previous snapshot back into place:\n"
        f"    mv {tomb!s} {final!s}\n"
        f"\n"
        f"Original swap error:    {type(swap_err).__name__}: {swap_err}\n"
        f"Rollback rename error:  {type(rollback_err).__name__}: {rollback_err}\n"
    )
    try:
        note_path.write_text(body, encoding="utf-8")
    except OSError:
        # If we can't even write a note, the parent dir is in real trouble.
        pass


def _atomic_swap(staging: Path, final: Path) -> None:
    """Replace `final` with `staging`. Best-effort rollback on rename failure.

    If both the forward-swap and the rollback fail, a recovery note is
    written next to `final` pointing at the surviving previous snapshot.
    """
    if final.exists():
        tomb = final.with_name(f"{final.name}.old-{int(time.time())}")
        final.rename(tomb)
        try:
            staging.rename(final)
        except Exception as swap_err:
            try:
                tomb.rename(final)
            except Exception as rollback_err:
                _write_recovery_note(final.parent, final, tomb, swap_err, rollback_err)
                raise
            raise
        shutil.rmtree(tomb, ignore_errors=True)
    else:
        staging.rename(final)


_PAGE_FETCH_WORKERS = 8


def pull_course(
    client: CanvasClient,
    course_id: Union[int, str],
    dest_root: str,
    *,
    include_pages: bool = True,
    page_fetch_workers: int = _PAGE_FETCH_WORKERS,
    replace_existing: bool = False,
) -> Dict[str, Any]:
    """Pull a Canvas course to a Markdown directory under dest_root.

    ``course_id`` may be a numeric Canvas id or an opaque / SIS form
    accepted by the API (e.g. ``sis_course_id:AFRO151``).

    Writes to a hidden staging directory and atomically swaps it into place
    so a killed pull cannot corrupt the previous snapshot. Replacing an
    existing snapshot requires ``replace_existing=True``. Returns a manifest
    dict describing what was written.

    Page bodies are fetched in parallel (`page_fetch_workers` threads) since
    each is an independent HTTP round-trip. List/get_course calls retry on
    transient Canvas errors (5xx, rate limit, connection drops).
    """
    dest_root_path = Path(dest_root).expanduser().resolve()
    _validate_export_destination(dest_root_path)
    _check_writable(dest_root_path)

    course = _retry_canvas(
        lambda: client.get_course(course_id, include=["syllabus_body", "term"])
    )

    dirname = course_dirname(course)
    final_dir = dest_root_path / dirname
    if final_dir.exists() and not replace_existing:
        raise CanvasValidationError(
            f"Canvas export already exists at {final_dir}; pass replace_existing=True to replace it."
        )
    _cleanup_stale_staging(dest_root_path, dirname)
    staging = dest_root_path / f".{dirname}.pulling-{os.getpid()}-{int(time.time())}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    domain = client.domain

    try:
        # Syllabus
        _write(staging / "syllabus.md", render_syllabus(course, domain))

        # Assignments
        assignments = _retry_canvas(
            lambda: client.list_assignments(course_id, per_page=100)
        )
        assignments_sorted = sorted(
            assignments,
            key=lambda a: (
                a.get("due_at") or "9999-12-31T23:59:59Z",
                a.get("position") or 0,
                (a.get("name") or "").lower(),
            ),
        )
        assignment_entries: List[Dict[str, Any]] = []
        for idx, assignment in enumerate(assignments_sorted, start=1):
            slug = slugify(
                assignment.get("name") or f"assignment-{assignment.get('id')}",
                max_len=70,
            )
            rel = f"assignments/{_index_prefix(idx)}-{slug}.md"
            _write(staging / rel, render_assignment(assignment, course_id, domain))
            assignment_entries.append({
                "kind": "assignment",
                "path": rel,
                "name": assignment.get("name") or "",
                "canvas_id": assignment.get("id"),
                "lossy_constructs": detect_lossy_constructs(assignment.get("description")) or None,
            })

        # Modules
        modules = _retry_canvas(
            lambda: client.list_modules(course_id, include=["items"], per_page=100)
        )
        modules_sorted = sorted(modules, key=lambda m: m.get("position") or 0)
        module_entries: List[Dict[str, Any]] = []
        for idx, module in enumerate(modules_sorted, start=1):
            slug = slugify(module.get("name") or f"module-{module.get('id')}", max_len=70)
            rel = f"modules/{_index_prefix(idx)}-{slug}.md"
            _write(staging / rel, render_module(module, course_id, domain))
            module_entries.append({
                "kind": "module",
                "path": rel,
                "name": module.get("name") or "",
                "canvas_id": module.get("id"),
            })

        # Pages (only published) — list once, fetch bodies in parallel.
        page_entries: List[Dict[str, Any]] = []
        page_errors: List[Dict[str, Any]] = []
        if include_pages:
            try:
                pages = _retry_canvas(
                    lambda: client.list_pages(course_id, published=True, per_page=100)
                )
            except Exception as e:
                pages = []
                page_errors.append({
                    "url_slug": "",
                    "title": "(list_pages failed)",
                    "error": str(e),
                })
            pages_sorted = sorted(
                pages,
                key=lambda p: ((p.get("title") or p.get("url") or "").lower(), p.get("page_id") or 0),
            )
            # Pre-allocate ordered slots so the NNNN- prefix tracks the sort
            # order regardless of network completion order.
            indexed: List[Tuple[int, Dict[str, Any], Optional[str]]] = []
            for idx, summary in enumerate(pages_sorted, start=1):
                url_slug = summary.get("url") or summary.get("page_id")
                if not url_slug:
                    page_errors.append({
                        "url_slug": "",
                        "title": summary.get("title") or "",
                        "error": "no url or page_id in summary",
                    })
                    continue
                indexed.append((idx, summary, str(url_slug)))

            results: Dict[int, Tuple[Dict[str, Any], str]] = {}
            workers = max(1, min(page_fetch_workers, len(indexed))) if indexed else 1
            if indexed:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    future_to_meta = {
                        ex.submit(_retry_canvas, lambda s=slug: client.get_page(course_id, s)): (idx, summary, slug)
                        for idx, summary, slug in indexed
                    }
                    for future in as_completed(future_to_meta):
                        idx, summary, slug = future_to_meta[future]
                        try:
                            page = future.result()
                        except Exception as e:
                            page_errors.append({
                                "url_slug": slug,
                                "title": summary.get("title") or "",
                                "error": str(e),
                            })
                            continue
                        results[idx] = (page, slug)

            for idx in sorted(results):
                page, slug = results[idx]
                file_slug = slugify(page.get("title") or slug, max_len=70)
                rel = f"pages/{_index_prefix(idx)}-{file_slug}.md"
                _write(staging / rel, render_page(page, course_id, domain))
                page_entries.append({
                    "kind": "page",
                    "path": rel,
                    "name": page.get("title") or slug,
                    "canvas_id": page.get("page_id"),
                    "lossy_constructs": detect_lossy_constructs(page.get("body")) or None,
                })

        counts = {
            "assignments": len(assignment_entries),
            "modules": len(module_entries),
            "pages": len(page_entries),
            "page_errors": len(page_errors),
        }

        syllabus_entry: Dict[str, Any] = {
            "kind": "syllabus",
            "path": "syllabus.md",
            "name": "Syllabus",
            "canvas_id": course.get("id"),
            "lossy_constructs": detect_lossy_constructs(course.get("syllabus_body")) or None,
        }
        manifest = [
            syllabus_entry,
            *assignment_entries,
            *module_entries,
            *page_entries,
        ]

        errors = {"pages": page_errors} if page_errors else {}

        _write(staging / "README.md", render_readme(course, domain, counts, manifest, errors))
        manifest_json = build_manifest_json(course, domain, counts, manifest, errors)
        _write(
            staging / "MANIFEST.json",
            json.dumps(manifest_json, ensure_ascii=False, indent=2) + "\n",
        )

        _atomic_swap(staging, final_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return {
        "course_id": course.get("id"),
        "course_code": course.get("course_code"),
        "course_name": course.get("name"),
        "term": (course.get("term") or {}).get("name"),
        "dest": str(final_dir),
        "counts": counts,
        "manifest": manifest,
        "errors": errors,
    }


__all__ = [
    "build_lossy_index",
    "build_manifest_index",
    "build_manifest_json",
    "course_dirname",
    "detect_lossy_constructs",
    "html_to_markdown",
    "parse_term_prefix",
    "pull_course",
    "render_assignment",
    "render_module",
    "render_page",
    "render_readme",
    "render_syllabus",
    "slugify",
]
