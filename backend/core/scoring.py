"""DecisionLab scoring engine.

Pure-Python decision scoring with no LLM involvement.

Public API
----------
normalize_higher_better(value, highest)
    value / highest  (result in (0, 1])
normalize_lower_better(value, lowest)
    lowest / value  (result in (0, 1])
normalized_scores(decision)
    {option: {criterion: normalized}} for all options/criteria
calculate_scores(decision)
    list[OptionScore] with weighted totals (unsorted)
rank_options(decision)
    list[OptionScore] sorted DESC by total, standard competition ranking
detect_ties(scores, *, rel_tol=1e-9)
    groups of option names with near-equal totals

Formulas (non-negotiable)
-------------------------
HIB normalized   = value / highest value of that criterion
LIB normalized   = lowest value / value
total            = 100 * sum(weight * normalized) / sum(weights)
"""

from __future__ import annotations

import math

from backend.models.schemas import Decision, OptionScore, DecisionValidationError, validate


def normalize_higher_better(value: float, highest: float) -> float:
    """Return value / highest (highest > 0; result in (0, 1])."""
    if highest <= 0:
        raise ValueError("highest must be greater than zero")
    if value <= 0:
        raise ValueError("value must be greater than zero")
    return value / highest


def normalize_lower_better(value: float, lowest: float) -> float:
    """Return lowest / value (value > 0; result in (0, 1])."""
    if value <= 0:
        raise ValueError("value must be greater than zero")
    if lowest <= 0:
        raise ValueError("lowest must be greater than zero")
    return lowest / value


def normalized_scores(decision: Decision) -> dict[str, dict[str, float]]:
    """Return {option: {criterion: normalized}} per the documented formulas.

    For each criterion: HIB uses max across options as its `highest`;
    LIB uses min across options as its `lowest`.
    Calls validate() first and raises DecisionValidationError if invalid.
    """
    validate(decision)

    result: dict[str, dict[str, float]] = {}
    for criterion in decision.criteria:
        name = criterion.name
        col = [decision.values[opt][name] for opt in decision.options]
        if criterion.direction == "higher_is_better":
            highest = max(col)
            normed = {
                opt: normalize_higher_better(decision.values[opt][name], highest)
                for opt in decision.options
            }
        else:
            lowest = min(col)
            normed = {
                opt: normalize_lower_better(decision.values[opt][name], lowest)
                for opt in decision.options
            }
        for opt in decision.options:
            result.setdefault(opt, {})[name] = normed[opt]
    return result


def calculate_scores(decision: Decision) -> list[OptionScore]:
    """Return one OptionScore per option (unsorted).

    OptionScore.normalized = normalized_scores row.
    total = 100 * sum(weight * normalized) / sum(weights).
    Calls validate() first and raises DecisionValidationError if invalid.
    """
    validate(decision)

    norm = normalized_scores(decision)
    sum_weights = sum(decision.weights[c.name] for c in decision.criteria)

    scores: list[OptionScore] = []
    for opt in decision.options:
        weighted_sum = sum(
            decision.weights[c.name] * norm[opt][c.name]
            for c in decision.criteria
        )
        total = 100.0 * weighted_sum / sum_weights
        scores.append(OptionScore(option=opt, normalized=norm[opt], total=total))
    return scores


def rank_options(decision: Decision) -> list[OptionScore]:
    """Return all options sorted by total DESCENDING (stable; equal totals keep
    relative input order). Fill OptionScore.rank with 1-based rank (equal totals
    share rank, next rank is skipped — standard competition ranking).
    """
    scores = calculate_scores(decision)
    ordered = sorted(scores, key=lambda s: s.total, reverse=True)

    prev_total: float | None = None
    prev_rank = 0
    for i, score in enumerate(ordered, start=1):
        if prev_total is not None and math.isclose(score.total, prev_total, rel_tol=1e-9):
            score.rank = prev_rank
        else:
            score.rank = i
            prev_rank = i
        prev_total = score.total

    return ordered


def detect_ties(scores: list[OptionScore], *, rel_tol: float = 1e-9) -> list[list[str]]:
    """Return groups of option names whose totals are equal within rel_tol
    relative equality (math.isclose). Each returned group has >= 2 options.
    Unknown/unsorted input is fine: compare totals only.
    """
    ordered = sorted(scores, key=lambda s: s.total, reverse=True)

    groups: list[list[str]] = []
    current_group: list[str] = []
    prev_total: float | None = None

    for score in ordered:
        if prev_total is not None and math.isclose(score.total, prev_total, rel_tol=rel_tol):
            current_group.append(score.option)
        else:
            if len(current_group) >= 2:
                groups.append(current_group)
            current_group = [score.option]
        prev_total = score.total

    if len(current_group) >= 2:
        groups.append(current_group)

    return groups