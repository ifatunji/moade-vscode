"""Capitalization repair for bibliographic titles, names, and journal names.

Imported records arrive shouting (``VITAMIN D AND MORTALITY``), wholesale
lowercased, or with initials mangled. The repairs here are deterministic and
provider-neutral; which records to repair is a caller decision.
"""

from __future__ import annotations

import re

SMALL_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "but",
        "by",
        "for",
        "from",
        "in",
        "into",
        "nor",
        "of",
        "on",
        "or",
        "the",
        "to",
        "via",
        "vs",
        "vs.",
        "with",
    }
)

#: Tokens that stay fully uppercase when a name or title is re-cased.
ACRONYMS = frozenset({"JAMA", "BMJ", "PLOS", "PNAS", "USA", "UV", "DNA", "RNA"})


def is_shouting(text: str | None, *, min_letters: int = 4) -> bool:
    """Return whether text is predominantly uppercase and long enough to judge."""
    letters = [char for char in (text or "") if char.isalpha()]
    if len(letters) < min_letters:
        return False
    return (sum(1 for char in letters if char.isupper()) / len(letters)) >= 0.85


def _polish_scientific_title(text: str) -> str:
    """Restore compound and acronym casing in text that has been lowercased.

    Only safe as a step inside :func:`sentence_case_title`. It rewrites
    ``vitamin d`` to ``vitamin D`` case-insensitively, so calling it on a title
    that is already correctly cased would lowercase the leading ``Vitamin``.
    """
    value = text or ""
    value = re.sub(r"\bvitamin-d\b", "vitamin D", value, flags=re.IGNORECASE)
    value = re.sub(r"\bvitamin\s*d(\d+)\b", r"vitamin D\1", value, flags=re.IGNORECASE)
    value = re.sub(r"\bvitamin\s+d\b", "vitamin D", value, flags=re.IGNORECASE)
    for acronym in ("uv", "dna", "rna", "usa"):
        # Case-insensitive so an acronym is restored even when sentence casing
        # has already half-capitalized it ("Uv" -> "UV").
        value = re.sub(rf"\b{acronym}\b", acronym.upper(), value, flags=re.IGNORECASE)
    return value


def sentence_case_title(text: str) -> str:
    """Convert a shouting title to sentence case; leave mixed-case titles alone."""
    value = (text or "").strip()
    if not value or not is_shouting(value):
        return value
    out: list[str] = []
    capitalize_next = True
    for char in value.lower():
        if capitalize_next and char.isalpha():
            out.append(char.upper())
            capitalize_next = False
            continue
        out.append(char)
        if char in ".!?":
            capitalize_next = True
    # Restoring compound casing can lowercase the opening word ("Vitamin D" ->
    # "vitamin D"), so re-raise the first letter after polishing.
    polished = _polish_scientific_title("".join(out))
    for index, char in enumerate(polished):
        if char.isalpha():
            return polished[:index] + char.upper() + polished[index + 1 :]
    return polished


def title_case_words(text: str, *, acronyms: frozenset[str] = ACRONYMS) -> str:
    """Title-case a journal or press name, keeping small words lower mid-phrase."""
    value = (text or "").strip()
    if not value:
        return value
    out: list[str] = []
    word_index = 0
    for token in re.split(r"(\s+)", value.lower()):
        if not token or token.isspace():
            out.append(token)
            continue
        bare = token.strip(".,;:()[]")
        if bare.upper() in acronyms:
            out.append(token.replace(bare, bare.upper(), 1) if bare else token)
        elif word_index > 0 and bare.casefold() in SMALL_WORDS:
            out.append(token.lower())
        else:
            out.append(token[:1].upper() + token[1:])
        word_index += 1
    return "".join(out)


def _recase_surname(last: str) -> str:
    if "-" in last or " " in last:
        return "-".join(
            (part[:1].upper() + part[1:].lower()) if part else part
            for part in last.replace(" ", "-").split("-")
        )
    return last[:1].upper() + last[1:].lower() if last else last


def _deshout_given_tokens(given: str) -> str:
    """De-shout all-caps given-name words while keeping single-letter initials."""
    parts: list[str] = []
    for tok in re.split(r"(\s+)", given.strip()):
        if not tok or tok.isspace():
            parts.append(tok)
            continue
        bare = tok.rstrip(".")
        suffix = tok[len(bare) :]
        if len(bare) == 1 and bare.isalpha():
            parts.append(bare.upper() + suffix)
        elif is_shouting(bare, min_letters=2):
            parts.append(_recase_surname(bare) + suffix)
        else:
            parts.append(tok)
    return "".join(parts)


def normalize_author_name(last: str | None, first: str | None) -> tuple[str, str]:
    """Repair shouting surnames and mangled given-name initials."""
    surname = last or ""
    given = first or ""
    if is_shouting(surname, min_letters=2):
        surname = _recase_surname(surname)

    compact = re.sub(r"[\s.]+", "", given)
    tokens = [tok for tok in re.split(r"[\s.]+", given.strip()) if tok]
    if (
        compact
        and tokens
        and all(len(tok) == 1 and tok.isalpha() for tok in tokens)
        and len(compact) <= 4
        and ("." in given or " " in given)
    ):
        # Punctuated/spaced single-letter initials only: "T.L.", "T. L." -> "T.L."
        # Multi-letter given names ("Tod G.", "Yaa A.", "Li M.") never match here.
        joined = ".".join(tok.upper() for tok in tokens)
        given = f"{joined}." if given.strip().endswith(".") else joined
    elif re.fullmatch(r"[A-Z]{1,2}", given.strip()):
        # One or two unpunctuated capitals are initials ("TL"), not a name.
        # Three or more fall through and get de-shouted, because "MARY" and
        # "JOHN" are far more common than unpunctuated three-letter initials.
        given = given.strip()
    elif is_shouting(given, min_letters=2):
        given = _deshout_given_tokens(given)
    elif re.fullmatch(r"([A-Za-z]\.)+[A-Za-z]\.?", given):
        joined = ".".join(letter.upper() for letter in re.findall(r"[A-Za-z]", given))
        given = f"{joined}." if given.strip().endswith(".") else joined
    return surname, given
