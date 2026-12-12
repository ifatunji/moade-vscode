"""Feedly → research-inbox harvesting, relevance scoring, and typing.

This module is the Feedly-side core of the daily "scan every subscribed
feed, keep the relevant scholarly/news items, file them in Zotero"
pipeline. It is intentionally **client-pure**: it takes a
:class:`FeedlyClient` (or anything with the same ``stream_contents`` /
``get_profile`` surface) and returns plain dataclasses. Zotero
resolution + creation + dedup are injected by the caller (the
``inbox=`` meta capability), so everything here is unit-testable with a
fake client and no network.

Pipeline (W3 — professional tuning):

1. :func:`harvest` — pull recent entries from the user's *all
   subscriptions* stream (``user/<id>/category/global.all``),
   auto-paginating, bounded by a lookback window and a max-items cap.
2. :func:`build_candidates` — **weighted** relevance scoring (core
   race/ethnicity/migration terms weigh more than generic
   "inequality"), an ambiguity guard so "**black** cumin/sea/box" does
   not score as race, a junk-title filter (``Issue Information``,
   ``Corrigendum``, …), Zotero item-type classification, and a hard
   ``floor`` drop.
3. :func:`resolve_redirects` — follow Google-News / aggregator redirect
   URLs to the real publisher so links are clean and typing is correct.
4. :func:`select` — final keep/drop decision with an **LLM borderline
   judge**: items at/above ``llm_autokeep`` are kept outright; the
   ambiguous band is screened by an LLM against the user's research
   profile; with no key the layer degrades to the heuristic
   ``threshold``.

Defaults are seeded from the user's research areas (CLAUDE.md §1/§19);
override via :func:`load_config` (YAML).
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# ─── Weighted relevance terms (seeded from CLAUDE.md research areas) ──
#
# Weight tiers:
#   2.0  core identity/area terms (race, ethnicity, migration)
#   1.5  populations + domain terms (Black, labor market, health disparities)
#   1.0  supporting terms
#   0.5  generic terms that are only weakly indicative on their own

DEFAULT_TERM_WEIGHTS: dict[str, float] = {
    # core (2.0)
    "ethnoracial": 2.0, "ethnoraciality": 2.0, "ethnoracism": 2.0,
    "race": 2.0, "racial": 2.0, "racism": 2.0, "racialization": 2.0,
    "racialized": 2.0, "ethnicity": 2.0,
    "migration": 2.0, "migrant": 2.0, "immigrant": 2.0, "immigration": 2.0,
    # populations + domains (1.5)
    "ethnic": 1.5, "diaspora": 1.5, "african american": 2.0,
    "afro-": 1.5, "afro-american": 2.0, "afro-caribbean": 1.5,
    "labor market": 1.5, "labour market": 1.5, "employment discrimination": 1.5,
    "wage gap": 1.5, "population health": 1.5, "health disparities": 1.5,
    "health inequality": 1.5, "health inequities": 1.5,
    "segregation": 1.5, "discrimination": 1.5, "assimilation": 1.5,
    "nativity": 1.5, "intersectionality": 1.5,
    "sociology of education": 1.5, "educational attainment": 1.5,
    "naturalization": 1.5, "refugee": 1.5, "undocumented": 1.5,
    # supporting (1.0)
    "black": 1.0, "minoritized": 1.0, "xenophobia": 1.0, "colorism": 1.0,
    # generic / weak (0.5) — need a partner term to clear threshold
    "inequality": 0.5, "stratification": 0.5, "occupational": 0.5,
    "mortality": 0.5, "morbidity": 0.5, "school": 0.5, "education": 0.5,
    "poverty": 0.5, "demographic": 0.5,
}

# "black <noun>" phrases that are NOT about race; if every occurrence of
# "black" is followed by one of these, the term does not score.
BLACK_GUARD_NOUNS: frozenset[str] = frozenset({
    "cumin", "pepper", "peppercorn", "sea", "box", "boxes", "friday",
    "hole", "holes", "tea", "bear", "bears", "gold", "ice", "carbon",
    "walnut", "raspberry", "bean", "beans", "rice", "soil", "widow",
    "swan", "fly", "flies", "death", "market", "smith", "currant",
    "mold", "mould", "spot", "rot", "soldier", "panther",  # panther = animal sense
    "forest", "diamond", "opal", "garlic", "vinegar", "truffle",
})

# Title patterns for non-article journal front-matter / cruft.
JUNK_TITLE_RE = re.compile(
    r"^\s*(?:"
    r"issue information|corrigend(?:um|a)|errat(?:um|a)|editorial board|"
    r"front\s?matter|back\s?matter|table of contents|contents|index|"
    r"masthead|call for (?:papers|proposals)|book reviews?|cover(?: image)?|"
    r"in this issue|acknowledge?ments?|list of (?:contributors|reviewers)|"
    r"notes? for contributors|subscription information|reviewer acknowledge?ment|"
    r"thanks to (?:our )?reviewers|announcements?|retraction(?: notice)?"
    r")\b",
    re.IGNORECASE,
)

# Domains that are scholarly (→ journalArticle). Suffix-matched.
DEFAULT_JOURNAL_DOMAINS: list[str] = [
    "doi.org", "dx.doi.org",
    "jstor.org", "sagepub.com", "journals.sagepub.com",
    "tandfonline.com", "link.springer.com", "springer.com",
    "onlinelibrary.wiley.com", "wiley.com",
    "academic.oup.com", "oup.com", "cambridge.org",
    "sciencedirect.com", "nature.com", "science.org",
    "pnas.org", "annualreviews.org", "ncbi.nlm.nih.gov",
    "pubmed.ncbi.nlm.nih.gov", "ssrn.com", "nber.org",
    "muse.jhu.edu", "journals.uchicago.edu", "degruyter.com",
    "journals.plos.org", "frontiersin.org", "mdpi.com",
    "scholar.google.com", "arxiv.org", "osf.io", "socarxiv.org",
]

# Newspapers / news magazines (→ newspaperArticle).
DEFAULT_NEWS_DOMAINS: list[str] = [
    "nytimes.com", "washingtonpost.com", "wsj.com", "theguardian.com",
    "bbc.com", "bbc.co.uk", "npr.org", "apnews.com", "reuters.com",
    "bloomberg.com", "theatlantic.com", "newyorker.com", "vox.com",
    "politico.com", "thehill.com", "latimes.com", "chicagotribune.com",
    "chicagosuntimes.com", "economist.com", "ft.com", "propublica.org",
    "theconversation.com", "chronicle.com", "insidehighered.com",
    "fivethirtyeight.com", "slate.com", "motherjones.com",
]

# Aggregator/redirect domains whose URLs should be resolved to the
# underlying publisher before classification.
DEFAULT_REDIRECT_DOMAINS: list[str] = [
    "news.google.com", "news.url.google.com", "flipboard.com",
    "feedproxy.google.com", "feedburner.com",
]

ACADEMIC_TLD_SUFFIXES: tuple[str, ...] = (".edu", ".ac.uk", ".edu.au")

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")

DEFAULT_PROFILE = (
    "a sociologist studying race and ethnicity, ethnoraciality and inequality, "
    "migration, Black populations, labor markets, population health, and the "
    "sociology of education"
)


# ─── Config ──────────────────────────────────────────────────────────


@dataclass
class InboxConfig:
    """Tunables for harvest + filter. Override via YAML (:func:`load_config`)."""

    term_weights: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_TERM_WEIGHTS)
    )
    journal_domains: list[str] = field(
        default_factory=lambda: list(DEFAULT_JOURNAL_DOMAINS)
    )
    news_domains: list[str] = field(
        default_factory=lambda: list(DEFAULT_NEWS_DOMAINS)
    )
    redirect_domains: list[str] = field(
        default_factory=lambda: list(DEFAULT_REDIRECT_DOMAINS)
    )
    # Scoring gates.
    floor: float = 0.5          # below this: hard drop (never reaches LLM)
    threshold: float = 1.5      # heuristic keep line (LLM-inactive fallback)
    doi_bonus: float = 0.5      # added when a DOI is detected
    # LLM borderline judge.
    llm_enabled: bool = True
    llm_autokeep: float = 3.0   # at/above this score: keep without asking LLM
    llm_model: str = "gpt-4o-mini"
    profile: str = DEFAULT_PROFILE
    # Harvest + output.
    collection_name: str = "In Box"
    max_items: int = 300
    unread_only: bool = True
    lookback_hours: int = 26
    resolve_redirects: bool = True
    keep_types: list[str] = field(
        default_factory=lambda: [
            "journalArticle", "newspaperArticle", "blogPost", "webpage"
        ]
    )

    @property
    def lookback_ms(self) -> int:
        return int(self.lookback_hours * 3600 * 1000)

    @property
    def terms(self) -> list[str]:
        """The term keys (for display / simple callers)."""
        return list(self.term_weights)


def load_config(path: Path | None = None) -> InboxConfig:
    """Load an InboxConfig from YAML, falling back to defaults.

    Only keys present in the YAML override defaults. A ``terms:`` list
    (no weights) is accepted and mapped to weight 1.0 each;
    ``term_weights:`` (a mapping) is used verbatim.
    """
    cfg = InboxConfig()
    if path is None:
        return cfg
    p = Path(path).expanduser()
    if not p.exists():
        return cfg
    try:
        import yaml
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 — bad config must not crash the job
        return cfg
    if not isinstance(raw, dict):
        return cfg
    if isinstance(raw.get("term_weights"), dict):
        cfg.term_weights = {str(k): float(v) for k, v in raw["term_weights"].items()}
    elif isinstance(raw.get("terms"), list):
        cfg.term_weights = {str(t): 1.0 for t in raw["terms"]}
    for key in (
        "journal_domains", "news_domains", "redirect_domains", "floor",
        "threshold", "doi_bonus", "llm_enabled", "llm_autokeep", "llm_model",
        "profile", "collection_name", "max_items", "unread_only",
        "lookback_hours", "resolve_redirects", "keep_types",
    ):
        if key in raw and raw[key] is not None:
            setattr(cfg, key, raw[key])
    return cfg


# ─── Candidate record ────────────────────────────────────────────────


@dataclass
class Candidate:
    """One scored, classified article."""

    entry_id: str
    title: str
    url: str
    origin_title: str
    domain: str
    published_ms: int | None
    doi: str | None
    score: float
    matched_terms: list[str]
    item_type: str
    summary: str
    decision: str = ""        # "score" | "llm" | "heuristic" | "*-drop"
    llm_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "title": self.title,
            "url": self.url,
            "origin_title": self.origin_title,
            "domain": self.domain,
            "published_ms": self.published_ms,
            "doi": self.doi,
            "score": round(self.score, 3),
            "matched_terms": list(self.matched_terms),
            "item_type": self.item_type,
            "decision": self.decision,
            "llm_reason": self.llm_reason,
        }


# ─── Stage 1: harvest ────────────────────────────────────────────────


def all_subscriptions_stream_id(user_id: str) -> str:
    """The Feedly virtual stream containing every subscribed feed."""
    return f"user/{user_id}/category/global.all"


def resolve_user_id(client: Any, fallback: str = "") -> str:
    """Return the user id, preferring an explicit fallback (from the
    token store) and otherwise calling ``get_profile``."""
    if fallback:
        return fallback
    profile = client.get_profile()
    uid = getattr(profile, "id", None)
    if not uid and isinstance(profile, dict):
        uid = profile.get("id")
    return str(uid or "")


def harvest(
    client: Any,
    *,
    user_id: str = "",
    config: InboxConfig | None = None,
    now: float | None = None,
) -> list[Any]:
    """Pull recent entries from the all-subscriptions stream.

    Returns raw ``Entry`` objects (Feedly's order), bounded by
    ``config.lookback_hours`` and ``config.max_items``.
    """
    cfg = config or InboxConfig()
    uid = resolve_user_id(client, user_id)
    if not uid:
        raise ValueError(
            "could not resolve Feedly user id (set user_id in token.json "
            "or ensure get_profile works)."
        )
    now_ms = int((now if now is not None else time.time()) * 1000)
    newer_than = now_ms - cfg.lookback_ms
    stream_id = all_subscriptions_stream_id(uid)
    return list(
        client.stream_contents(
            stream_id,
            unread_only=cfg.unread_only,
            newer_than=newer_than,
            max_items=cfg.max_items,
        )
    )


# ─── Stage 2: score + classify + filter ──────────────────────────────


def _black_is_racial(text: str) -> bool:
    """True if 'black' appears in a race-plausible context (i.e. at
    least one occurrence is NOT a guarded '<black> <noun>' phrase)."""
    for m in re.finditer(r"\bblack\b(?:\s+([a-z]+))?", text):
        nxt = (m.group(1) or "").lower()
        if nxt not in BLACK_GUARD_NOUNS:
            return True
    # Either 'black' never appeared, or every occurrence was a guarded
    # '<black> <noun>' phrase → not racial.
    return False


def _term_hits(text: str, term: str) -> bool:
    t = term.strip().lower()
    if not t:
        return False
    if t == "black":
        return _black_is_racial(text)
    if " " in t or "-" in t:
        return t in text
    return re.search(rf"\b{re.escape(t)}\b", text) is not None


def score_text(text: str, terms: Mapping[str, float] | Iterable[str]) -> tuple[float, list[str]]:
    """Weighted relevance score for ``text``.

    ``terms`` may be a ``{term: weight}`` mapping or a plain iterable of
    terms (each then weight 1.0). Multi-word / hyphenated terms match as
    substrings; single tokens match on word boundaries (so "race" does
    not match "embrace"); "black" uses the ambiguity guard.
    """
    weights: Mapping[str, float]
    if isinstance(terms, Mapping):
        weights = terms
    else:
        weights = {t: 1.0 for t in terms}
    # Match case-insensitively. The internal pipeline pre-lowercases via
    # _text_of(), but score_text is also a public entrypoint and must not
    # silently mis-score mixed-case input.
    text_l = text.lower()
    matched: list[str] = [term for term in weights if _term_hits(text_l, term)]
    # Drop a prefix-style term (one ending in "-", e.g. "afro-") when a
    # more specific matched term subsumes it (e.g. "afro-american"), so the
    # two don't double-count. A bare prefix with no specific partner still
    # scores (e.g. "afro-latino" → "afro-").
    deduped = [
        term for term in matched
        if not (
            term.endswith("-")
            and any(other != term and other.startswith(term) for other in matched)
        )
    ]
    score = sum(float(weights[term]) for term in deduped)
    return score, deduped


def is_junk_title(title: str) -> bool:
    """True for journal front-matter / non-article cruft titles."""
    return bool(JUNK_TITLE_RE.match(title or ""))


def entry_url(entry: Any) -> str:
    """Best canonical URL for an entry."""
    for attr in ("canonical", "alternate"):
        links = _get(entry, attr)
        if isinstance(links, Iterable) and not isinstance(links, (str, bytes)):
            for link in links:
                href = _get(link, "href")
                if href:
                    return str(href)
    origin = _get(entry, "origin")
    href = _get(origin, "html_url") if origin is not None else None
    return str(href or "")


def extract_doi(entry: Any, url: str = "") -> str | None:
    """Find a DOI in the entry URL, canonical links, or text."""
    haystacks = [url, entry_url(entry)]
    for attr in ("canonical", "alternate"):
        links = _get(entry, attr)
        if isinstance(links, Iterable) and not isinstance(links, (str, bytes)):
            for link in links:
                href = _get(link, "href")
                if href:
                    haystacks.append(str(href))
    for h in haystacks:
        if not h:
            continue
        m = DOI_RE.search(h)
        if m:
            return m.group(0)
    return None


def domain_of(url: str) -> str:
    if not url:
        return ""
    try:
        net = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return net[4:] if net.startswith("www.") else net


def _suffix_match(domain: str, candidates: Iterable[str]) -> bool:
    return any(domain == c or domain.endswith("." + c) for c in candidates)


def classify(domain: str, doi: str | None, config: InboxConfig) -> str:
    """Map an article to a Zotero item type."""
    if doi or _suffix_match(domain, config.journal_domains):
        return "journalArticle"
    if domain.endswith(ACADEMIC_TLD_SUFFIXES):
        return "journalArticle"
    if _suffix_match(domain, config.news_domains):
        return "newspaperArticle"
    return "webpage"


def build_candidates(
    entries: Iterable[Any],
    config: InboxConfig | None = None,
) -> list[Candidate]:
    """Score, classify, and floor-filter raw entries into Candidates,
    sorted by descending score then recency.

    Drops: junk titles, anything below ``config.floor``, and item types
    not in ``config.keep_types``. The final keep/drop decision (incl.
    LLM) happens in :func:`select`.
    """
    cfg = config or InboxConfig()
    out: list[Candidate] = []
    for entry in entries:
        title = str(_get(entry, "title") or "(untitled)")
        if is_junk_title(title):
            continue
        text = _text_of(entry)
        score, matched = score_text(text, cfg.term_weights)
        url = entry_url(entry)
        doi = extract_doi(entry, url)
        if doi:
            score += cfg.doi_bonus
        if score < cfg.floor:
            continue
        domain = domain_of(url)
        item_type = classify(domain, doi, cfg)
        if cfg.keep_types and item_type not in cfg.keep_types:
            continue
        origin = _get(entry, "origin")
        out.append(
            Candidate(
                entry_id=str(_get(entry, "id") or ""),
                title=title,
                url=url,
                origin_title=str((_get(origin, "title") if origin else "") or ""),
                domain=domain,
                published_ms=_get(entry, "published") or _get(entry, "crawled"),
                doi=doi,
                score=score,
                matched_terms=matched,
                item_type=item_type,
                summary=_summary_of(entry),
            )
        )
    out.sort(key=lambda c: (c.score, c.published_ms or 0), reverse=True)
    return out


# ─── Stage 3: redirect resolution ────────────────────────────────────


def _default_redirect_fetcher(url: str) -> str | None:
    """Follow redirects and return the final URL (best-effort)."""
    try:
        import httpx
        resp = httpx.get(url, follow_redirects=True, timeout=15.0)
        return str(resp.url)
    except Exception:  # noqa: BLE001
        return None


def resolve_redirects(
    candidates: list[Candidate],
    config: InboxConfig | None = None,
    *,
    fetcher: Any = None,
) -> list[Candidate]:
    """For candidates on aggregator/redirect domains, resolve to the
    real publisher URL and re-classify. Mutates + returns the list.
    No-op when ``config.resolve_redirects`` is False."""
    cfg = config or InboxConfig()
    if not cfg.resolve_redirects:
        return candidates
    fetch = fetcher or _default_redirect_fetcher
    for c in candidates:
        if not _suffix_match(c.domain, cfg.redirect_domains):
            continue
        final = None
        try:
            final = fetch(c.url)
        except Exception:  # noqa: BLE001
            final = None
        if final and final != c.url:
            c.url = final
            c.domain = domain_of(final)
            if not c.doi:
                c.doi = extract_doi({"canonical": [{"href": final}]}, final)
            c.item_type = classify(c.domain, c.doi, cfg)
    return candidates


# ─── Stage 4: select (LLM borderline judge) ──────────────────────────


def _resolve_openai_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if key:
        return key
    fp = os.environ.get("OPENAI_API_KEY_FILE", "").strip()
    if fp:
        p = Path(fp).expanduser()
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
    return ""


def _default_llm_caller(model: str, system: str, user: str, key: str) -> str:
    from openai import OpenAI
    client = OpenAI(api_key=key)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0,
        response_format={"type": "json_object"},
    )
    return resp.choices[0].message.content or ""


def llm_judge(
    candidate: Candidate,
    profile: str,
    *,
    model: str,
    key: str = "",
    caller: Any = None,
) -> tuple[bool, float, str] | None:
    """Ask an LLM whether ``candidate`` is relevant to ``profile``.

    Returns ``(relevant, confidence, reason)`` or ``None`` if the call
    couldn't be made/parsed (caller should fall back to the heuristic).
    """
    system = (
        f"You screen articles for {profile}. Decide whether an article is "
        "relevant to that research program. Be inclusive of scholarly and "
        "serious-journalism items on those topics; exclude off-topic science, "
        "product news, sports, and listings. Reply ONLY with compact JSON: "
        '{"relevant": true|false, "confidence": 0.0-1.0, "reason": "<=12 words"}.'
    )
    user = (
        f"Title: {candidate.title}\n"
        f"Source: {candidate.origin_title} ({candidate.domain})\n"
        f"Type: {candidate.item_type}\n"
        f"Summary: {candidate.summary[:600]}"
    )
    try:
        raw = (caller or _default_llm_caller)(model, system, user, key)
    except Exception:  # noqa: BLE001 — degrade to heuristic
        return None
    try:
        data = json.loads(_strip_code_fences(raw))
        return (
            bool(data.get("relevant")),
            float(data.get("confidence", 0.0) or 0.0),
            str(data.get("reason", "") or "")[:120],
        )
    except Exception:  # noqa: BLE001
        return None


def select(
    candidates: list[Candidate],
    config: InboxConfig | None = None,
    *,
    llm_key: str | None = None,
    llm_caller: Any = None,
) -> tuple[list[Candidate], list[Candidate], dict[str, Any]]:
    """Final keep/drop. Returns ``(kept, dropped, stats)``.

    - score >= ``llm_autokeep`` → keep (decision="score").
    - otherwise, if the LLM layer is active → judge; keep on "relevant".
    - otherwise → keep iff score >= ``threshold`` (decision="heuristic").
    """
    cfg = config or InboxConfig()
    key = llm_key if llm_key is not None else _resolve_openai_key()
    active = bool(cfg.llm_enabled and (llm_caller is not None or key))
    kept: list[Candidate] = []
    dropped: list[Candidate] = []
    stats = {"active": active, "llm_calls": 0, "llm_kept": 0, "llm_dropped": 0}

    for c in candidates:
        if c.score >= cfg.llm_autokeep:
            c.decision = "score"
            kept.append(c)
            continue
        if active:
            verdict = llm_judge(
                c, cfg.profile, model=cfg.llm_model, key=key, caller=llm_caller
            )
            stats["llm_calls"] += 1
            if verdict is None:  # undecided → heuristic fallback
                if c.score >= cfg.threshold:
                    c.decision = "heuristic"
                    kept.append(c)
                else:
                    c.decision = "heuristic-drop"
                    dropped.append(c)
            elif verdict[0]:
                c.decision = "llm"
                c.llm_reason = verdict[2]
                kept.append(c)
                stats["llm_kept"] += 1
            else:
                c.decision = "llm-drop"
                c.llm_reason = verdict[2]
                dropped.append(c)
                stats["llm_dropped"] += 1
        else:
            if c.score >= cfg.threshold:
                c.decision = "heuristic"
                kept.append(c)
            else:
                c.decision = "heuristic-drop"
                dropped.append(c)
    return kept, dropped, stats


# ─── helpers ─────────────────────────────────────────────────────────


def _get(obj: Any, attr: str) -> Any:
    """Attribute-or-key access that works on pydantic models and dicts."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(attr)
    return getattr(obj, attr, None)


def _text_of(entry: Any) -> str:
    """Concatenate the searchable text of an entry, lowercased."""
    parts: list[str] = []
    title = _get(entry, "title")
    if title:
        parts.append(str(title))
    for attr in ("summary", "content"):
        block = _get(entry, attr)
        content = _get(block, "content") if block is not None else None
        if content:
            parts.append(_strip_html(str(content)))
    keywords = _get(entry, "keywords")
    if isinstance(keywords, Iterable) and not isinstance(keywords, (str, bytes)):
        parts.extend(str(k) for k in keywords)
    origin = _get(entry, "origin")
    otitle = _get(origin, "title") if origin is not None else None
    if otitle:
        parts.append(str(otitle))
    return " ".join(parts).lower()


_TAG_RE = re.compile(r"<[^>]+>")
_FENCE_RE = re.compile(r"^```(?:\w+)?\s*|\s*```\s*$", re.MULTILINE)


def _strip_html(s: str) -> str:
    return _TAG_RE.sub(" ", s)


def _strip_code_fences(text: str) -> str:
    return _FENCE_RE.sub("", text).strip()


def _summary_of(entry: Any) -> str:
    block = _get(entry, "summary") or _get(entry, "content")
    content = _get(block, "content") if block is not None else None
    if not content:
        return ""
    return _strip_html(str(content)).strip()[:1000]


# Back-compat: a plain list of terms for simple external callers.
DEFAULT_TERMS: list[str] = list(DEFAULT_TERM_WEIGHTS)
