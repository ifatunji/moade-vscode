"""Compatibility re-export of ``lib.status`` for ``zotero.lib_status`` callers."""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
for _candidate in (_HERE.parents[1], _HERE.parents[2]):
    if (_candidate / "lib" / "__init__.py").is_file():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break

import lib.status as _lib_status  # noqa: E402

globals().update(vars(_lib_status))
