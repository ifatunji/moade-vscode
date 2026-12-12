#!/usr/bin/env python3
"""Command-line entry point and compatibility surface for the Zotero client.

This file used to hold the entire client -- roughly 8,900 lines of API client,
local-database explorer, AI helpers, and CLI in one place. That implementation
now lives in focused modules next to this one (see `README.md` for the tour);
what remains here is the front door.

It exists in this shape because four different callers reach the client four
different ways, and all four must keep working:

1. As a script -- `python zot.py --format json get --key ABCD1234`.
2. Loaded by file path with no package context -- `spec_from_file_location(...)`
   on this file. That is why the sibling directory is put on `sys.path` below
   instead of using relative imports, which would fail without a parent package.
3. As a bare module -- `import zot` after adding this directory to `sys.path`.
4. As a package -- `from zotero import ZoteroAPIClient` (see `__init__.py`).

For new code, prefer `from zotero import ZoteroAPIClient`. Import a specific
module (`from zotero.api import ...`) when you want to be explicit about which
layer you depend on.

Credential source:
  <VS Code User config>/.env/zotero_api.key
                    (for example ~/Library/Application Support/Code/User/.env/zotero_api.key on macOS)
  OPENAI_API_KEY     (required for analyze-* commands)
  OPENAI_MODEL       (optional default model alias/id)
  ZOTERO_DB_PATH     (optional; otherwise auto-detected on macOS)
"""

from __future__ import annotations

import importlib as _importlib
import pathlib as _pathlib
import sys as _sys
import types as _types

# Case 2 and 3 above: this file may be executed or imported with no package
# context, so `from .api import ...` is not available. Adding whichever
# directory contains the `zotero` package makes `zotero.<module>` importable by
# absolute name in every case, including when run as `python zot.py`.
#
# Two layouts have to work. Canonically this file sits *inside* the package, so
# the package root is its grandparent (`.../clients/`). The VS Code extension
# instead syncs a copy of this file next to a `zotero/` directory, so the root
# is this file's own directory. Checking for `__init__.py` distinguishes them.
_HERE = _pathlib.Path(__file__).resolve().parent
for _candidate in (_HERE.parent, _HERE):
    if (_candidate / "zotero" / "__init__.py").is_file():
        if str(_candidate) not in _sys.path:
            _sys.path.insert(0, str(_candidate))
        break
else:  # pragma: no cover - only reachable from a broken install
    raise ImportError(
        "Could not locate the 'zotero' package next to or above "
        f"{__file__}. Verify that scripts/zotero/__init__.py is present."
    )

# Import order mirrors the dependency order: leaves first, CLI last.
_MODULES = (
    "runtime",
    "env",
    "models",
    "progress",
    "util",
    "pdf",
    "metadata",
    "db",
    "local_access",
    "api",
    "repair",
    "ai",
    "translate",
    "schema",
    "fulltext",
    "bibexport",
    "cli.parser",
    "cli.output",
    "cli.handlers_web",
    "cli.handlers_utility",
    "cli.handlers_db",
    "cli.handlers_ai",
    "cli.doctor",
    "cli.main",
)


class _CompatModule(_types.ModuleType):
    """Presents the whole package as one flat namespace, like the old file.

    Reads and writes are *delegated*, not copied. That matters because callers
    written against the single-file version patch attributes directly --
    `monkeypatch.setattr(zot, "SCRIPT_PATH", ...)` in the test suite, for
    instance. A plain copy would accept the write and change nothing, failing
    silently; delegating means such a patch lands on the real module.

    Writes fan out to every module in the package that already holds the name,
    which reproduces the old behavior where one module-level global was visible
    to all the code that referenced it. Patching `SCRIPT_PATH` has to reach
    `env`, not just `runtime`, or the patch does nothing.

    Fan-out deliberately stops at imported third-party and standard-library
    modules: assigning `zot.json` should not rewrite `json` in fifteen modules.
    The exception is `REBINDABLE_MODULES`, whose values genuinely are swapped at
    runtime by `runtime._load_http_modules`.
    """

    # Module-valued globals that the package itself rebinds, so a write to them
    # must propagate the same way a non-module value does.
    REBINDABLE_MODULES = frozenset({"requests", "urllib3"})

    _owners: dict = {}
    _members: dict = {}

    @classmethod
    def _fan_out_targets(cls, name: str) -> list:
        """Return the modules a write to `name` should reach."""
        holders = cls._members.get(name) or []
        if name in cls.REBINDABLE_MODULES:
            return holders
        owner = cls._owners.get(name)
        if owner is not None and _types.ModuleType is type(getattr(owner, name, None)):
            # A plain imported module: keep the write local to its owner.
            return [owner]
        return holders

    def __getattr__(self, name: str):
        try:
            owner = _CompatModule._owners[name]
        except KeyError:
            raise AttributeError(
                f"module {self.__name__!r} has no attribute {name!r}"
            ) from None
        return getattr(owner, name)

    def __setattr__(self, name: str, value) -> None:
        targets = _CompatModule._fan_out_targets(name)
        if not targets:
            object.__setattr__(self, name, value)
            return
        for module in targets:
            setattr(module, name, value)

    def __delattr__(self, name: str) -> None:
        targets = _CompatModule._fan_out_targets(name)
        if not targets:
            object.__delattr__(self, name)
            return
        for module in targets:
            delattr(module, name)

    def __dir__(self):
        return sorted(set(object.__dir__(self)) | set(_CompatModule._owners))


def _build_namespace() -> None:
    """Index every package-level name so the shim can delegate to its owner.

    `_owners` records where a name is defined (first module wins, matching the
    original file's top-to-bottom precedence). `_members` records every module
    holding that name, including modules that imported it by value, so a write
    reaches all of them.
    """
    owners = _CompatModule._owners
    members = _CompatModule._members
    for module_name in _MODULES:
        module = _importlib.import_module(f"zotero.{module_name}")
        for attr in vars(module):
            if attr.startswith("__"):
                continue
            owners.setdefault(attr, module)
            members.setdefault(attr, []).append(module)


_build_namespace()
_sys.modules[__name__].__class__ = _CompatModule


if __name__ == "__main__":
    # Imported explicitly rather than relied on from the shim namespace: the
    # delegation above works for attribute access on the module object, not for
    # bare name lookups inside this file's own code.
    from zotero import runtime as _runtime
    from zotero.cli.main import main

    try:
        main()
    except KeyboardInterrupt:
        _sys.exit(130)
    except Exception as exc:  # noqa: BLE001
        # `requests` may be None when its install failed; check before using it.
        if _runtime.requests is not None and isinstance(exc, _runtime.requests.HTTPError):
            response = getattr(exc, "response", None)
            if response is not None:
                _sys.stderr.write(f"HTTP error: {response.status_code} {response.text}\n")
            else:
                _sys.stderr.write(f"HTTP error: {exc}\n")
            _sys.exit(1)
        _sys.stderr.write(f"Error: {exc}\n")
        _sys.exit(1)
