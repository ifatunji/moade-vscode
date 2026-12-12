"""Small shared helpers with no better home.

Argument coercion for the CLI, payload unwrapping, HTML-to-Markdown for
notes, and signed-URL generation for attachment sharing. If a helper is
used by two unrelated layers and is only a few lines, it lives here."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import importlib
import importlib.util
import pathlib
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

# Export presets live here, not in `ai`, because `api` needs them and `ai`
# depends on `api` -- keeping them in a leaf module avoids an import cycle.
EXPORT_PRESETS: Dict[str, Dict[str, str]] = {
    "bib": {"format": "bib"},
    "bibtex": {"format": "bibtex"},
    "biblatex": {"format": "biblatex"},
    "ris": {"format": "ris"},
    "csljson": {"format": "csljson"},
}
from .pdf import read_text_file

# ---------- CLI helpers ----------
def parse_exclude_types(exclude_types_str: Optional[str]) -> Optional[List[str]]:
    """Parse comma-separated exclude types string into a list."""
    if not exclude_types_str:
        return None
    types = [t.strip() for t in exclude_types_str.split(",") if t.strip()]
    return types if types else None


def parse_comma_separated_ints(values_str: Optional[str], name: str = "value") -> Optional[List[int]]:
    """Parse comma-separated integer string into a list."""
    if not values_str:
        return None
    result: List[int] = []
    for part in values_str.split(","):
        part = part.strip()
        if part:
            try:
                result.append(int(part))
            except ValueError as exc:
                raise SystemExit(f"Invalid {name}: {part}") from exc
    return result if result else None


def parse_comma_separated_str(values_str: Optional[str]) -> Optional[List[str]]:
    """Split a comma-separated option value into a list.

    Args:
        values_str: Raw option value, or None.

    Returns:
        Trimmed non-empty parts, or None when nothing was given.
    """
    if not values_str:
        return None
    parts = [p.strip() for p in values_str.split(",") if p.strip()]
    return parts if parts else None


def load_lines(path: pathlib.Path) -> List[str]:
    """Read a file into a list of non-empty, stripped lines.

    Args:
        path: File to read.

    Returns:
        The lines, with blanks removed.
    """
    lines = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line:
            lines.append(line)
    return lines


def load_lines_from_text(text: str) -> List[str]:
    """Split text into non-empty, stripped lines.

    Args:
        text: Raw text.

    Returns:
        The lines, with blanks removed.
    """
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            lines.append(line)
    return lines


def normalize_limit(limit: int, api_format: Optional[str] = None, *, max_limit: int = 100) -> int:
    """Clamp a page size to what the endpoint will actually accept.

    Zotero caps a page at 100 for JSON. Asking for more silently returns 100,
    which breaks paging loops that assume a short page means the end.

    Args:
        limit: Requested page size.
        api_format: Zotero `format` value, which can change the cap.
        max_limit: Cap to apply.

    Returns:
        A page size the server will honor.
    """
    if limit <= 0:
        return 0
    fmt = (api_format or "").lower()
    if fmt in {"keys", "versions"}:
        return limit
    return min(limit, max_limit)


def resolve_note_body(note: Optional[str], note_file: Optional[pathlib.Path]) -> str:
    """Take a note body from either an inline string or a file.

    Args:
        note: Inline note text.
        note_file: File containing the note text.

    Returns:
        The note body.

    Raises:
        SystemExit: if neither or both were supplied.
    """
    if note and note_file:
        raise SystemExit("Provide either --note or --note-file, not both.")
    if note_file:
        if not note_file.exists():
            raise SystemExit(f"Note file not found: {note_file}")
        return read_text_file(note_file)
    if note:
        return note
    raise SystemExit("Provide --note or --note-file.")


def resolve_export_params(args: argparse.Namespace) -> Tuple[str, Optional[str]]:
    """Turn export CLI options into Zotero API parameters.

    Args:
        args: Parsed arguments carrying the export options.

    Returns:
        The `format` value and optional style name.
    """
    export_format = getattr(args, "export_format", None)
    style = getattr(args, "style", None)
    preset = getattr(args, "preset", None)

    if preset:
        preset = preset.strip()
        if ":" in preset:
            fmt, st = preset.split(":", 1)
            if fmt and not export_format:
                export_format = fmt
            if st and not style:
                style = st
        else:
            mapped = EXPORT_PRESETS.get(preset.lower())
            if mapped and not export_format:
                export_format = mapped.get("format")
            elif not export_format:
                export_format = preset

    if not export_format:
        raise SystemExit("Export requires --export-format or --preset.")
    lowered = export_format.lower()
    if lowered == "bibliography":
        export_format = "bib"
    elif lowered == "citation":
        raise SystemExit("Export format 'citation' is not supported. Use --export-format bib (with --style) or include=citation on JSON feeds.")
    return export_format, style


def collect_values(
    single: Optional[str],
    multi: Optional[str],
    file_path: Optional[pathlib.Path],
    *,
    name: str,
) -> List[str]:
    """Gather a list option from inline values and/or a file.

    Args:
        inline: Comma-separated inline values.
        path: File with one value per line.
        label: Name used in error messages.

    Returns:
        The combined values, de-duplicated in order.

    Raises:
        SystemExit: if no values were supplied.
    """
    values: List[str] = []
    if single:
        values.append(single)
    if multi:
        values.extend(parse_comma_separated_str(multi) or [])
    if file_path:
        if not file_path.exists():
            raise SystemExit(f"{name} file not found: {file_path}")
        values.extend(load_lines(file_path))
    deduped = []
    seen = set()
    for v in values:
        if v not in seen:
            seen.add(v)
            deduped.append(v)
    if not deduped:
        raise SystemExit(f"No {name}s provided.")
    return deduped


def derive_update_payload(payload: Any, file_path: pathlib.Path) -> Tuple[str, Dict[str, Any]]:
    """Work out whether a payload file holds an item or a collection.

    Args:
        payload: Decoded JSON from the file.
        file_path: Source path, used in error messages.

    Returns:
        The detected kind and its data block.

    Raises:
        SystemExit: if the payload matches neither shape.
    """
    if not isinstance(payload, dict):
        raise SystemExit(f"Invalid JSON payload in {file_path} (expected object).")
    if "data" in payload and "key" in payload:
        return payload["key"], payload["data"]
    if "key" in payload and "itemType" in payload:
        return payload["key"], payload
    return file_path.stem, payload


def extract_item_data(payload: Any) -> Any:
    """Pull the `data` block out of an item wrapper.

    Args:
        payload: An item wrapper, or an already-unwrapped data block.

    Returns:
        The data block.
    """
    if isinstance(payload, dict) and "data" in payload and "itemType" not in payload:
        return payload["data"]
    return payload


def extract_collection_data(payload: Any) -> Dict[str, Any]:
    """Pull the `data` block out of a collection wrapper.

    Args:
        payload: A collection wrapper, or an already-unwrapped data block.

    Returns:
        The data block.
    """
    if isinstance(payload, dict) and "data" in payload and "name" not in payload:
        payload = payload["data"]
    if not isinstance(payload, dict):
        raise SystemExit("Invalid collection payload (expected object).")
    data = dict(payload)
    for key in ("data", "key", "version", "library", "links", "meta"):
        data.pop(key, None)
    return data


def build_collection_data(
    *,
    payload: Optional[Any] = None,
    name: Optional[str] = None,
    parent: Optional[str] = None,
    clear_parent: bool = False,
) -> Dict[str, Any]:
    """Assemble a collection payload from CLI options.

    Args:
        name: Collection name.
        parent: Parent collection key, for a nested collection.
        payload_path: JSON file to use as the base.
        existing: Current data when updating rather than creating.

    Returns:
        Collection data ready to send.
    """
    if parent and clear_parent:
        raise SystemExit("--parent and --clear-parent cannot be used together.")
    data: Dict[str, Any] = extract_collection_data(payload) if payload is not None else {}
    if name is not None:
        data["name"] = name
    if parent is not None:
        data["parentCollection"] = parent
    elif clear_parent:
        data["parentCollection"] = False
    return data


def generate_signed_attachment_url(
    *,
    base_url: str,
    secret: str,
    library_type: str,
    library_id: int,
    key: str,
    expires_in: int = 3600,
) -> Dict[str, Any]:
    """Build an expiring, signed URL for an attachment.

    Lets a file be shared without handing over the API key. The signature
    covers the expiry, so the link stops working on its own.

    Args:
        base_url: Public base URL that will serve the file.
        key: Attachment item key.
        secret: Shared secret used for the HMAC signature.
        expires_in: Lifetime in seconds.

    Returns:
        The signed URL.
    """
    if expires_in <= 0:
        raise ValueError("expires_in must be greater than zero.")
    expires_at = int(time.time()) + expires_in
    message = f"{library_type}:{library_id}:{key}:{expires_at}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    signature = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    encoded_key = urllib.parse.quote(key, safe="")
    signed_url = (
        f"{base_url.rstrip('/')}/file/{library_type}/{library_id}/{encoded_key}"
        f"?exp={expires_at}&sig={signature}"
    )
    return {
        "url": signed_url,
        "expires_at": expires_at,
        "signature": signature,
        "key": key,
        "library_type": library_type,
        "library_id": library_id,
    }


def extract_json_object_prefix(text: str) -> Optional[str]:
    """Return the first complete JSON object at the start of a string.

    Zotero translator files begin with a JSON metadata block followed by
    JavaScript, so the JSON has to be found by brace balance rather than by
    handing the whole file to a parser.

    Args:
        text: Text beginning with a JSON object.

    Returns:
        The object's source text, or None if it is unbalanced.
    """
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def html_to_markdown(value: str) -> str:
    """Convert simple note HTML into Markdown.

    Zotero stores notes as HTML. This handles the tags Zotero actually emits
    rather than attempting general-purpose conversion.

    Args:
        value: Note HTML.

    Returns:
        Markdown text.
    """
    module = None
    try:
        module = importlib.import_module("markdownify")
    except ImportError:
        module = None
    if module is not None:
        md = getattr(module, "markdownify", None)
        if callable(md):
            return str(md(value, heading_style="ATX")).strip()
    text = value
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<li\s*>", "- ", text, flags=re.IGNORECASE)
    text = re.sub(r"</li\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
