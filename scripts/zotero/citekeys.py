"""Zotero compatibility surface for provider-neutral citekey helpers.

Re-exports shared bibliography helpers from the bundled ``lib`` package so
``from zotero.citekeys import ...`` works uniformly.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
for _candidate in (_HERE.parents[1], _HERE.parents[2]):
    if (_candidate / "lib" / "__init__.py").is_file():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break

from lib.citekeys import (  # noqa: E402
    CitekeyStyle,
    make_citekey,
    make_pascal_citekey,
    make_wc_citekey,
)
from lib.identifiers import normalize_doi, to_bare_doi  # noqa: E402
from lib.text import normalize_title, strip_markup  # noqa: E402

__all__ = [
    "CitekeyStyle",
    "make_citekey",
    "make_pascal_citekey",
    "make_wc_citekey",
    "normalize_doi",
    "normalize_title",
    "strip_markup",
    "to_bare_doi",
]
