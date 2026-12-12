"""Command-line layer for the Zotero client.

Split so that each piece answers one question:

- `parser.py`   -- which flags and subcommands exist
- `output.py`   -- how results are printed
- `handlers_*`  -- what each subcommand actually does
- `doctor.py`   -- the setup diagnostic
- `main.py`     -- wiring: parse, build clients, dispatch

Nothing here is needed to use the client as a library; import
`zotero.ZoteroAPIClient` directly for that.
"""

from __future__ import annotations
