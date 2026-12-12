"""Pure helpers: grant ID extraction, normalization, Extra merge."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any, Optional

# NIH activity codes commonly seen in acknowledgements.
_NIH_ACTIVITY = (
    r"(?:R0[0-9]|R1[0-9]|R2[0-9]|R3[0-9]|R5[0-9]|R6[0-9]|R00|"
    r"K0[0-9]|K1[0-9]|K2[0-9]|K9[0-9]|F3[0-9]|T3[0-9]|T15|"
    r"P0[0-9]|P2[0-9]|P3[0-9]|P5[0-9]|"
    r"U0[0-9]|U1[0-9]|U2[0-9]|U5[0-9]|UL1|TL1|UG3|UH3|UM1|"
    r"DP[0-9]|RC[0-9]|RF1|OT2|S06)"
)
# Optional leading appl type digit, institute (2 letters), 5–6 digit serial, optional suffix.
NIH_CORE_RE = re.compile(
    rf"\b(?P<full>(?P<prefix>[1-9])?(?P<activity>{_NIH_ACTIVITY})"
    rf"(?P<ic>[A-Z]{{2}})(?P<serial>\d{{5,6}})(?P<suffix>-\d{{2}}[A-Z0-9]*)?)\b",
    re.IGNORECASE,
)
# Spaced form: R01 CA 123456 / R01-CA-123456
NIH_SPACED_RE = re.compile(
    rf"\b(?P<activity>{_NIH_ACTIVITY})[\s\-]*(?P<ic>[A-Z]{{2}})[\s\-]*(?P<serial>\d{{5,6}})\b",
    re.IGNORECASE,
)

NSF_RE = re.compile(
    r"\b(?:NSF[\s\-]*)?(?P<code>(?:BCS|SES|DMS|IIS|CNS|CHE|PHY|BIO|ENG|GEO|SBE|EPS|DRL|DGE|OISE|ASC)"
    r"[\s\-]?\d{6,8})\b",
    re.IGNORECASE,
)
NSF_AWARD_RE = re.compile(
    r"\bNSF\s+(?:Award|Grant)\s*(?:No\.?|Number|#)?\s*(?P<num>\d{6,8})\b",
    re.IGNORECASE,
)
VA_RE = re.compile(
    r"\b(?:VA|Department of Veterans Affairs)\s+"
    r"(?:Merit\s+)?(?:Award|Grant)\s*(?:No\.?|Number|#)?\s*(?P<id>[A-Z]{1,5}[\-]?\d{4,12})\b",
    re.IGNORECASE,
)
WELLCOME_RE = re.compile(
    r"\bWellcome(?:\s+Trust)?\s+(?:Grant|Award)?\s*(?:No\.?|#)?\s*(?P<id>\d{5,8})\b",
    re.IGNORECASE,
)
ERC_RE = re.compile(
    r"\b(?:ERC|European Research Council)\s+(?:Grant|Award)?\s*(?:No\.?|#)?\s*"
    r"(?P<id>(?:ERC-)?[A-Z0-9\-]{4,20})\b",
    re.IGNORECASE,
)
DOD_RE = re.compile(
    r"\b(?:DoD|Department of Defense|CDMRP)\s+"
    r"(?:Award|Grant|Contract)?\s*(?:No\.?|Number|#)?\s*"
    r"(?P<id>W81XWH[\-]?\d{2}[\-]?\d{4}|[A-Z]{2,6}[\-]?\d{5,12})\b",
    re.IGNORECASE,
)
UKRI_RE = re.compile(
    r"\b(?:UKRI|MRC|EPSRC|BBSRC|ESRC|AHRC|NERC)\s+"
    r"(?:Grant|Award)?\s*(?:No\.?|Number|#)?\s*(?P<id>[A-Z]{2}\/?[A-Z0-9]{4,12})\b",
    re.IGNORECASE,
)

CONTEXT_RE = re.compile(
    r"(?:supported by|funding|funded by|grant(?:s)?|award(?:s)?|acknowledg|"
    r"national institutes of health|\bnih\b|\bnsf\b|research reported in|"
    r"this work was|financial support)",
    re.IGNORECASE,
)

AGENCY_GRANT_PREFIX = "Agency Grant#:"
AGENCY_GRANT_LINE_RE = re.compile(r"^Agency Grant#:\s*", re.IGNORECASE)
# Legacy machine line from an earlier draft; stripped on merge / bib export.
GRANTS_MACHINE_RE = re.compile(r"^grants:\s*", re.IGNORECASE)


@dataclass(frozen=True)
class GrantHit:
    agency: str
    display_id: str
    core_id: str
    confidence: str  # high | medium | low
    source: str  # pdf | ocr | crossref | openalex
    snippet: str = ""
    page: Optional[int] = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _pad_nih_serial(serial: str) -> str:
    """NIH serials are 6 digits; left-pad 5-digit OCR/ack truncations."""
    s = (serial or "").strip()
    if len(s) == 5 and s.isdigit():
        return "0" + s
    return s


def normalize_nih_core(raw: str) -> str:
    """Return uppercase core project number with 6-digit serial (e.g. R01CA012345)."""
    s = (raw or "").upper().strip()
    m = NIH_CORE_RE.search(s)
    if m:
        return (
            f"{m.group('activity').upper()}"
            f"{m.group('ic').upper()}"
            f"{_pad_nih_serial(m.group('serial'))}"
        )
    m2 = NIH_SPACED_RE.search(s)
    if m2:
        return (
            f"{m2.group('activity').upper()}"
            f"{m2.group('ic').upper()}"
            f"{_pad_nih_serial(m2.group('serial'))}"
        )
    # Last resort: strip spaces/hyphens and re-match (handles R01-CA-123456).
    compact = re.sub(r"[\s\-]+", "", s)
    m3 = re.search(
        rf"(?P<activity>{_NIH_ACTIVITY})(?P<ic>[A-Z]{{2}})(?P<serial>\d{{5,6}})",
        compact,
        re.IGNORECASE,
    )
    if m3:
        return (
            f"{m3.group('activity').upper()}"
            f"{m3.group('ic').upper()}"
            f"{_pad_nih_serial(m3.group('serial'))}"
        )
    return compact


def nih_lookup_forms(core_id: str) -> list[str]:
    """Candidate project_nums for RePORTER (core + common full forms)."""
    core = normalize_nih_core(core_id)
    forms = [core]
    # Also try unpadded 5-digit if we padded (rare reverse path).
    m = re.fullmatch(
        rf"(?P<activity>{_NIH_ACTIVITY})(?P<ic>[A-Z]{{2}})(?P<serial>\d{{6}})",
        core,
        re.IGNORECASE,
    )
    if m and m.group("serial").startswith("0"):
        short = (
            f"{m.group('activity').upper()}{m.group('ic').upper()}{m.group('serial')[1:]}"
        )
        forms.append(short)
    for digit in ("1", "2", "3", "4", "5"):
        forms.append(f"{digit}{core}")
    for suf in ("-01", "-02", "-03"):
        forms.append(f"1{core}{suf}")
    seen: set[str] = set()
    out: list[str] = []
    for f in forms:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def _confidence(text: str, start: int, end: int) -> str:
    lo = max(0, start - 140)
    hi = min(len(text), end + 140)
    window = text[lo:hi]
    if CONTEXT_RE.search(window):
        return "high"
    return "medium"


def _snippet(text: str, start: int, end: int, radius: int = 80) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    return re.sub(r"\s+", " ", text[lo:hi]).strip()


def extract_grants_from_text(
    text: str,
    *,
    source: str = "pdf",
    page: Optional[int] = None,
) -> list[GrantHit]:
    """Extract grant hits from a text blob."""
    if not text or not text.strip():
        return []
    hits: list[GrantHit] = []
    seen: set[tuple[str, str]] = set()

    def add(
        agency: str,
        display: str,
        core: str,
        start: int,
        end: int,
        *,
        confidence: Optional[str] = None,
    ) -> None:
        key = (agency, core)
        if key in seen:
            return
        seen.add(key)
        hits.append(
            GrantHit(
                agency=agency,
                display_id=display,
                core_id=core,
                confidence=confidence or _confidence(text, start, end),
                source=source,
                snippet=_snippet(text, start, end),
                page=page,
            )
        )

    for m in NIH_CORE_RE.finditer(text):
        core = normalize_nih_core(m.group("full"))
        if not looks_like_nih_core(core):
            continue
        add("NIH", core, core, m.start(), m.end())
    for m in NIH_SPACED_RE.finditer(text):
        core = normalize_nih_core(
            f"{m.group('activity')}{m.group('ic')}{m.group('serial')}"
        )
        if not looks_like_nih_core(core):
            continue
        add("NIH", core, core, m.start(), m.end())
    for m in NSF_RE.finditer(text):
        code = re.sub(r"[\s]+", "-", m.group("code").upper())
        code = re.sub(r"-+", "-", code)
        conf = _confidence(text, m.start(), m.end())
        # Bare program+digits (no NSF token) only when funding context is present.
        if not re.search(r"NSF", m.group(0), re.I) and conf != "high":
            continue
        add("NSF", code, code, m.start(), m.end(), confidence=conf)
    for m in NSF_AWARD_RE.finditer(text):
        code = m.group("num")
        add("NSF", code, code, m.start(), m.end())
    for m in VA_RE.finditer(text):
        code = m.group("id").upper()
        add("VA", code, code, m.start(), m.end())
    for m in WELLCOME_RE.finditer(text):
        code = m.group("id")
        add("Wellcome", code, code, m.start(), m.end())
    for m in ERC_RE.finditer(text):
        code = m.group("id").upper()
        add("ERC", code, code, m.start(), m.end())
    for m in DOD_RE.finditer(text):
        code = m.group("id").upper().replace(" ", "")
        add("DoD", code, code, m.start(), m.end())
    for m in UKRI_RE.finditer(text):
        code = m.group("id").upper()
        add("UKRI", code, code, m.start(), m.end())

    return hits


def merge_hits(hits: Iterable[GrantHit]) -> list[GrantHit]:
    """Dedupe by (agency, core); keep best confidence."""
    rank = {"high": 3, "medium": 2, "low": 1}
    best: dict[tuple[str, str], GrantHit] = {}
    for h in hits:
        agency = h.agency
        core = normalize_nih_core(h.core_id) if agency == "NIH" else h.core_id
        display = core if agency == "NIH" else h.display_id
        h2 = GrantHit(
            agency=agency,
            display_id=display,
            core_id=core,
            confidence=h.confidence,
            source=h.source,
            snippet=h.snippet,
            page=h.page,
        )
        key = (h2.agency, h2.core_id)
        cur = best.get(key)
        if cur is None or rank.get(h2.confidence, 0) > rank.get(cur.confidence, 0):
            best[key] = h2
    return sorted(best.values(), key=lambda x: (x.agency, x.core_id))


def agency_grant_line(hit: GrantHit) -> str:
    """Canonical Extra line: ``Agency Grant#: NIH R01CA012345``."""
    return f"{AGENCY_GRANT_PREFIX} {hit.agency} {hit.display_id}"


def parse_agency_grant_lines(extra: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for line in (extra or "").splitlines():
        s = line.strip()
        if not AGENCY_GRANT_LINE_RE.match(s):
            continue
        body = AGENCY_GRANT_LINE_RE.sub("", s).strip()
        if not body:
            continue
        parts = body.split(None, 1)
        if len(parts) == 2:
            agency, gid = parts[0], parts[1]
            if agency.upper() == "NIH":
                raw = gid
                gid = normalize_nih_core(gid)
                # Refuse silent coercion of garbage / embedded tokens into
                # plausible NIH cores (normalize_nih_core uses .search).
                if not looks_like_nih_core(gid):
                    out.append((agency, raw))
                    continue
            out.append((agency, gid))
        else:
            out.append(("Other", parts[0]))
    return out


def merge_extra_grants(extra: str, hits: Iterable[GrantHit]) -> str:
    """Append/replace ``Agency Grant#:`` lines; drop legacy ``grants:``; pad NIH IDs."""
    hits_l = merge_hits(hits)
    wanted_nih = {h.core_id for h in hits_l if h.agency == "NIH"}
    lines: list[str] = []
    seen: set[str] = set()
    for line in (extra or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if GRANTS_MACHINE_RE.match(s) or s.lower().startswith("grants:"):
            continue
        if AGENCY_GRANT_LINE_RE.match(s):
            body = AGENCY_GRANT_LINE_RE.sub("", s).strip()
            parts = body.split(None, 1)
            if len(parts) == 2 and parts[0].upper() == "NIH":
                padded = normalize_nih_core(parts[1])
                # Keep only padded NIH cores; drop garbage Agency Grant# lines.
                if not looks_like_nih_core(padded) and padded not in wanted_nih:
                    continue
                body = f"NIH {padded}"
            key = re.sub(r"\s+", " ", body).upper()
            if key in seen:
                continue
            seen.add(key)
            lines.append(f"{AGENCY_GRANT_PREFIX} {body}")
            continue
        lines.append(line.rstrip())
    for h in hits_l:
        body = f"{h.agency} {h.display_id}"
        key = re.sub(r"\s+", " ", body).upper()
        if key in seen:
            continue
        # Replace prior unpadded NIH line if present under different serial spelling.
        if h.agency == "NIH":
            drop = []
            for sk in seen:
                if sk.startswith("NIH ") and normalize_nih_core(sk[4:]) == h.core_id:
                    drop.append(sk)
            for sk in drop:
                seen.discard(sk)
                lines = [
                    ln
                    for ln in lines
                    if not (
                        AGENCY_GRANT_LINE_RE.match(ln.strip())
                        and normalize_nih_core(
                            AGENCY_GRANT_LINE_RE.sub("", ln.strip()).split(None, 1)[-1]
                        )
                        == h.core_id
                        and "NIH" in ln.upper()
                    )
                ]
        seen.add(key)
        lines.append(agency_grant_line(h))
    return "\n".join(lines).strip()


def strip_grants_from_bib_note(note: str) -> str:
    """Remove grant Extra pollution from a bibtex note field body."""
    if not note:
        return note
    chunks = re.split(r"\s*;\s*|\n", note)
    kept = []
    for ch in chunks:
        t = ch.strip()
        if not t:
            continue
        if AGENCY_GRANT_LINE_RE.match(t) or GRANTS_MACHINE_RE.match(t):
            continue
        if t.lower().startswith("grants:"):
            continue
        low = t.lower()
        if low.startswith("citing_zotero_keys:") or low.startswith(
            "funded_by_zotero_keys:"
        ):
            continue
        kept.append(t)
    return "; ".join(kept)


def applyable_hits(hits: Iterable[GrantHit], *, min_confidence: str = "high") -> list[GrantHit]:
    rank = {"high": 3, "medium": 2, "low": 1}
    floor = rank.get(min_confidence, 3)
    return [h for h in merge_hits(hits) if rank.get(h.confidence, 0) >= floor]


def looks_like_nih_core(core_id: str) -> bool:
    """True when ID has an activity code + institute + serial (not bare DK123456)."""
    s = normalize_nih_core(core_id or "")
    return bool(
        re.fullmatch(
            rf"(?:[1-9])?{_NIH_ACTIVITY}[A-Z]{{2}}\d{{6}}(?:-\d{{2}}[A-Z0-9]*)?",
            s,
        )
    )
