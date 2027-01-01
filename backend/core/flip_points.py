"""Flip-point calculation for DecisionLab Module 1.

This module computes flip points: the smallest change to a single criterion's weight
that produces a different winner in a weighted multi-criteria decision.

Mathematical derivation:
- For option i with normalized scores on each criterion, the total score at weight w_c
  for criterion c is T_i = 100 * sum(w_j * n_ij) / sum(w_j) over all criteria j.
- When varying only weight w_c within [0, 10], holding all other weights fixed, the total
  for option i becomes T_i(w) = 100 * (S_i_other + w * n_i_c) / (W_other + w), where:
  - n_i_c is the normalized score of option i on criterion c (value / max for HIB,
    min / value for LIB).
  - S_i_other is the weighted sum of normalized scores on all criteria EXCEPT c,
    using their current weights.
  - W_other is the sum of the weights on all criteria EXCEPT c.
- A flip boundary between options A and B occurs where T_A(w) = T_B(w), which simplifies
  by canceling the common denominator to:
      S_A_other + w * n_A_c = S_B_other + w * n_B_c
  yielding the boundary weight:
      w* = (S_B_other - S_A_other) / (n_A_c - n_B_c),
  provided n_A_c != n_B_c. The boundary is retained only when w* lies in [0, 10].
- The flip point for each criterion is the boundary w* in [0, 10] closest to the current
  weight w_c (excluding w* == w_c) at which the set of winning options (those achieving
  the max total) differs from the current winner set. If no such boundary exists, the
  FlipPoint reports direction="none" with new_weight=None and change=None.
"""


from backend.models.schemas import Decision, FlipPoint, DecisionValidationError, validate
import math


def _normalize_scores(decision: Decision) -> dict[str, dict[str, float]]:
    """Return {option: {criterion: normalized score}} per the documented formulas.

    Higher-is-better: normalized = value / max_across_options
    Lower-is-better:  normalized = min_across_options / value
    """
    normalized = {opt: {} for opt in decision.options}
    for crit in decision.criteria:
        crit_name = crit.name
        direction = crit.direction
        values_for_crit = [decision.values[on][crit_name] for on in decision.options]

        if direction == "higher_is_better":
            max_val = max(values_for_crit)
            for on in decision.options:
                normalized[on][crit_name] = decision.values[on][crit_name] / max_val
        else:  # lower_is_better
            min_val = min(values_for_crit)
            for on in decision.options:
                normalized[on][crit_name] = min_val / decision.values[on][crit_name]

    return normalized

def _current_winner_set(decision: Decision, normalized: dict[str, dict[str, float]]) -> list[str]:
    """Compute the current winner set (option(s) with max total) at the current weights."""
    weights = decision.weights
    totals: dict[str, float] = {}
    for opt_name in decision.options:
        weighted_sum = sum(
            weights[crit.name] * normalized[opt_name][crit.name]
            for crit in decision.criteria
        )
        totals[opt_name] = 100 * weighted_sum / sum(weights.values())

    max_total = max(totals.values())
    winners = [opt for opt in decision.options if math.isclose(totals[opt], max_total, rel_tol=1e-9)]
    return sorted(winners)

def _totals_at_weight(
    decision: Decision,
    normalized: dict[str, dict[str, float]],
    w_criterion: float,
    target_criterion: str,
) -> dict[str, float]:
    """Compute option totals when varying only the target criterion's weight to w_criterion.

    Returns {option: total} holding all other weights fixed.
    """
    weights = dict(decision.weights)  # copy
    weights[target_criterion] = w_criterion

    criterion_order = [c.name for c in decision.criteria]
    total_weights = sum(weights.values())
    if total_weights <= 0.0:
        raise DecisionValidationError("at least one weight must be > 0; total weight cannot be zero")
    totals: dict[str, float] = {}

    for opt_name in decision.options:
        weighted_sum = sum(
            weights[c_name] * normalized[opt_name][c_name]
            for c_name in criterion_order
        )
        totals[opt_name] = 100 * weighted_sum / total_weights

    return totals


def _find_boundaries_for_criterion(
    decision: Decision,
    normalized: dict[str, dict[str, float]],
    target_criterion: str,
    w_c: float,
) -> list[tuple[float, str, list[str]]]:
    """Find all flip boundaries w* in [0,10] (w* != w_c) that change the winner set.

    Returns list of (distance_to_wc, w_star, new_winners_sorted).
    """
    other_names = [c.name for c in decision.criteria if c.name != target_criterion]
    W_other = sum(decision.weights[name] for name in other_names)

    n_options = len(decision.options)
    candidates: list[tuple[float, float, list[str]]] = []  # (distance, w_star, new_winners)

    # Examine every pair of options for a flip boundary
    for i in range(n_options):
        for j in range(i + 1, n_options):
            opt_a = decision.options[i]
            opt_b = decision.options[j]

            n_a_c = normalized[opt_a][target_criterion]
            n_b_c = normalized[opt_b][target_criterion]

            if math.isclose(n_a_c, n_b_c, rel_tol=1e-12):
                # Totals change at the same rate; no boundary between this pair
                continue

            s_a_other = sum(
                decision.weights[c_name] * normalized[opt_a][c_name]
                for c_name in other_names
            )
            s_b_other = sum(
                decision.weights[c_name] * normalized[opt_b][c_name]
                for c_name in other_names
            )

            w_star = (s_b_other - s_a_other) / (n_a_c - n_b_c)

            # Boundary must be within the adjustable range [0, 10]
            if not (0 <= w_star <= 10):
                continue

            # Zero total weight (all weights == 0) is infeasible/undefined
            if W_other + w_star <= 0.0 or (
                math.isclose(W_other, 0.0, abs_tol=1e-12)
                and math.isclose(w_star, 0.0, abs_tol=1e-12)
            ):
                continue

            # Exclude the current weight itself
            if math.isclose(w_star, w_c, rel_tol=1e-12):
                continue

            # Compute winner set at w_star
            totals_at_w = _totals_at_weight(decision, normalized, w_star, target_criterion)
            max_total = max(totals_at_w.values())
            new_winners = sorted(
                [opt for opt in decision.options if math.isclose(totals_at_w[opt], max_total, rel_tol=1e-9)]
            )

            # Only include if the winner set actually differs from current
            current_winners = _current_winner_set(decision, normalized)
            if new_winners != current_winners:
                distance = abs(w_star - w_c)
                candidates.append((distance, w_star, new_winners))

    return candidates


def flip_point_for_criterion(decision: Decision, criterion: str) -> FlipPoint:
    """Smallest change to ONE criterion's weight (others fixed) that produces a
    different winner.

    Calls ``validate()`` first; raises ``DecisionValidationError`` if the decision
    is invalid.

    Returns a FlipPoint whose ``direction`` is "increase" if the flip boundary weight
    exceeds the current weight, "decrease" if it is below, or "none" if no flip is
    possible within [0, 10] (excluding the current weight).
    """
    validate(decision)
    if criterion not in decision.weights:
        raise DecisionValidationError(f"unknown criterion: {criterion!r}")

    normalized = _normalize_scores(decision)
    w_c = decision.weights[criterion]

    current_winners = _current_winner_set(decision, normalized)
    boundaries = _find_boundaries_for_criterion(decision, normalized, criterion, w_c)

    if boundaries:
        # Pick the boundary closest to the current weight
        boundaries.sort(key=lambda x: x[0])
        _, w_star, new_winners = boundaries[0]
        direction = "increase" if w_star > w_c else "decrease"
        change = w_star - w_c

        return FlipPoint(
            criterion=criterion,
            direction=direction,
            current_weight=w_c,
            new_weight=w_star,
            change=change,
            old_winners=current_winners,
            new_winners=new_winners,
        )
    else:
        # No boundary changes the winner set (excluding w* == w_c)
        return FlipPoint(
            criterion=criterion,
            direction="none",
            current_weight=w_c,
            new_weight=None,
            change=None,
            old_winners=current_winners,
            new_winners=current_winners,
        )


def find_flip_points(decision: Decision) -> list[FlipPoint]:
    """One FlipPoint per criterion in ``decision.criteria`` order.

    Calls ``validate()`` first; raises ``DecisionValidationError`` if the decision
    is invalid.
    """
    validate(decision)

    result: list[FlipPoint] = []
    for crit in decision.criteria:
        fp = flip_point_for_criterion(decision, crit.name)
        result.append(fp)

    return result