"""Compatibility re-export of ``lib.export_refs`` for ``zotero.refs_export`` callers."""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
for _candidate in (_HERE.parents[1], _HERE.parents[2]):
    if (_candidate / "lib" / "__init__.py").is_file():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break

import lib.export_refs as _lib_export_refs  # noqa: E402

globals().update(vars(_lib_export_refs))
