"""Zotero's item-type schema: download, cache, and validate against it.

Validating a payload before sending it turns a confusing HTTP 400 into a
precise local error naming the offending field."""

from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, List

from .pdf import default_cache_dir
from .runtime import ensure_http_dependencies, requests
from .util import extract_item_data

def default_schema_path() -> pathlib.Path:
    """Return the cache path for the downloaded Zotero schema."""
    return default_cache_dir() / "zotero_schema.json"


def download_zotero_schema(schema_url: str, dest_path: pathlib.Path, timeout: float = 30.0) -> Dict[str, Any]:
    """Download the Zotero item-type schema and cache it.

    Args:
        schema_url: Schema URL.
        dest_path: Where to write the cached copy.
        timeout: Seconds to wait.

    Returns:
        The decoded schema.
    """
    ensure_http_dependencies("schema-sync")
    resp = requests.get(schema_url, timeout=timeout)
    resp.raise_for_status()
    schema = resp.json()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(json.dumps(schema, indent=2, ensure_ascii=False), encoding="utf-8")
    return schema


def load_zotero_schema(path: pathlib.Path) -> Dict[str, Any]:
    """Load a cached schema from disk.

    Args:
        path: Cached schema file.

    Returns:
        The decoded schema.

    Raises:
        RuntimeError: if the file is missing; run `schema-sync` first.
    """
    schema_path = pathlib.Path(path).expanduser()
    if not schema_path.exists():
        raise FileNotFoundError(f"Schema file not found: {schema_path}")
    payload = json.loads(schema_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Schema payload must be a JSON object.")
    return payload


def _schema_itemtype_map(schema: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = schema.get("itemTypes", {})
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw, dict):
        for name, info in raw.items():
            if isinstance(info, dict):
                out[str(name)] = info
    elif isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            name = (
                entry.get("itemType")
                or entry.get("itemTypeName")
                or entry.get("name")
                or entry.get("type")
            )
            if name:
                out[str(name)] = entry
    return out


def validate_payload_against_schema(
    payload: Dict[str, Any],
    schema: Dict[str, Any],
) -> Dict[str, Any]:
    """Check an item payload against Zotero's schema before sending it.

    Catching a bad field locally turns an opaque HTTP 400 into a message that
    names the offending field.

    Args:
        payload: Item data to check.
        schema: Schema from `load_zotero_schema`.
        strict: Treat unknown fields as errors rather than warnings.

    Returns:
        A report listing any errors and warnings found.
    """
    item_data = extract_item_data(payload)
    if not isinstance(item_data, dict):
        return {"ok": False, "errors": ["Payload item data is not an object."], "warnings": []}

    errors: List[str] = []
    warnings_list: List[str] = []
    item_type = item_data.get("itemType")
    if not item_type:
        errors.append("Missing required field: itemType")
        return {"ok": False, "errors": errors, "warnings": warnings_list}

    item_map = _schema_itemtype_map(schema)
    type_info = item_map.get(str(item_type))
    if type_info is None:
        errors.append(f"Unknown itemType in schema: {item_type}")
        return {"ok": False, "errors": errors, "warnings": warnings_list}

    allowed_fields: set[str] = set()
    raw_fields = type_info.get("fields", [])
    if isinstance(raw_fields, dict):
        allowed_fields.update(str(k) for k in raw_fields.keys())
    elif isinstance(raw_fields, list):
        for f in raw_fields:
            if isinstance(f, dict):
                field_name = f.get("field") or f.get("fieldName") or f.get("name")
                if field_name:
                    allowed_fields.add(str(field_name))
            elif isinstance(f, str):
                allowed_fields.add(f)

    common_fields = {
        "key",
        "version",
        "itemType",
        "creators",
        "tags",
        "collections",
        "relations",
        "extra",
        "dateAdded",
        "dateModified",
        "parentItem",
        "note",
        "linkMode",
        "title",
        "filename",
        "contentType",
        "charset",
        "md5",
        "mtime",
    }
    allowed_fields.update(common_fields)

    for key in item_data.keys():
        if key not in allowed_fields:
            warnings_list.append(f"Field not in schema for {item_type}: {key}")

    creators = item_data.get("creators")
    if creators is not None and not isinstance(creators, list):
        errors.append("Field 'creators' must be a list.")
    creator_type_values: set[str] = set()
    raw_creator_types = type_info.get("creatorTypes", [])
    if isinstance(raw_creator_types, list):
        for creator_type in raw_creator_types:
            if isinstance(creator_type, dict):
                cname = creator_type.get("creatorType") or creator_type.get("name")
                if cname:
                    creator_type_values.add(str(cname))
            elif isinstance(creator_type, str):
                creator_type_values.add(creator_type)
    if isinstance(creators, list) and creator_type_values:
        for idx, creator in enumerate(creators):
            if not isinstance(creator, dict):
                errors.append(f"Creator at index {idx} is not an object.")
                continue
            ctype = creator.get("creatorType")
            if ctype and ctype not in creator_type_values:
                warnings_list.append(
                    f"Creator at index {idx} has creatorType '{ctype}' "
                    f"not listed for itemType '{item_type}'."
                )
    return {"ok": not errors, "errors": errors, "warnings": warnings_list}
