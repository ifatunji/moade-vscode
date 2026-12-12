"""Ensure bundled ``scripts/`` root is on ``sys.path`` for sibling imports."""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPTS_ROOT = Path(__file__).resolve().parent.parent


def ensure_meta_paths() -> Path:
    text = str(_SCRIPTS_ROOT)
    if _SCRIPTS_ROOT.is_dir() and text not in sys.path:
        sys.path.insert(0, text)
    return _SCRIPTS_ROOT


META_ROOT = _SCRIPTS_ROOT
CLIENTS_DIR = _SCRIPTS_ROOT

ensure_meta_paths()
