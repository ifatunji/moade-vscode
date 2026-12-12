"""Zotero client for Moade -- Web API, local database, and reading helpers.

Start here:

    from zotero import ZoteroAPIClient, load_env_files

    load_env_files()                      # apply non-secret runtime settings
    with ZoteroAPIClient() as client:     # closes the HTTP session on exit
        items = client.list_top_items(limit=25)

`load_env_files()` is a separate call on purpose: it loads only non-secret
runtime settings. The client reads its Zotero credential directly from the
one approved private key file and never exports it into the process environment.

Module tour (full detail in README.md):

    api         the Web API client -- most work starts here
    db          read-only access to the local zotero.sqlite file
    local_access  web→local fallback (probe + local attach/search)
    models      response shapes and item TypedDicts
    env         credential resolution
    runtime     lazily imported third-party HTTP dependencies
    pdf         text extraction and its on-disk cache
    metadata    parsing creators and titles out of messy sources
    repair      filling gaps in existing items (missing PDFs, missing authors)
    translate   translation-server bridge, BibTeX and RIS parsing
    schema      Zotero item-type schema download and validation
    bibexport   bibliography export and citation formatting
    projects    registered research-project specs (life/white/distinct/…)
    citekeys    WC and Pascal citekey builders shared by project exports
    refs_export parameterized `'lib` → `'refs` export with ownership guard
    lib_audit   read-only metadata quality audit (EZproxy, fused creators, …)
    lib_status  read-only 'lib coverage roll-up (PDF/abstract/DOI; agent 'status)
    fulltext    local full-text search index
    ai          optional OpenAI summarization helpers
    cli/        the `zot.py` command line
    util        small helpers shared across layers
    progress    optional terminal progress bars

`zot.py` is the command-line entry point and a back-compatibility shim; it
re-exports this package's full namespace for callers written before the split.
"""

from __future__ import annotations

from .api import (
    ZoteroAPIClient,
    iter_all,
    paginate_all,
    unwrap_response_data,
)
from .db import ZoteroDB
from .env import load_env_files
from .pdf import default_cache_dir

__version__ = "0.2.0"
__all__ = [
    "ZoteroAPIClient",
    "ZoteroDB",
    "default_cache_dir",
    "iter_all",
    "load_env_files",
    "paginate_all",
    "unwrap_response_data",
]
