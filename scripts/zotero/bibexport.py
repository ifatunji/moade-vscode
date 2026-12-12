"""Bibliography export and citation formatting.

Exports items as BibTeX, RIS, or a formatted citation style, and can
inject custom fields (Zotero key, stable citation key) into BibTeX output
so exported entries can be traced back to the library."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .api import ZoteroAPIClient, chunked, is_json_like_format, paginate_all, unwrap_response_data
from .models import safe_str_coerce
from .runtime import requests
from .util import EXPORT_PRESETS

# Zotero's "bib" output is rendered bibliography HTML/XML, not BibTeX-style entries.
BIB_ENRICHABLE_FORMATS = {"bibtex", "biblatex"}
NON_BIB_ITEM_TYPES = {"attachment", "note", "annotation"}
CUSTOM_BIB_FIELD_ORDER = (
    "zkey",
    "in-text",
    "in-text_fallback",
    "in-text_author1_last",
    "in-text_year",
    "in-text_title_token",
)


YEAR_PATTERN = re.compile(r"(?<!\d)(\d{4})(?!\d)")
DATE_FIELD_CANDIDATES = (
    "date",
    "dateDecided",
    "issueDate",
    "filingDate",
    "originalDate",
    "accessDate",
    "dateEnacted",
    "dateAdded",
    "dateModified",
)
TITLE_FIELD_CANDIDATES = (
    "title",
    "shortTitle",
    "caseName",
    "subject",
    "bookTitle",
    "publicationTitle",
    "reporter",
)


def supports_custom_bib_fields(export_format: str) -> bool:
    """Report whether a format can carry extra BibTeX fields.

    Args:
        export_format: Export format name.

    Returns:
        True for BibTeX-style formats.
    """
    lowered = export_format.strip().lower()
    if lowered == "bibliography":
        lowered = "bib"
    preset = EXPORT_PRESETS.get(lowered)
    if preset:
        lowered = str(preset.get("format", lowered)).lower()
    return lowered in BIB_ENRICHABLE_FORMATS


def normalize_token_text(value: Any, *, default: str) -> str:
    """Clean a value for use inside a generated citation key.

    Args:
        value: Raw value.
        default: Used when the value is empty.

    Returns:
        An ASCII token safe for a citation key.
    """
    raw = safe_str_coerce(value, default="", source_field=None) or ""
    ascii_text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    ascii_text = ascii_text.lower()
    ascii_text = re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")
    return ascii_text or default


def extract_creator_display_name(creator: Any) -> Optional[str]:
    """Return a creator's display name.

    Args:
        creator: Creator dictionary or plain string.

    Returns:
        The name, or None when the entry is unusable.
    """
    if not isinstance(creator, dict):
        return None
    for field_name in ("lastName", "family"):
        candidate = safe_str_coerce(creator.get(field_name), default="", source_field=f"creators.{field_name}") or ""
        candidate = re.sub(r"\s+", " ", candidate).strip()
        if candidate:
            return candidate
    name = safe_str_coerce(creator.get("name"), default="", source_field="creators.name") or ""
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return None
    if "," in name:
        left = name.split(",", 1)[0].strip()
        if left:
            return left
    parts = [p for p in re.split(r"\s+", name) if p]
    if not parts:
        return None
    return parts[-1] if len(parts) > 1 else parts[0]


def extract_primary_creator_names(item_data: Mapping[str, Any]) -> List[str]:
    """List an item's primary creators, preferring authors over editors.

    Args:
        item_data: Item data block.

    Returns:
        Creator names in order.
    """
    creators = item_data.get("creators")
    if not isinstance(creators, list):
        return []
    valid_creators = [creator for creator in creators if isinstance(creator, dict)]
    if not valid_creators:
        return []
    authors = [
        creator
        for creator in valid_creators
        if (safe_str_coerce(creator.get("creatorType"), default="", source_field="creators.creatorType") or "").lower() == "author"
    ]
    selected = authors or valid_creators
    names: List[str] = []
    for creator in selected:
        name = extract_creator_display_name(creator)
        if name:
            names.append(name)
    return names


def extract_item_year(item_data: Mapping[str, Any]) -> str:
    """Return an item's publication year.

    Args:
        item_data: Item data block.

    Returns:
        A four-digit year, or an empty string when none is present.
    """
    for field_name in DATE_FIELD_CANDIDATES:
        date_value = item_data.get(field_name)
        date_text = safe_str_coerce(date_value, default="", source_field=field_name) or ""
        match = YEAR_PATTERN.search(date_text)
        if match:
            return match.group(1)
    return ""


def extract_title_token(item_data: Mapping[str, Any]) -> str:
    """Return a short title fragment for use in a citation key.

    Args:
        item_data: Item data block.

    Returns:
        A lowercase token from the title.
    """
    title = ""
    for field_name in TITLE_FIELD_CANDIDATES:
        value = safe_str_coerce(item_data.get(field_name), default="", source_field=field_name) or ""
        if value.strip():
            title = value
            break
    normalized = normalize_token_text(title, default="untitled")
    token = normalized.split("_", 1)[0]
    return token or "untitled"


def is_non_bibliographic_item(item_data: Mapping[str, Any]) -> bool:
    """Report whether an item is a note, attachment, or annotation.

    Args:
        item_data: Item data block.

    Returns:
        True when the item should be left out of a bibliography.
    """
    item_type = safe_str_coerce(item_data.get("itemType"), default="", source_field="itemType") or ""
    return item_type.lower() in NON_BIB_ITEM_TYPES


def build_custom_bib_fields(item_data: Mapping[str, Any], zotero_key: str) -> Dict[str, str]:
    """Build the extra BibTeX fields that tie an entry back to Zotero.

    Args:
        item_data: Item data block.
        zotero_key: The item's Zotero key.

    Returns:
        Field names mapped to values.
    """
    creator_names = extract_primary_creator_names(item_data)
    author1_last = creator_names[0] if creator_names else "unknown"
    year = extract_item_year(item_data)
    display_year = year or "n.d."
    title_token = extract_title_token(item_data)

    if len(creator_names) >= 3:
        in_text = f"{creator_names[0]} et al. {display_year}"
    elif len(creator_names) == 2:
        in_text = f"{creator_names[0]} and {creator_names[1]} {display_year}"
    elif len(creator_names) == 1:
        in_text = f"{creator_names[0]} {display_year}"
    else:
        lead = title_token if title_token != "untitled" else zotero_key
        in_text = f"{lead} {display_year}"

    normalized_author = normalize_token_text(author1_last, default="unknown")
    normalized_year = normalize_token_text(year or "nd", default="nd")
    normalized_key = normalize_token_text(zotero_key, default="unknown")
    in_text_fallback = f"{normalized_author}|{normalized_year}|{normalized_key}"

    return {
        "zkey": zotero_key,
        "in-text": in_text,
        "in-text_fallback": in_text_fallback,
        "in-text_author1_last": author1_last,
        "in-text_year": year or "nd",
        "in-text_title_token": title_token,
    }


def collect_item_data_by_keys(
    client: ZoteroAPIClient,
    keys: Sequence[str],
    *,
    batch_size: int = 100,
) -> Dict[str, Dict[str, Any]]:
    """Fetch item data for many keys, batching the requests.

    Thin wrapper kept for the existing call sites; the batching itself lives on
    the client as `ZoteroAPIClient.get_items`.

    Args:
        client: An authenticated client.
        keys: Item keys to fetch.
        batch_size: Keys per request (Zotero caps a page at 100).

    Returns:
        Mapping of item key to that item's `data` block.
    """
    return client.get_items(keys, batch_size=batch_size)


def build_bib_custom_field_map(
    keys: Sequence[str],
    item_data_by_key: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[str], Dict[str, Dict[str, str]]]:
    """Map each citation key in exported BibTeX to its custom fields.

    Args:
        bib_text: Exported BibTeX.
        item_data_by_key: Item data keyed by Zotero key.

    Returns:
        Citation keys mapped to the fields to inject.
    """
    ordered_keys: List[str] = []
    custom_fields: Dict[str, Dict[str, str]] = {}
    seen = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        item_data = item_data_by_key.get(key)
        if not isinstance(item_data, Mapping):
            continue
        if is_non_bibliographic_item(item_data):
            continue
        ordered_keys.append(key)
        custom_fields[key] = build_custom_bib_fields(item_data, key)
    return ordered_keys, custom_fields


def find_bib_entry_spans(text: str) -> List[Tuple[int, int]]:
    """Locate each entry in BibTeX text by brace balance.

    Brace counting rather than a regex, because entries nest braces.

    Args:
        text: BibTeX source.

    Returns:
        Start and end offsets for each entry.
    """
    spans: List[Tuple[int, int]] = []
    cursor = 0
    text_len = len(text)
    while cursor < text_len:
        start = text.find("@", cursor)
        if start < 0:
            break
        pos = start + 1
        while pos < text_len and text[pos].isspace():
            pos += 1
        while pos < text_len and (text[pos].isalnum() or text[pos] in {"-", "_", ":"}):
            pos += 1
        while pos < text_len and text[pos].isspace():
            pos += 1
        if pos >= text_len or text[pos] not in {"{", "("}:
            cursor = start + 1
            continue
        open_char = text[pos]
        close_char = "}" if open_char == "{" else ")"
        depth = 0
        in_quote = False
        escaped = False
        end: Optional[int] = None
        for idx in range(pos, text_len):
            ch = text[idx]
            if escaped:
                escaped = False
                continue
            if ch == "\\":
                escaped = True
                continue
            if ch == "\"":
                in_quote = not in_quote
                continue
            if in_quote:
                continue
            if ch == open_char:
                depth += 1
            elif ch == close_char:
                depth -= 1
                if depth == 0:
                    end = idx + 1
                    break
        if end is None:
            break
        spans.append((start, end))
        cursor = end
    return spans


def is_injectable_bib_entry(entry_text: str) -> bool:
    """Report whether an entry can take extra fields.

    Args:
        entry_text: One BibTeX entry.

    Returns:
        False for comments and string definitions.
    """
    match = re.match(r"\s*@\s*([a-zA-Z]+)", entry_text)
    if not match:
        return False
    return match.group(1).lower() not in {"comment", "preamble", "string"}


def escape_bib_field_value(value: str) -> str:
    """Escape a value for safe inclusion in a BibTeX field.

    Args:
        value: Raw value.

    Returns:
        The escaped value.
    """
    clean = re.sub(r"\s+", " ", value).strip()
    clean = clean.replace("\\", "\\\\")
    clean = clean.replace("{", "\\{").replace("}", "\\}")
    return clean


def inject_custom_fields_into_bib_entry(entry_text: str, custom_fields: Mapping[str, str]) -> str:
    """Add custom fields to one BibTeX entry.

    Args:
        entry_text: The entry.
        custom_fields: Fields to add.

    Returns:
        The entry with the fields inserted.
    """
    entry = entry_text.rstrip()
    if not entry:
        return entry_text
    closing_char = entry[-1]
    if closing_char not in {"}", ")"}:
        return entry_text
    body = entry[:-1].rstrip()
    if not body:
        return entry_text
    if not body.endswith(","):
        body += ","
    indent_match = re.search(r"\n(\s+)[A-Za-z0-9_:-]+\s*=", body)
    indent = indent_match.group(1) if indent_match else "  "
    field_lines: List[str] = []
    for field_name in CUSTOM_BIB_FIELD_ORDER:
        field_value = custom_fields.get(field_name)
        if field_value is None:
            continue
        field_lines.append(f"{indent}{field_name} = {{{escape_bib_field_value(field_value)}}},")
    if not field_lines:
        return entry_text
    return f"{body}\n" + "\n".join(field_lines) + f"\n{closing_char}"


def augment_bib_text_with_custom_fields(
    bib_text: str,
    *,
    ordered_keys: Sequence[str],
    fields_by_key: Mapping[str, Mapping[str, str]],
) -> str:
    """Add Zotero-tracing fields to every entry in exported BibTeX.

    Args:
        bib_text: Exported BibTeX.
        field_map: Citation keys mapped to fields, from
            `build_bib_custom_field_map`.

    Returns:
        The augmented BibTeX.
    """
    spans = find_bib_entry_spans(bib_text)
    if not spans:
        return bib_text
    out_parts: List[str] = []
    cursor = 0
    key_idx = 0
    for start, end in spans:
        out_parts.append(bib_text[cursor:start])
        entry_text = bib_text[start:end]
        if is_injectable_bib_entry(entry_text):
            while key_idx < len(ordered_keys):
                candidate_key = ordered_keys[key_idx]
                key_idx += 1
                custom_fields = fields_by_key.get(candidate_key)
                if custom_fields:
                    entry_text = inject_custom_fields_into_bib_entry(entry_text, custom_fields)
                    break
        out_parts.append(entry_text)
        cursor = end
    out_parts.append(bib_text[cursor:])
    return "".join(out_parts)


def extract_bib_citation_key(entry_text: str) -> str:
    """Return the citation key of a BibTeX entry.

    Args:
        entry_text: One BibTeX entry.

    Returns:
        The citation key, or an empty string.
    """
    match = re.match(r"\s*@\s*[A-Za-z][A-Za-z0-9]*\s*[({]\s*([^,\s]+)", entry_text, re.S)
    if not match:
        return ""
    return match.group(1).strip().lower()


def sort_bib_entries_alphabetically(bib_text: str) -> str:
    """Sort BibTeX entries by citation key.

    Args:
        bib_text: BibTeX source.

    Returns:
        The same entries in sorted order.
    """
    spans = find_bib_entry_spans(bib_text)
    if not spans:
        return bib_text

    entries: List[str] = []
    for start, end in spans:
        entry_text = bib_text[start:end].strip()
        if entry_text:
            entries.append(entry_text)
    if not entries:
        return bib_text

    sorted_entries = sorted(
        entries,
        key=lambda entry: (extract_bib_citation_key(entry), entry.lower()),
    )
    return "\n\n".join(sorted_entries) + "\n"


def _extract_item_key(item: Any) -> Optional[str]:
    if not isinstance(item, dict):
        return None
    key = item.get("key")
    if isinstance(key, str) and key:
        return key
    data = item.get("data")
    if isinstance(data, dict):
        nested_key = data.get("key")
        if isinstance(nested_key, str) and nested_key:
            return nested_key
    return None


def collect_export_keys(
    client: ZoteroAPIClient,
    *,
    key: Optional[str],
    limit: int,
    start: int,
    fetch_all_pages: bool,
    collection: Optional[str] = None,
    query: Optional[str] = None,
    item_type: Optional[str] = None,
    tag: Optional[str] = None,
) -> List[str]:
    """Work out which item keys an export should cover.

    Args:
        client: Authenticated client.
        args: Parsed arguments carrying the selection options.

    Returns:
        The item keys to export.
    """
    if key:
        return [key]

    def fetch_page(limit: int, start: int) -> Any:
        page = client.list_items(
            limit=limit,
            start=start,
            collection=collection,
            query=query,
            item_type=item_type,
            tag=tag,
        )
        return unwrap_response_data(page)

    items = paginate_all(fetch_page, limit=limit, start=start) if fetch_all_pages else fetch_page(limit, start)
    if not isinstance(items, list):
        raise RuntimeError("Expected a list of Zotero items while collecting export keys.")
    keys: List[str] = []
    seen = set()
    for item in items:
        item_key = _extract_item_key(item)
        if not item_key or item_key in seen:
            continue
        seen.add(item_key)
        keys.append(item_key)
    return keys


def export_text_by_keys(
    client: ZoteroAPIClient,
    *,
    keys: Sequence[str],
    params: Mapping[str, Any],
    batch_size: int = 50,
) -> str:
    """Export specific items as text in the requested format.

    Args:
        client: Authenticated client.
        keys: Item keys to export.
        export_format: Target format.
        style: CSL style, for citation formats.
        locale: Locale for rendered output.
        linkwrap: Wrap URLs in anchor tags.
        batch_size: Keys per request.

    Returns:
        The exported text.
    """
    if not keys:
        return ""
    url = f"{client.base}/items"
    chunks: List[str] = []
    for batch_keys in chunked(list(keys), batch_size):
        batch_params = {k: v for k, v in params.items() if k not in {"collection", "limit", "start"}}
        batch_params["itemKey"] = ",".join(batch_keys)
        # Use the client's request path for its authentication, retry, and
        # optional whole-request deadline instead of bypassing those guards
        # through ``session.get``.
        resp = client._make_request(
            "GET",
            url,
            params=batch_params,
            timeout=client.timeout,
        )
        try:
            payload = resp.json()
        except ValueError:
            payload = resp.text
        include_field = batch_params.get("include")
        if (
            batch_params.get("format") == "json"
            and isinstance(include_field, str)
            and include_field in BIB_ENRICHABLE_FORMATS
            and isinstance(payload, list)
        ):
            entries_by_key: dict[str, str] = {}
            for obj in payload:
                if not isinstance(obj, dict):
                    continue
                item_key = obj.get("key")
                rendered = obj.get(include_field)
                if isinstance(item_key, str) and item_key and isinstance(rendered, str) and rendered.strip():
                    entries_by_key[item_key] = rendered.strip()
            missing = [k for k in batch_keys if k not in entries_by_key]
            if missing:
                raise RuntimeError(
                    f"Zotero API {include_field!r} export omitted requested key(s): {', '.join(missing)}"
                )
            chunks.extend(entries_by_key[k] for k in batch_keys)
            continue
        text = payload if isinstance(payload, str) else json.dumps(payload, indent=2, ensure_ascii=False)
        text = text.strip()
        if text:
            chunks.append(text)
    return "\n\n".join(chunks) + ("\n" if chunks else "")


def normalize_direct_export_format(export_format: str) -> Optional[str]:
    """Map a friendly format name to the Zotero API's own name.

    Args:
        export_format: User-supplied format name.

    Returns:
        The API format name, or None when it is not directly supported.
    """
    lowered = export_format.strip().lower()
    if lowered == "bibliography":
        return "bib"
    if lowered == "citation":
        return None
    if lowered == "json":
        return "json"
    preset = EXPORT_PRESETS.get(lowered)
    if preset:
        return preset.get("format", lowered)
    return None


def export_via_zotero_api(
    client: ZoteroAPIClient,
    *,
    keys: Sequence[str],
    export_format: str,
    batch_size: int = 50,
) -> Any:
    """Export items using the Zotero API's own export formats.

    Args:
        client: Authenticated client.
        keys: Item keys to export.
        export_format: Target format.
        style: CSL style, for citation formats.
        locale: Locale for rendered output.
        linkwrap: Wrap URLs in anchor tags.
        batch_size: Keys per request.

    Returns:
        The exported text.
    """
    api_format = normalize_direct_export_format(export_format)
    if not api_format:
        raise RuntimeError(
            f"Translation server unavailable and no direct Zotero API fallback exists for format {export_format!r}."
        )
    if is_json_like_format(api_format):
        exported: List[Any] = []
        for batch_keys in chunked(list(keys), batch_size):
            batch = client.list_items(
                limit=max(len(batch_keys), 1),
                start=0,
                item_keys=list(batch_keys),
                api_format=api_format,
            )
            batch_data = unwrap_response_data(batch)
            if isinstance(batch_data, list):
                exported.extend(batch_data)
            elif isinstance(batch_data, dict):
                exported.append(batch_data)
            else:
                raise RuntimeError(
                    f"Unexpected Zotero API payload type for {api_format!r}: {type(batch_data).__name__}"
                )
        return exported
    if api_format in BIB_ENRICHABLE_FORMATS:
        # Zotero returns multi-key `?format=bibtex` batches in dateModified
        # order rather than `itemKey` order. Requesting `format=json` with
        # `include=bibtex|biblatex` preserves each item's exact Zotero key so
        # `export_text_by_keys` reassembles entries strictly in `keys` order.
        return export_text_by_keys(
            client,
            keys=keys,
            params={"format": "json", "include": api_format},
            batch_size=batch_size,
        )
    return export_text_by_keys(client, keys=keys, params={"format": api_format}, batch_size=batch_size)


def is_translation_server_unavailable(exc: Exception) -> bool:
    """Report whether an error means the translation server is down.

    Used to fall back to the local parsers instead of failing outright.

    Args:
        exc: The raised exception.

    Returns:
        True for connection-level failures.
    """
    if requests is None:
        return False
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, requests.HTTPError):
        response = getattr(exc, "response", None)
        if response is not None and response.status_code in {502, 503, 504}:
            return True
    return False
