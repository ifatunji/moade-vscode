"""Conservative, provider-neutral title matching."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .text import normalize_title, strip_markup

RejectReason = Callable[[str, str], str | None]


def title_tokens(text: str | None) -> set[str]:
    return {word for word in normalize_title(text).split() if len(word) >= 3}


def token_containment(query: str, candidate: str) -> float:
    """Return the fraction of query tokens present in a candidate title."""
    query_tokens = title_tokens(query)
    if not query_tokens:
        return 0.0
    return len(query_tokens & title_tokens(candidate)) / len(query_tokens)


def sequence_ratio(query: str, candidate: str) -> float:
    """Return title similarity in ``0.0..1.0``; a missing title never matches."""
    left = normalize_title(query)
    right = normalize_title(candidate)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def match_thresholds(query: str) -> tuple[float, float]:
    """Return minimum sequence and containment scores for a title."""
    return (0.90, 0.80) if len(title_tokens(query)) < 6 else (0.85, 0.70)


@dataclass(frozen=True)
class MatchDecision:
    accept: bool
    score: float
    containment: float
    reason: str
    min_sequence: float

    @property
    def min_j(self) -> float:
        """Compatibility alias for the former project-local field name."""
        return self.min_sequence


def decide_title_match(
    query: str,
    candidate: str,
    *,
    reject_reason: RejectReason | None = None,
) -> MatchDecision:
    """Decide whether two titles match, with an optional domain veto."""
    clean_query = strip_markup(query)
    clean_candidate = strip_markup(candidate)
    score = sequence_ratio(clean_query, clean_candidate)
    containment = token_containment(clean_query, clean_candidate)
    min_sequence, min_containment = match_thresholds(clean_query)

    reason = reject_reason(clean_query, clean_candidate) if reject_reason else None
    if reason:
        return MatchDecision(False, score, containment, reason, min_sequence)
    if score >= 0.92 or (
        score >= min_sequence and containment >= min_containment
    ):
        return MatchDecision(True, score, containment, "ok", min_sequence)
    if containment >= 0.85 and score >= min_sequence - 0.05:
        return MatchDecision(
            True,
            score,
            containment,
            "ok_high_containment",
            min_sequence,
        )
    return MatchDecision(False, score, containment, "below_thresholds", min_sequence)


def _candidate_title(candidate: Mapping[str, Any], title_key: str) -> str:
    raw = candidate.get(title_key)
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return str(raw[0]) if raw else ""
    return str(raw or "")


def pick_best_match(
    query: str,
    candidates: Sequence[Mapping[str, Any]],
    *,
    title_key: str = "title",
    reject_reason: RejectReason | None = None,
) -> tuple[Mapping[str, Any] | None, MatchDecision]:
    """Return the strongest acceptable candidate and its decision."""
    best_item: Mapping[str, Any] | None = None
    best_accepted: MatchDecision | None = None
    clean_query = strip_markup(query)
    best_observed = MatchDecision(
        False,
        0.0,
        0.0,
        "no_candidates",
        match_thresholds(clean_query)[0],
    )
    for candidate in candidates:
        decision = decide_title_match(
            query,
            _candidate_title(candidate, title_key),
            reject_reason=reject_reason,
        )
        if (decision.score, decision.containment) > (
            best_observed.score,
            best_observed.containment,
        ):
            best_observed = decision
        if decision.accept and (
            best_accepted is None
            or (decision.score, decision.containment)
            > (best_accepted.score, best_accepted.containment)
        ):
            best_item = candidate
            best_accepted = decision
    return (
        (best_item, best_accepted)
        if best_accepted is not None
        else (None, best_observed)
    )
