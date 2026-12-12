"""Provider-neutral building blocks for bibliographic library workflows.

External-service I/O belongs in ``clients/<provider>/``. Project policy and
entry-point scripts stay with their projects. This package owns reusable,
deterministic library-domain logic shared by both layers (`'lib 'code`).
"""

from .casing import (
    is_shouting,
    normalize_author_name,
    sentence_case_title,
    title_case_words,
)
from .citekeys import CitekeyStyle, make_citekey, make_pascal_citekey, make_wc_citekey
from .dates import extract_year, has_year
from .fields import REQUIRED_FIELDS, casing_issues, field_gaps, has_identifier
from .grants import (
    GrantHit,
    applyable_hits,
    extract_grants_from_text,
    merge_extra_grants,
    merge_hits,
    normalize_nih_core,
    strip_grants_from_bib_note,
)
from .identifiers import (
    doi_url,
    is_bad_doi,
    is_media_doi,
    looks_like_doi,
    normalize_doi,
    to_bare_doi,
)
from .journals import (
    JOURNAL_EXPAND,
    OFFICIAL_SHORT,
    expanded_name,
    looks_abbreviated,
    needs_case_fix,
    normalize_journal,
)
from .matching import MatchDecision, decide_title_match, pick_best_match
from .notes import (
    CITE_COUNTS_MARKER,
    find_cite_counts_note,
    format_cite_counts_note,
    parse_cite_counts_note,
)
from .text import (
    clean_abstract,
    needs_sanitize,
    normalize_title,
    reconstruct_inverted_abstract,
    sanitize_field,
    strip_markup,
)

__all__ = [
    "CITE_COUNTS_MARKER",
    "JOURNAL_EXPAND",
    "OFFICIAL_SHORT",
    "REQUIRED_FIELDS",
    "CitekeyStyle",
    "GrantHit",
    "MatchDecision",
    "applyable_hits",
    "casing_issues",
    "clean_abstract",
    "decide_title_match",
    "doi_url",
    "expanded_name",
    "extract_grants_from_text",
    "extract_year",
    "field_gaps",
    "find_cite_counts_note",
    "format_cite_counts_note",
    "has_identifier",
    "has_year",
    "is_bad_doi",
    "is_media_doi",
    "is_shouting",
    "looks_abbreviated",
    "looks_like_doi",
    "make_citekey",
    "make_pascal_citekey",
    "make_wc_citekey",
    "merge_extra_grants",
    "merge_hits",
    "needs_case_fix",
    "needs_sanitize",
    "normalize_author_name",
    "normalize_doi",
    "normalize_journal",
    "normalize_nih_core",
    "normalize_title",
    "parse_cite_counts_note",
    "pick_best_match",
    "reconstruct_inverted_abstract",
    "sanitize_field",
    "sentence_case_title",
    "strip_grants_from_bib_note",
    "strip_markup",
    "title_case_words",
    "to_bare_doi",
]
