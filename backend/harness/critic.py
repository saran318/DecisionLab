"""Phase 1B — Deterministic, read-only advisory checks for the Decision Critic.

All checks are strictly advisory:
- Never mutate options, criteria, directions, values, weights, or approval state.
- Never block valid scoring or invent decision-quality / confidence / risk scores.
- Reuse ``backend.api_helpers.compute_weight_shares`` for exact percentage shares.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from backend.api_helpers import compute_weight_shares

CriticCategory = Literal[
    "contradictory_preference",
    "direction_mismatch",
    "overlooked_criterion",
    "redundant_criterion",
    "scale_ambiguity",
]


@dataclass(frozen=True)
class CriticFinding:
    category: CriticCategory
    message: str
    evidence: str
    question: str


_COST_LIKE_TOKENS = ("price", "cost", "fee", "tuition", "expense", "rent", "time", "difficulty", "latency")
_BENEFIT_LIKE_TOKENS = ("battery life", "performance", "placement", "quality", "reliability", "comfort")

# Known conceptual overlap groups used for advisory double-counting checks only.
# Users are always asked to clarify before any merge or removal.
_OVERLAP_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("expense/cost", ("price", "cost", "purchase cost", "fee", "expense")),
    ("delivery speed", ("development time", "delivery speed", "time to market", "build time")),
    ("battery", ("battery capacity", "battery life", "battery runtime")),
    ("learning curve", ("learning difficulty", "ease of learning", "learning curve")),
    ("ecosystem popularity", ("popularity", "community size", "ecosystem size")),
)


def _norm(text: str) -> str:
    return " ".join(str(text).strip().lower().split())


def check_duplicate_criteria(criteria: list[dict[str, str]]) -> list[CriticFinding]:
    """Detect exact duplicate criterion names (case/whitespace-insensitive)."""
    seen: dict[str, str] = {}
    findings: list[CriticFinding] = []
    for item in criteria:
        raw_name = str(item.get("name", "")).strip()
        if not raw_name:
            continue
        key = _norm(raw_name)
        if key in seen:
            findings.append(
                CriticFinding(
                    category="redundant_criterion",
                    message=f"Exact duplicate criterion detected: '{raw_name}'.",
                    evidence=f"Matches existing criterion '{seen[key]}'.",
                    question="Should the duplicate entry be removed?",
                )
            )
        else:
            seen[key] = raw_name
    return findings


def check_redundant_criteria(
    criteria: list[dict[str, str]],
    weights: dict[str, float] | None = None,
) -> list[CriticFinding]:
    """Flag potentially overlapping criteria and report combined effective share."""
    findings = check_duplicate_criteria(criteria)
    shares = compute_weight_shares(weights) if weights else {}
    names = [str(c.get("name", "")).strip() for c in criteria if str(c.get("name", "")).strip()]

    reported_pairs: set[tuple[str, str]] = set()
    for concept, tokens in _OVERLAP_GROUPS:
        matches: list[str] = []
        for name in names:
            n = _norm(name)
            if any(tok in n for tok in tokens):
                matches.append(name)
        if len(matches) < 2:
            continue
        # Only report distinct names (exact duplicates already caught above)
        unique_matches: list[str] = []
        seen_norm: set[str] = set()
        for m in matches:
            nm = _norm(m)
            if nm not in seen_norm:
                seen_norm.add(nm)
                unique_matches.append(m)
        if len(unique_matches) < 2:
            continue
        pair_key = tuple(sorted((_norm(unique_matches[0]), _norm(unique_matches[1]))))
        if pair_key in reported_pairs:
            continue
        reported_pairs.add(pair_key)

        combined_share = sum(float(shares.get(m, 0.0)) for m in unique_matches)
        evidence = (
            f"Combined effective weight share: {combined_share:.1f}%."
            if weights
            else "No weights assigned yet."
        )
        findings.append(
            CriticFinding(
                category="redundant_criterion",
                message=(
                    f"{' and '.join(unique_matches)} may overlap on {concept}, "
                    "which could double-count that factor."
                ),
                evidence=evidence,
                question="Are these measuring intentionally different things?",
            )
        )
    return findings


def check_direction_consistency(criteria: list[dict[str, str]]) -> list[CriticFinding]:
    """Flag likely direction inversions (advisory only, never blocks valid scoring)."""
    findings: list[CriticFinding] = []
    for item in criteria:
        name = str(item.get("name", "")).strip()
        direction = str(item.get("direction", "higher_is_better"))
        norm_name = _norm(name)
        if not name:
            continue
        if direction == "higher_is_better" and any(tok in norm_name for tok in _COST_LIKE_TOKENS):
            findings.append(
                CriticFinding(
                    category="direction_mismatch",
                    message=f"'{name}' is set to higher-is-better, which usually favors higher cost/time/difficulty.",
                    evidence=f"Current direction: {direction}.",
                    question=f"Is higher '{name}' intentional, or should it be lower-is-better?",
                )
            )
        elif direction == "lower_is_better" and any(tok in norm_name for tok in _BENEFIT_LIKE_TOKENS):
            findings.append(
                CriticFinding(
                    category="direction_mismatch",
                    message=f"'{name}' is set to lower-is-better, which usually favors weaker performance/benefit.",
                    evidence=f"Current direction: {direction}.",
                    question=f"Is lower '{name}' intentional, or should it be higher-is-better?",
                )
            )
    return findings


def check_priority_weight_consistency(
    stated_top_priorities: list[str],
    weights: dict[str, float] | None,
) -> list[CriticFinding]:
    """Compare user-stated top priorities against actual assigned weights and shares."""
    if not stated_top_priorities or not weights:
        return []
    shares = compute_weight_shares(weights)
    max_weight = max((float(v) for v in weights.values()), default=0.0)
    if max_weight <= 0.0:
        return []

    top_criteria = [k for k, v in weights.items() if float(v) == max_weight]
    findings: list[CriticFinding] = []
    for priority in stated_top_priorities:
        norm_p = _norm(priority)
        matched_key = next(
            (k for k in weights if _norm(k) == norm_p or norm_p in _norm(k) or _norm(k) in norm_p),
            None,
        )
        if matched_key is None:
            findings.append(
                CriticFinding(
                    category="overlooked_criterion",
                    message=f"You prioritized '{priority}', but it is not included in the current weights/criteria.",
                    evidence=f"Current weighted criteria: {', '.join(weights.keys())}.",
                    question=f"Would you like to add '{priority}' as a criterion?",
                )
            )
            continue
        p_weight = float(weights[matched_key])
        if p_weight < max_weight:
            leader = top_criteria[0]
            findings.append(
                CriticFinding(
                    category="contradictory_preference",
                    message=(
                        f"You mentioned '{priority}' is your highest priority, "
                        f"but '{leader}' currently has the largest weight."
                    ),
                    evidence=(
                        f"{matched_key}: {p_weight:g} ({shares.get(matched_key, 0.0):.1f}%) vs. "
                        f"{leader}: {float(weights[leader]):g} ({shares.get(leader, 0.0):.1f}%)."
                    ),
                    question="Is this trade-off intentional, or would you like to revise the weights?",
                )
            )
    return findings


def check_overlooked_required_criteria(
    required_criteria: list[str],
    existing_criteria: list[dict[str, str]],
) -> list[CriticFinding]:
    """Identify explicitly required considerations absent from current criteria."""
    existing_norm = [_norm(c.get("name", "")) for c in existing_criteria if c.get("name")]
    findings: list[CriticFinding] = []
    for req in required_criteria:
        norm_r = _norm(req)
        if not norm_r:
            continue
        if any(norm_r == e or norm_r in e or e in norm_r for e in existing_norm):
            continue
        findings.append(
            CriticFinding(
                category="overlooked_criterion",
                message=f"'{req}' was mentioned as important but is missing from your criteria.",
                evidence=f"Current criteria: {', '.join(str(c.get('name', '')) for c in existing_criteria) or 'none'}.",
                question=f"Would you like to add '{req}'?",
            )
        )
    return findings[:3]


def check_scale_consistency(
    options: list[str],
    criteria: list[dict[str, str]],
    values: dict[str, dict[str, Any]],
) -> list[CriticFinding]:
    """Flag extreme within-criterion numeric spreads (>100x) that may mix units."""
    findings: list[CriticFinding] = []
    for crit in criteria:
        cname = str(crit.get("name", "")).strip()
        if not cname:
            continue
        nums: list[float] = []
        for opt in options:
            raw = (values.get(opt) or {}).get(cname)
            if isinstance(raw, bool) or raw is None:
                continue
            try:
                val = float(raw)
                if val > 0:
                    nums.append(val)
            except (TypeError, ValueError):
                continue
        if len(nums) >= 2:
            lo, hi = min(nums), max(nums)
            if lo > 0 and (hi / lo) > 100.0:
                findings.append(
                    CriticFinding(
                        category="scale_ambiguity",
                        message=f"Values for '{cname}' span more than 100× ({lo:g} to {hi:g}), which may indicate mixed units or scales.",
                        evidence=f"Observed range: {lo:g}–{hi:g}.",
                        question=f"Are all options measured on the same unit and scale for '{cname}'?",
                    )
                )
    return findings


def review_decision_model(
    *,
    options: list[str],
    criteria: list[dict[str, str]],
    values: dict[str, dict[str, Any]],
    weights: dict[str, float] | None = None,
    stated_top_priorities: list[str] | None = None,
    required_criteria: list[str] | None = None,
) -> list[CriticFinding]:
    """Run all deterministic, read-only advisory checks on the current decision model."""
    findings: list[CriticFinding] = []
    findings.extend(check_priority_weight_consistency(stated_top_priorities or [], weights))
    findings.extend(check_overlooked_required_criteria(required_criteria or [], criteria))
    findings.extend(check_direction_consistency(criteria))
    findings.extend(check_redundant_criteria(criteria, weights))
    findings.extend(check_scale_consistency(options, criteria, values))
    return findings


def format_critic_notes(findings: list[CriticFinding]) -> str:
    """Format advisory findings concisely; returns a clear no-issue message when empty."""
    if not findings:
        return "No meaningful inconsistencies or overlaps were detected in the available decision model."
    lines: list[str] = []
    for item in findings:
        lines.append(f"- {item.message} ({item.evidence}) {item.question}")
    return "\n".join(lines)
