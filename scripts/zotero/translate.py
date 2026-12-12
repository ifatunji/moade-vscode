"""The translation server bridge, plus BibTeX and RIS parsing.

Zotero's translation server turns an identifier (DOI, ISBN, PMID, arXiv,
or a plain URL) into item metadata. The local parsers here cover the
offline case: reading a `.bib` or `.ris` file straight into Zotero item
shape without a network round trip."""

from __future__ import annotations

import json
import os
import pathlib
import re
from typing import Any, Dict, List, Mapping, Optional

from .api import ZoteroAPIClient
from .models import safe_str_coerce
from .runtime import ensure_http_dependencies, requests
from .util import extract_json_object_prefix

def resolve_translation_server_url(cli_value: Optional[str]) -> str:
    """Return the translation server base URL to use.

    Args:
        server_url: Explicit URL, if the caller has one.

    Returns:
        The explicit URL, the configured one, or the local default.
    """
    if cli_value:
        return cli_value.rstrip("/")
    env_value = os.environ.get("ZOTERO_TRANSLATION_SERVER_URL")
    if env_value:
        return env_value.rstrip("/")
    return "http://127.0.0.1:1969"


def translation_server_request(
    server_url: str,
    endpoint: str,
    *,
    payload: Optional[Any] = None,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = 30.0,
    headers: Optional[Dict[str, str]] = None,
) -> Any:
    """Post to a translation server endpoint.

    Args:
        endpoint: Endpoint name, for example `web` or `search`.
        payload: Request body.
        server_url: Server base URL.
        timeout: Seconds to wait.
        content_type: Request content type.

    Returns:
        The decoded response.

    Raises:
        RuntimeError: if the server is unreachable or returns an error.
    """
    ensure_http_dependencies("Translation server requests")
    url = f"{server_url.rstrip('/')}/{endpoint.lstrip('/')}"
    req_headers = dict(headers or {})
    if isinstance(payload, (dict, list)):
        resp = requests.post(url, json=payload, params=params, headers=req_headers, timeout=timeout)
        if resp.status_code >= 400:
            form_headers = dict(req_headers)
            form_headers.pop("Content-Type", None)
            resp = requests.post(url, data=payload, params=params, headers=form_headers, timeout=timeout)
    elif payload is None:
        resp = requests.post(url, params=params, headers=req_headers, timeout=timeout)
    else:
        resp = requests.post(url, data=payload, params=params, headers=req_headers, timeout=timeout)
    resp.raise_for_status()
    try:
        return resp.json()
    except ValueError:
        return resp.text


def normalize_translated_items(payload: Any) -> List[Dict[str, Any]]:
    """Coerce a translation server response into a list of items.

    The server returns a bare list for some endpoints and a wrapper for others.

    Args:
        payload: Raw response.

    Returns:
        Items in Zotero shape.
    """
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("items", "item", "result", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
            if isinstance(value, dict):
                return [value]
        if payload.get("itemType"):
            return [payload]
    return []


BIBTEX_ITEM_TYPE_MAP: Dict[str, str] = {
    "article": "journalArticle",
    "book": "book",
    "booklet": "book",
    "inbook": "bookSection",
    "incollection": "bookSection",
    "inproceedings": "conferencePaper",
    "conference": "conferencePaper",
    "proceedings": "book",
    "phdthesis": "thesis",
    "mastersthesis": "thesis",
    "techreport": "report",
    "manual": "document",
    "misc": "document",
    "unpublished": "manuscript",
}

RIS_ITEM_TYPE_MAP: Dict[str, str] = {
    "JOUR": "journalArticle",
    "JFULL": "journalArticle",
    "EJOUR": "journalArticle",
    "BOOK": "book",
    "CHAP": "bookSection",
    "CONF": "conferencePaper",
    "THES": "thesis",
    "RPRT": "report",
    "UNPB": "manuscript",
}


def parse_person_name(name: str) -> Dict[str, str]:
    """Split a name into first and last for BibTeX and RIS parsing.

    Args:
        name: Name as written in the source file.

    Returns:
        The first and last name parts.
    """
    cleaned = re.sub(r"\s+", " ", name).strip()
    if not cleaned:
        return {}
    if "," in cleaned:
        last, first = (part.strip() for part in cleaned.split(",", 1))
        creator: Dict[str, str] = {"creatorType": "author"}
        if first:
            creator["firstName"] = first
        if last:
            creator["lastName"] = last
        return creator
    parts = [part for part in cleaned.split(" ") if part]
    creator = {"creatorType": "author"}
    if len(parts) == 1:
        creator["lastName"] = parts[0]
        return creator
    creator["firstName"] = " ".join(parts[:-1])
    creator["lastName"] = parts[-1]
    return creator


def parse_creator_list(raw_value: str) -> List[Dict[str, str]]:
    """Parse an author or editor field containing several people.

    Args:
        raw_value: Field value, with names separated by `and` or semicolons.

    Returns:
        Creator dictionaries in Zotero shape.
    """
    text = re.sub(r"\s+", " ", raw_value).strip()
    if not text:
        return []
    creators: List[Dict[str, str]] = []
    for name in re.split(r"\s+\band\b\s+", text, flags=re.IGNORECASE):
        creator = parse_person_name(name)
        if creator:
            creators.append(creator)
    return creators


def parse_local_bibtex_items(text: str) -> List[Dict[str, Any]]:
    """Parse BibTeX text into Zotero items without a translation server.

    Covers the entry types and fields this client emits and commonly reads. Use
    `translate_import` when a source needs full BibTeX fidelity.

    Args:
        text: BibTeX source.

    Returns:
        Items in Zotero shape.
    """
    def clean_field_value(value: str) -> str:
        cleaned = re.sub(r"\s+", " ", value).strip()
        cleaned = cleaned.replace("\\{", "{").replace("\\}", "}")
        cleaned = cleaned.replace("\\&", "&")
        cleaned = cleaned.strip(",")
        cleaned = re.sub(r"[{}]", "", cleaned).strip()
        return cleaned

    items: List[Dict[str, Any]] = []
    cursor = 0
    while True:
        at_pos = text.find("@", cursor)
        if at_pos < 0:
            break
        entry_match = re.match(r"@([A-Za-z][A-Za-z0-9]*)\s*([({])", text[at_pos:])
        if not entry_match:
            cursor = at_pos + 1
            continue
        entry_type = entry_match.group(1).lower()
        open_char = entry_match.group(2)
        close_char = "}" if open_char == "{" else ")"
        body_start = at_pos + entry_match.end()
        depth = 1
        idx = body_start
        while idx < len(text) and depth > 0:
            char = text[idx]
            if char == open_char:
                depth += 1
            elif char == close_char:
                depth -= 1
            idx += 1
        if depth != 0:
            break
        body = text[body_start : idx - 1].strip()
        cursor = idx
        if not body:
            continue

        key = ""
        field_blob = body
        depth = 0
        in_quote = False
        escaped = False
        split_at = None
        for pos, char in enumerate(body):
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
                continue
            if char == "\"":
                in_quote = not in_quote
                continue
            if in_quote:
                continue
            if char == "{":
                depth += 1
                continue
            if char == "}" and depth > 0:
                depth -= 1
                continue
            if char == "," and depth == 0:
                split_at = pos
                break
        if split_at is None:
            continue
        key = body[:split_at].strip()
        field_blob = body[split_at + 1 :]

        fields: Dict[str, str] = {}
        idx = 0
        while idx < len(field_blob):
            while idx < len(field_blob) and field_blob[idx] in " \t\r\n,":
                idx += 1
            if idx >= len(field_blob):
                break
            name_start = idx
            while idx < len(field_blob) and (field_blob[idx].isalnum() or field_blob[idx] in "_:-"):
                idx += 1
            field_name = field_blob[name_start:idx].strip().lower()
            while idx < len(field_blob) and field_blob[idx].isspace():
                idx += 1
            if idx >= len(field_blob) or field_blob[idx] != "=":
                while idx < len(field_blob) and field_blob[idx] != ",":
                    idx += 1
                continue
            idx += 1
            while idx < len(field_blob) and field_blob[idx].isspace():
                idx += 1
            if idx >= len(field_blob):
                break

            raw_value = ""
            if field_blob[idx] == "{":
                idx += 1
                value_start = idx
                depth = 1
                escaped = False
                while idx < len(field_blob) and depth > 0:
                    char = field_blob[idx]
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == "{":
                        depth += 1
                    elif char == "}":
                        depth -= 1
                    idx += 1
                raw_value = field_blob[value_start : idx - 1] if depth == 0 else field_blob[value_start:]
            elif field_blob[idx] == "\"":
                idx += 1
                value_start = idx
                escaped = False
                while idx < len(field_blob):
                    char = field_blob[idx]
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == "\"":
                        break
                    idx += 1
                raw_value = field_blob[value_start:idx]
                if idx < len(field_blob) and field_blob[idx] == "\"":
                    idx += 1
            else:
                value_start = idx
                while idx < len(field_blob) and field_blob[idx] not in ",\r\n":
                    idx += 1
                raw_value = field_blob[value_start:idx]

            if field_name:
                fields[field_name] = clean_field_value(raw_value)
            while idx < len(field_blob) and field_blob[idx] != ",":
                idx += 1
            if idx < len(field_blob) and field_blob[idx] == ",":
                idx += 1

        item_type = BIBTEX_ITEM_TYPE_MAP.get(entry_type, "document")
        item: Dict[str, Any] = {"itemType": item_type}
        if key:
            item["citationKey"] = key
        title = fields.get("title") or fields.get("case")
        if title:
            item["title"] = title
        creators = parse_creator_list(fields.get("author", ""))
        if creators:
            item["creators"] = creators
        date = fields.get("date") or fields.get("year")
        if date:
            item["date"] = date

        if fields.get("journal"):
            item["publicationTitle"] = fields["journal"]
        if fields.get("booktitle"):
            item["bookTitle"] = fields["booktitle"]
        if fields.get("publisher"):
            item["publisher"] = fields["publisher"]
        if fields.get("address"):
            item["place"] = fields["address"]
        elif fields.get("location"):
            item["place"] = fields["location"]
        if fields.get("volume"):
            item["volume"] = fields["volume"]
        if fields.get("number"):
            item["issue"] = fields["number"]
        if fields.get("pages"):
            item["pages"] = fields["pages"].replace("--", "-")
        if fields.get("doi"):
            item["DOI"] = fields["doi"]
        if fields.get("url"):
            item["url"] = fields["url"]
        if fields.get("isbn"):
            item["ISBN"] = fields["isbn"]
        if fields.get("issn"):
            item["ISSN"] = fields["issn"]
        if fields.get("note"):
            item["extra"] = fields["note"]
        if fields.get("abstract"):
            item["abstractNote"] = fields["abstract"]
        if fields.get("school"):
            item["university"] = fields["school"]
        if fields.get("institution"):
            item["institution"] = fields["institution"]
        items.append(item)
    return items


def parse_local_ris_items(text: str) -> List[Dict[str, Any]]:
    """Parse RIS text into Zotero items without a translation server.

    Args:
        text: RIS source.

    Returns:
        Items in Zotero shape.
    """
    def first_value(payload: Mapping[str, List[str]], *tags: str) -> str:
        for tag in tags:
            values = payload.get(tag, [])
            if values:
                return values[0]
        return ""

    def all_values(payload: Mapping[str, List[str]], *tags: str) -> List[str]:
        out: List[str] = []
        for tag in tags:
            out.extend(payload.get(tag, []))
        return [v for v in out if v]

    def finalize_entry(payload: Mapping[str, List[str]]) -> Optional[Dict[str, Any]]:
        ris_type = first_value(payload, "TY").upper()
        item_type = RIS_ITEM_TYPE_MAP.get(ris_type, "document")
        item: Dict[str, Any] = {"itemType": item_type}
        title = first_value(payload, "TI", "T1", "CT")
        if title:
            item["title"] = title
        creators = parse_creator_list(" and ".join(all_values(payload, "AU", "A1", "A2", "A3")))
        if creators:
            item["creators"] = creators
        date = first_value(payload, "PY", "Y1", "DA")
        if date:
            item["date"] = date
        publication_title = first_value(payload, "JF", "JO", "JA")
        if publication_title:
            item["publicationTitle"] = publication_title
        book_title = first_value(payload, "T2", "BT")
        if book_title:
            item["bookTitle"] = book_title
        if first_value(payload, "VL"):
            item["volume"] = first_value(payload, "VL")
        if first_value(payload, "IS"):
            item["issue"] = first_value(payload, "IS")
        start_page = first_value(payload, "SP")
        end_page = first_value(payload, "EP")
        if start_page and end_page:
            item["pages"] = f"{start_page}-{end_page}"
        elif start_page:
            item["pages"] = start_page
        if first_value(payload, "PB"):
            item["publisher"] = first_value(payload, "PB")
        if first_value(payload, "CY"):
            item["place"] = first_value(payload, "CY")
        if first_value(payload, "DO"):
            item["DOI"] = first_value(payload, "DO")
        if first_value(payload, "UR"):
            item["url"] = first_value(payload, "UR")
        serial = first_value(payload, "SN")
        if serial:
            if item_type == "book":
                item["ISBN"] = serial
            else:
                item["ISSN"] = serial
        if first_value(payload, "N1"):
            item["extra"] = first_value(payload, "N1")
        if first_value(payload, "ID"):
            item["citationKey"] = first_value(payload, "ID")
        return item if item.get("title") or item.get("caseName") else None

    items: List[Dict[str, Any]] = []
    current: Dict[str, List[str]] = {}
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        match = re.match(r"^([A-Z0-9]{2})\s*-\s*(.*)$", line)
        if not match:
            continue
        tag = match.group(1).upper()
        value = match.group(2).strip()
        if tag == "TY":
            if current:
                finalized = finalize_entry(current)
                if finalized:
                    items.append(finalized)
                current = {}
            current = {"TY": [value]}
            continue
        if tag == "ER":
            if current:
                finalized = finalize_entry(current)
                if finalized:
                    items.append(finalized)
                current = {}
            continue
        if not current:
            continue
        current.setdefault(tag, []).append(value)
    if current:
        finalized = finalize_entry(current)
        if finalized:
            items.append(finalized)
    return items


def parse_local_reference_items(path: pathlib.Path) -> List[Dict[str, Any]]:
    """Parse a reference file, choosing the parser by extension.

    Args:
        path: A `.bib` or `.ris` file.

    Returns:
        Items in Zotero shape.

    Raises:
        RuntimeError: if the extension is not recognized.
    """
    source_path = pathlib.Path(path).expanduser()
    if not source_path.exists():
        raise FileNotFoundError(f"Reference file not found: {source_path}")
    text = source_path.read_text(encoding="utf-8", errors="replace")
    stripped = text.lstrip()
    suffix = source_path.suffix.lower()

    if suffix == ".json" or stripped.startswith("{") or stripped.startswith("["):
        try:
            payload = json.loads(text)
            items = normalize_translated_items(payload)
            if items:
                return items
        except json.JSONDecodeError:
            pass

    if suffix == ".ris" or re.search(r"(?m)^\s*TY\s*-\s*", text):
        items = parse_local_ris_items(text)
    elif suffix in {".bib", ".bibtex", ".biblatex"} or re.search(r"(?m)^\s*@[A-Za-z]", text):
        items = parse_local_bibtex_items(text)
    else:
        raise RuntimeError(
            f"Unsupported import format for local parsing: {source_path.suffix or '<no extension>'}. "
            "Use .bib/.bibtex/.biblatex, .ris, or JSON."
        )

    if not items:
        raise RuntimeError(f"No items could be parsed from {source_path}.")
    return items


def prepare_item_for_create(client: ZoteroAPIClient, item_data: Mapping[str, Any]) -> Dict[str, Any]:
    """Fit parsed item data onto a real Zotero template before creating it.

    Drops fields the target item type does not accept, which is the usual cause
    of a rejected create.

    Args:
        client: Authenticated client, used to fetch the template.
        item_data: Parsed item data.

    Returns:
        Item data safe to pass to `create_item`.
    """
    item_type = safe_str_coerce(item_data.get("itemType"), default="document", source_field="itemType") or "document"
    try:
        template = client.get_item_template(item_type)
    except Exception:  # noqa: BLE001
        template = {"itemType": item_type}
    if not isinstance(template, dict):
        template = {"itemType": item_type}
    template["itemType"] = item_type
    for field_name, value in item_data.items():
        if field_name == "itemType":
            continue
        if field_name in template:
            template[field_name] = value
    creators = item_data.get("creators")
    if "creators" in template and isinstance(creators, list):
        template["creators"] = creators
    return template


def lint_translator_file(path: pathlib.Path) -> Dict[str, Any]:
    """Check a Zotero translator's JSON metadata header.

    Args:
        path: Translator `.js` file.

    Returns:
        Any problems found in the metadata block.
    """
    file_path = pathlib.Path(path).expanduser()
    report: Dict[str, Any] = {"file": str(file_path), "status": "ok", "errors": [], "warnings": []}
    if not file_path.exists():
        report["status"] = "error"
        report["errors"].append("File not found.")
        return report

    text = file_path.read_text(encoding="utf-8", errors="ignore")
    header = extract_json_object_prefix(text[:12000])
    if not header:
        report["status"] = "error"
        report["errors"].append("Could not locate translator metadata JSON block near file start.")
        return report

    try:
        metadata = json.loads(header)
    except json.JSONDecodeError as exc:
        report["status"] = "error"
        report["errors"].append(f"Invalid metadata JSON: {exc}")
        return report

    required = ("translatorID", "label", "target", "priority", "lastUpdated")
    for field in required:
        if field not in metadata:
            report["errors"].append(f"Missing metadata field: {field}")
    translator_id = metadata.get("translatorID")
    if translator_id and not re.match(
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
        str(translator_id),
    ):
        report["warnings"].append("translatorID is not UUID formatted.")
    if "detectWeb" not in text and "doWeb" not in text and "doImport" not in text and "doExport" not in text:
        report["warnings"].append("No translator entrypoint function found (doWeb/doImport/doExport).")

    report["metadata"] = metadata
    if report["errors"]:
        report["status"] = "error"
    elif report["warnings"]:
        report["status"] = "warning"
    return report
