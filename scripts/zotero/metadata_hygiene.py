"""Plan and safely apply narrow metadata hygiene repairs to a Zotero project.

The module deliberately repairs only mechanical corruption that can be proven
from the current item itself: DOI resolver/prefix cleanup, EZproxy URL
replacement when a safe canonical destination is available, and creator-name
control characters.  It never guesses bibliographic metadata or deletes a URL
without a verified replacement.

Planning and mutation are separate.  ``apply_actions`` re-fetches each item,
rebuilds its proposed patch, and uses Zotero's item-version precondition before
writing.  A concurrent or intervening edit is therefore skipped rather than
overwritten.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlparse, urlunparse

from lib.audit import audit_item
from lib.identifiers import doi_url, looks_like_doi, to_bare_doi

from .util import extract_item_data

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FUSED_CREATOR_RE = re.compile(r"\bA(?:U|2)\s*-\s*", re.IGNORECASE)
_CREATOR_FIELDS = ("firstName", "lastName", "name")
_SAFE_STRIP_QUERY_KEYS = frozenset(
    {
        "accepttc",
        "refreqid",
        "ab_segments",
        "initiator",
        "needaccess",
        "download",
        "seq",
    }
)


def _item_data(item: Mapping[str, Any]) -> dict[str, Any]:
    """Return a mutable item data mapping from a Zotero wrapper or data block."""
    data = extract_item_data(item)
    return data if isinstance(data, dict) else {}


def _item_version(item: Mapping[str, Any], data: Mapping[str, Any]) -> int | None:
    """Return the current Zotero version when the response includes one."""
    raw = item.get("version") or data.get("version")
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _clean_creator_value(value: str) -> str:
    """Replace non-printing creator-name separators without changing semantics."""
    return _CONTROL_CHAR_RE.sub(" ", value.replace("\u2028", " "))


def clean_creators(creators: object) -> list[dict[str, Any]] | None:
    """Return repaired creators, or ``None`` when no mechanical repair is needed."""
    if not isinstance(creators, list):
        return None
    cleaned = deepcopy(creators)
    changed = False
    for creator in cleaned:
        if not isinstance(creator, dict):
            continue
        for field in _CREATOR_FIELDS:
            value = creator.get(field)
            if not isinstance(value, str):
                continue
            normalized = _clean_creator_value(value)
            if normalized != value:
                creator[field] = normalized
                changed = True
    return cleaned if changed else None


def creators_require_manual_review(creators: object) -> bool:
    """Return whether a control-character fix could conceal a fused import field."""
    if not isinstance(creators, list):
        return False
    for creator in creators:
        if not isinstance(creator, Mapping):
            continue
        for field in _CREATOR_FIELDS:
            value = creator.get(field)
            if isinstance(value, str) and _FUSED_CREATOR_RE.search(value):
                return True
    return False


def unproxied_url(value: object) -> str:
    """Extract a non-proxy target from a standard EZproxy login URL.

    Supports two common shapes:

    1. Login form with a ``url=`` query parameter.
    2. Host-style proxying where the publisher host is the subdomain before
       ``.ezproxy.`` (dots encoded as dashes), e.g.
       ``www-jstor-org.ezproxy.library.wisc.edu/stable/…`` →
       ``https://www.jstor.org/stable/…``.

    The target is usable only when it is HTTP(S) and itself contains no proxy
    host.  Other EZproxy URLs have no provably safe destination and must be
    reviewed.
    """
    if not isinstance(value, str) or "ezproxy" not in value.casefold():
        return ""
    parsed = urlparse(value)
    candidates = parse_qs(parsed.query).get("url", [])
    for candidate in candidates:
        target = candidate.strip()
        target_parsed = urlparse(target)
        if (
            target_parsed.scheme in {"http", "https"}
            and target_parsed.netloc
            and "ezproxy" not in target.casefold()
        ):
            return target

    host = (parsed.netloc or "").casefold()
    marker = ".ezproxy."
    if marker not in host:
        return ""
    prefix, _, _ez_rest = host.partition(marker)
    if not prefix:
        return ""
    if "." in prefix:
        target_host = prefix
    else:
        parts = [part for part in prefix.split("-") if part]
        if len(parts) < 2:
            return ""
        target_host = ".".join(parts)
    if "ezproxy" in target_host:
        return ""
    # Ephemeral vendor download/token paths are not durable destinations.
    path = parsed.path or "/"
    if path == "/":
        return ""
    path_l = path.casefold()
    if "/token/" in path_l or "checkout" in path_l or "download" in path_l or "docserver" in path_l:
        return ""
    if target_host.endswith("ebscohost.com") and "viewer." in target_host:
        return ""
    if parsed.query:
        query_keys = {key.strip().casefold() for key, _val in parse_qsl(parsed.query, keep_blank_values=True)}
        if query_keys - _SAFE_STRIP_QUERY_KEYS:
            return ""
    scheme = parsed.scheme if parsed.scheme in {"http", "https"} else "https"
    # Drop verified proxy-only query/fragment noise; keep path.
    return urlunparse((scheme, target_host, path, "", "", ""))


def build_hygiene_patch(data: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Build only lossless, evidence-backed hygiene changes for one item.

    Returns a patch and a list of findings that were intentionally left for
    manual review.  The patch never contains a guessed DOI or a URL removal.
    """
    patch: dict[str, Any] = {}
    unresolved: list[str] = []
    findings = set(audit_item(data))
    raw_doi = str(data.get("DOI") or "").strip()
    bare_doi = to_bare_doi(raw_doi)

    if "non_bare_doi" in findings:
        if looks_like_doi(bare_doi):
            patch["DOI"] = bare_doi
        else:
            unresolved.append("non_bare_doi:invalid-normalized-doi")

    raw_url = str(data.get("url") or "").strip()
    if "ezproxy_leak" in findings:
        if looks_like_doi(bare_doi):
            patch["url"] = doi_url(bare_doi)
        else:
            target = unproxied_url(raw_url)
            if target:
                patch["url"] = target
            else:
                unresolved.append("ezproxy_leak:no-safe-replacement")

    creators = data.get("creators")
    if creators_require_manual_review(creators):
        unresolved.append("malformed_creator:possible-fused-import-field")
    else:
        repaired_creators = clean_creators(creators)
        if repaired_creators is not None:
            patch["creators"] = repaired_creators

    return patch, unresolved


def plan_item(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return a guarded mutation plan for one Zotero item, if applicable."""
    data = _item_data(item)
    key = str(data.get("key") or item.get("key") or "")
    if not key:
        return None
    patch, unresolved = build_hygiene_patch(data)
    if not patch:
        return None
    expected = {field: deepcopy(data.get(field)) for field in patch}
    findings = sorted(set(audit_item(data)))
    return {
        "key": key,
        "title": str(data.get("title") or "")[:160],
        "item_type": str(data.get("itemType") or ""),
        "source_version": _item_version(item, data),
        "findings": findings,
        "expected": expected,
        "patch": patch,
        "unresolved": unresolved,
    }


def build_plan(items: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build a stable, reviewable plan for a project-scoped item sequence."""
    actions: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for item in items:
        data = _item_data(item)
        action = plan_item(item)
        if action is not None:
            actions.append(action)
            if action["unresolved"]:
                unresolved.append({"key": action["key"], "findings": action["unresolved"]})
            continue
        _patch, findings = build_hygiene_patch(data)
        if findings:
            unresolved.append(
                {
                    "key": str(data.get("key") or item.get("key") or ""),
                    "findings": findings,
                }
            )
    actions.sort(key=lambda action: str(action["key"]))
    unresolved.sort(key=lambda action: str(action["key"]))
    return {
        "actions": actions,
        "planned": len(actions),
        "patch_fields": {
            field: sum(1 for action in actions if field in action["patch"])
            for field in sorted({field for action in actions for field in action["patch"]})
        },
        "unresolved": unresolved,
    }


def _field_values_match(data: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    return all(data.get(field) == value for field, value in expected.items())


def apply_actions(client: Any, actions: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Apply reviewed actions with re-fetch, exact-patch, and version guards.

    ``client`` is intentionally duck-typed so this safety-critical operation
    can be unit-tested without API credentials.  It must provide ``get_item``,
    ``patch_item``, and ``assert_library_writable``.
    """
    client.assert_library_writable(action="repair metadata")
    results: list[dict[str, Any]] = []
    for action in actions:
        key = str(action.get("key") or "")
        result: dict[str, Any] = {"key": key, "status": "error"}
        try:
            fresh = client.get_item(key)
            fresh_data = _item_data(fresh)
            fresh_plan = plan_item(fresh)
            if fresh_plan is None:
                result.update(status="skipped", reason="item-no-longer-needs-planned-repair")
            elif fresh_plan["expected"] != action.get("expected") or fresh_plan[
                "patch"
            ] != action.get("patch"):
                result.update(status="skipped", reason="item-changed-since-review")
            else:
                version = _item_version(fresh, fresh_data)
                client.patch_item(key, dict(fresh_plan["patch"]), version=version)
                after_data = _item_data(client.get_item(key))
                if _field_values_match(after_data, fresh_plan["patch"]):
                    result.update(status="patched", fields=sorted(fresh_plan["patch"]))
                else:
                    result.update(status="error", reason="post-write-verification-failed")
        except Exception as exc:  # noqa: BLE001 -- report every item; do not hide partial batch state.
            result.update(status="error", error=f"{type(exc).__name__}: {exc}")
        results.append(result)
    return results
