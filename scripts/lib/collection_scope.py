"""Resolve registered Zotero collection arms into safe, recursive scopes.

This is workflow-tier code: project policy (keys and expected paths) stays in
``zotero.projects`` while this module performs provider-backed collection-tree
resolution.  It deliberately rejects unresolved split arms rather than
falling back to a historical single collection or an entire library.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional

from lib._bootstrap import ensure_meta_paths

ensure_meta_paths()

from zotero.api import ZoteroAPIClient, paginate_all, unwrap_response_data
from zotero.projects import CollectionArm, ProjectSpec
from zotero.util import extract_item_data

ARM_CHOICES = ("r", "c", "both")


class CollectionScopeError(ValueError):
    """Raised when a requested registered library scope cannot be used safely."""


@dataclass(frozen=True)
class CollectionScope:
    """Concrete collection keys selected for one project/arm request."""

    project: ProjectSpec
    selector: str
    arms: tuple[CollectionArm, ...]
    collection_keys_by_arm: Mapping[str, tuple[str | None, ...]]
    actual_path_by_arm: Mapping[str, str | None]

    @property
    def collection_keys(self) -> tuple[str | None, ...]:
        """Return stable, de-duplicated collection keys across selected arms."""
        keys: list[str | None] = []
        seen: set[str | None] = set()
        for arm in self.arms:
            for key in self.collection_keys_by_arm.get(arm.name, ()):
                if key in seen:
                    continue
                seen.add(key)
                keys.append(key)
        return tuple(keys)

    @property
    def root_collection_keys(self) -> tuple[str | None, ...]:
        """Return the selected roots, preserving arm order."""
        return tuple(arm.collection_key for arm in self.arms)

    def arms_for_collection(self, key: str | None) -> tuple[str, ...]:
        """Return names of selected arms that include *key*."""
        return tuple(
            arm.name
            for arm in self.arms
            if key in self.collection_keys_by_arm.get(arm.name, ())
        )


def _normalise_path(value: str) -> str:
    return "/" + "/".join(part for part in value.split("/") if part) + "/"


def _legacy_arm(spec: ProjectSpec) -> CollectionArm:
    """Adapt the pre-split registry shape without changing its behavior."""
    return CollectionArm(
        name="r",
        expected_path=spec.expected_collection_path or "",
        collection_key=spec.collection_key,
        include_descendant_collections=spec.include_descendant_collections,
    )


def selected_collection_arms(
    spec: ProjectSpec,
    *,
    arm: Optional[str] = None,
) -> tuple[str, tuple[CollectionArm, ...]]:
    """Select registered arms without reaching Zotero.

    Non-split projects retain their historical whole-library/single-collection
    behavior and accept only the default ``both`` selector.  Split projects
    may choose ``r``, ``c``, or their explicit union ``both``.
    """
    selector = (arm or "both").strip().lower()
    if selector not in ARM_CHOICES:
        raise CollectionScopeError(
            f"Unknown library arm {arm!r}; expected one of: {', '.join(ARM_CHOICES)}."
        )

    if not spec.collection_arms:
        if selector != "both":
            raise CollectionScopeError(
                f"Project {spec.name!r} has one library scope; --arm {selector} is not valid."
            )
        return selector, (_legacy_arm(spec),)

    by_name = {item.name: item for item in spec.collection_arms}
    if selector == "both":
        selected = spec.collection_arms
    else:
        selected_arm = by_name.get(selector)
        if selected_arm is None:
            available = ", ".join(item.name for item in spec.collection_arms)
            raise CollectionScopeError(
                f"Project {spec.name!r} has no {selector!r} library arm; available: {available}."
            )
        selected = (selected_arm,)

    unresolved = [
        item
        for item in selected
        if item.state != "ready" or not item.collection_key
    ]
    if unresolved:
        details = "; ".join(
            f"{item.name} → {item.expected_path}" for item in unresolved
        )
        raise CollectionScopeError(
            f"Project {spec.name!r} library arm is unresolved ({details}). "
            "Do not fall back to a legacy collection or an entire library."
        )
    return selector, tuple(selected)


def _all_collections(client: ZoteroAPIClient) -> list[Mapping[str, Any]]:
    def fetch_page(limit: int, start: int) -> Any:
        return unwrap_response_data(client.list_collections(limit=limit, start=start))

    raw = paginate_all(fetch_page, limit=100, start=0)
    return [item for item in raw if isinstance(item, Mapping)]


def _collection_tree(
    collections: list[Mapping[str, Any]],
) -> tuple[dict[str, str | None], dict[str, str], dict[str, list[str]]]:
    parents: dict[str, str | None] = {}
    names: dict[str, str] = {}
    children: dict[str, list[str]] = {}
    for collection in collections:
        data = extract_item_data(collection)
        if not isinstance(data, Mapping):
            continue
        raw_key = data.get("key") or collection.get("key")
        key = str(raw_key or "")
        if not key:
            continue
        parent = data.get("parentCollection")
        parent_key = str(parent) if isinstance(parent, str) and parent else None
        parents[key] = parent_key
        names[key] = str(data.get("name") or "")
        if parent_key:
            children.setdefault(parent_key, []).append(key)
    for values in children.values():
        values.sort()
    return parents, names, children


def _collection_path(
    key: str,
    *,
    parents: Mapping[str, str | None],
    names: Mapping[str, str],
    library_root: str = "/My Library",
) -> str:
    parts: list[str] = []
    current: str | None = key
    seen: set[str] = set()
    while current:
        if current in seen:
            raise CollectionScopeError(f"Cycle detected in Zotero collection tree at {current}.")
        seen.add(current)
        name = names.get(current)
        if name is None:
            raise CollectionScopeError(
                f"Registered Zotero collection {key!r} is not present in the current library tree."
            )
        parts.append(name)
        current = parents.get(current)
    return _normalise_path(library_root + "/" + "/".join(reversed(parts)))


def _group_library_root(client: ZoteroAPIClient, library_id: int) -> str:
    """Resolve the group name from the authenticated user's live group list."""
    def fetch_page(limit: int, start: int) -> Any:
        return unwrap_response_data(client.list_groups(limit=limit, start=start))

    groups = paginate_all(fetch_page, limit=100, start=0)
    for group in groups:
        if not isinstance(group, Mapping):
            continue
        data = extract_item_data(group)
        if not isinstance(data, Mapping):
            continue
        if str(data.get("id") or group.get("id")) == str(library_id):
            name = str(data.get("name") or "").strip()
            if name:
                return f"/Group Libraries/{name}"
    raise CollectionScopeError(f"Zotero group {library_id} is absent from the authenticated group list.")


def _descendant_keys(root: str, children: Mapping[str, list[str]]) -> tuple[str, ...]:
    keys: list[str] = []
    pending = [root]
    while pending:
        key = pending.pop()
        keys.append(key)
        pending.extend(reversed(children.get(key, ())))
    return tuple(keys)


def resolve_collection_scope(
    client: ZoteroAPIClient,
    spec: ProjectSpec,
    *,
    arm: Optional[str] = None,
) -> CollectionScope:
    """Resolve a project arm into live collection keys and validate its path.

    An unresolved arm raises before an item endpoint is called.  For a split
    topic, this prevents an absent research root from degrading into the
    historical course collection or a full-library request.
    """
    selector, arms = selected_collection_arms(spec, arm=arm)
    requires_tree = any(
        item.collection_key
        and (item.include_descendant_collections or item.expected_path)
        for item in arms
    )

    parents: dict[str, str | None] = {}
    names: dict[str, str] = {}
    children: dict[str, list[str]] = {}
    if requires_tree:
        parents, names, children = _collection_tree(_all_collections(client))
    library_root = "/My Library"
    if requires_tree and spec.library_type == "group" and any(item.expected_path for item in arms):
        library_root = _group_library_root(client, spec.library_id)

    keys_by_arm: dict[str, tuple[str | None, ...]] = {}
    paths_by_arm: dict[str, str | None] = {}
    for item in arms:
        root = item.collection_key
        if root is None:
            # A non-split whole-library project (for example, a group library)
            # intentionally retains the historical None collection selector.
            keys_by_arm[item.name] = (None,)
            paths_by_arm[item.name] = None
            continue

        actual_path: str | None = None
        if requires_tree:
            actual_path = _collection_path(root, parents=parents, names=names, library_root=library_root)
            if item.expected_path and _normalise_path(actual_path) != _normalise_path(
                item.expected_path
            ):
                raise CollectionScopeError(
                    f"Project {spec.name!r} arm {item.name!r} resolves to {actual_path!r}, "
                    f"not its locked path {item.expected_path!r}."
                )
        keys_by_arm[item.name] = (
            _descendant_keys(root, children)
            if item.include_descendant_collections
            else (root,)
        )
        paths_by_arm[item.name] = actual_path

    return CollectionScope(
        project=spec,
        selector=selector,
        arms=arms,
        collection_keys_by_arm=keys_by_arm,
        actual_path_by_arm=paths_by_arm,
    )


def scope_metadata(scope: CollectionScope) -> dict[str, Any]:
    """Return a JSON-safe scope description for reports and stale-run checks."""
    return {
        "is_split_library": scope.project.has_collection_arms,
        "selector": scope.selector,
        "collection_keys": list(scope.collection_keys),
        "arms": [
            {
                "name": arm.name,
                "root_collection_key": arm.collection_key,
                "expected_path": arm.expected_path or None,
                "actual_path": scope.actual_path_by_arm.get(arm.name),
                "include_descendant_collections": arm.include_descendant_collections,
                "collection_keys": list(scope.collection_keys_by_arm.get(arm.name, ())),
            }
            for arm in scope.arms
        ],
    }
