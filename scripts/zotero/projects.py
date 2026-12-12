"""User-configurable project registry for parameterized Zotero exports and audits.

In the standalone Moade distribution, no personal or institution-specific
projects are bundled in source code. Users may optionally declare project
entries in ``zotero_projects.json`` inside their VS Code user ``.env`` folder
(or point ``MOADE_ZOTERO_PROJECTS_FILE`` at a JSON file).

Example ``zotero_projects.json``::

    {
      "projects": {
        "example": {
          "library_type": "user",
          "library_id": 123456,
          "collection_key": "ABCD1234",
          "docs_root": "~/Documents/Research/Example",
          "bib_path": "~/Documents/Research/Example/refs.bib",
          "citekey_style": "wc",
          "label": "Example Project",
          "kind": "rp"
        }
      },
      "aliases": {
        "ex": "example"
      }
    }
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional

from .env import _defaultMoade_env_folder

CitekeyStyle = Literal["wc", "pascal"]
LibraryType = Literal["user", "group"]
ProjectKind = Literal["rp", "class", "per", "sp", "lab"]
ProjectName = str
LibraryArmName = Literal["r", "c"]
LibraryArmState = Literal["ready", "unresolved"]


@dataclass(frozen=True)
class CollectionArm:
    """One named, recursively-addressable arm of a split project library."""

    name: LibraryArmName
    expected_path: str
    collection_key: Optional[str] = None
    include_descendant_collections: bool = True
    state: LibraryArmState = "ready"


@dataclass(frozen=True)
class ProjectSpec:
    """Configuration for one project's Zotero collection and optional refs bib."""

    name: ProjectName
    library_type: LibraryType
    library_id: int
    collection_key: Optional[str]
    docs_root: Path
    bib_path: Optional[Path]
    header: str
    citekey_style: CitekeyStyle
    label: str
    include_descendant_collections: bool = True
    collection_arms: tuple[CollectionArm, ...] = ()
    kind: ProjectKind = "rp"
    expected_collection_path: Optional[str] = None

    @property
    def has_collection_arms(self) -> bool:
        return bool(self.collection_arms)

    @property
    def is_split_library(self) -> bool:
        return self.has_collection_arms


def default_projects_registry_path() -> Path:
    """Return the path to the optional user-local Zotero projects JSON file."""
    override = os.environ.get("MOADE_ZOTERO_PROJECTS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return _defaultMoade_env_folder() / "zotero_projects.json"


def _parse_arm(raw: dict[str, Any]) -> CollectionArm:
    return CollectionArm(
        name=raw["name"],
        expected_path=str(raw.get("expected_path", "")),
        collection_key=raw.get("collection_key"),
        include_descendant_collections=bool(
            raw.get("include_descendant_collections", True)
        ),
        state=raw.get("state", "ready"),
    )


def _parse_project(key: str, raw: dict[str, Any]) -> ProjectSpec:
    docs_root = Path(str(raw["docs_root"])).expanduser()
    bib_raw = raw.get("bib_path")
    bib_path = Path(str(bib_raw)).expanduser() if bib_raw else None
    label = str(raw.get("label") or key)
    header = str(raw.get("header") or f"% {label} bibliography export\n")
    arms = tuple(_parse_arm(a) for a in raw.get("collection_arms", ()))
    return ProjectSpec(
        name=key,
        library_type=raw.get("library_type", "user"),
        library_id=int(raw["library_id"]),
        collection_key=raw.get("collection_key"),
        docs_root=docs_root,
        bib_path=bib_path,
        header=header,
        citekey_style=raw.get("citekey_style", "wc"),
        label=label,
        include_descendant_collections=bool(
            raw.get("include_descendant_collections", True)
        ),
        collection_arms=arms,
        kind=raw.get("kind", "rp"),
        expected_collection_path=raw.get("expected_collection_path"),
    )


def _load_registry() -> tuple[dict[str, ProjectSpec], dict[str, str]]:
    reg_path = default_projects_registry_path()
    if not reg_path.is_file():
        return {}, {}
    try:
        payload = json.loads(reg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(payload, dict):
        return {}, {}

    projects_raw = payload.get("projects", {})
    aliases_raw = payload.get("aliases", {})
    projects: dict[str, ProjectSpec] = {}
    if isinstance(projects_raw, dict):
        for raw_key, spec_dict in projects_raw.items():
            if isinstance(spec_dict, dict):
                norm_key = str(raw_key).strip().lower()
                projects[norm_key] = _parse_project(norm_key, spec_dict)

    aliases: dict[str, str] = {}
    if isinstance(aliases_raw, dict):
        for alias_key, target in aliases_raw.items():
            aliases[str(alias_key).strip().lower()] = str(target).strip().lower()

    return projects, aliases


def get_project(name: str) -> ProjectSpec:
    """Return the project spec for *name* (case-insensitive)."""
    projects, aliases = _load_registry()
    key = name.strip().lower()
    key = aliases.get(key, key)
    if key not in projects:
        reg_path = default_projects_registry_path()
        if not projects:
            raise KeyError(
                f"No Zotero projects are configured (looked for {reg_path}). "
                "Create zotero_projects.json or pass explicit --library-id / --collection flags."
            )
        known = ", ".join(sorted({*projects, *aliases}))
        raise KeyError(f"Unknown project {name!r}; expected one of: {known}")
    return projects[key]


def list_projects() -> list[str]:
    """Return registered project names and aliases (CLI choices)."""
    projects, aliases = _load_registry()
    return sorted({*projects, *aliases})
