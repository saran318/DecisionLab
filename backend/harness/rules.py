"""M6 approval, policy, data-integrity, and response verification rules.

Verification is a deterministic heuristic:
1. Every rank-1 winner name must appear in the response, case-insensitively.
2. Decimal numbers between 1.0 and 100.0 must match a tool total within
   absolute tolerance 0.05 or relative tolerance 0.001.
3. A decimal at or below 10.0 is skipped when "weight" appears in its
   30-character surrounding window.

This module never executes tools or calculates scores.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ValidationError

from backend.harness.context import ConversationContext
from backend.models.schemas import Criterion, Decision, find_problems


ALLOWED_TOOLS = frozenset({"check_inputs", "score_options", "find_flip_points"})


class PolicyError(Exception):
    """Raised for invalid direct policy operations."""


BlockCode = Literal[
    "ok",
    "approval_required",
    "argument_mismatch",
    "invalid_arguments",
    "unknown_tool",
]


@dataclass
class RuleDecision:
    allowed: bool
    code: BlockCode = "ok"
    reason: str | None = None


@dataclass
class VerificationResult:
    matches: bool
    mismatches: list[str] = field(default_factory=list)


_DECIMAL_RE = re.compile(r"\d+\.\d+")


class RuleEngine:
    """Decide tool policy and verify model text against tool output."""

    def __init__(self, context: ConversationContext) -> None:
        self.context = context

    @staticmethod
    def _is_number(value: object) -> bool:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return math.isfinite(float(value))

    @staticmethod
    def _pydantic_message(exc: ValidationError) -> str:
        messages: list[str] = []
        for error in exc.errors():
            location = ".".join(
                str(part) for part in error.get("loc", ()) if part not in ("", None)
            )
            message = str(error.get("msg", "validation error"))
            messages.append(f"{location}: {message}" if location else message)
        return "; ".join(messages)

    def _parse_shape(
        self,
        arguments: object,
        *,
        require_weights: bool,
        tool_name: str,
    ) -> tuple[list[str], list[Criterion], dict[str, dict[str, float]], dict[str, float] | None]:
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")

        allowed_keys = {"options", "criteria", "values", "weights"}
        missing = {"options", "criteria", "values"} - set(arguments)
        if require_weights:
            if "weights" not in arguments:
                missing.add("weights")
        extra = set(arguments) - allowed_keys
        if missing or extra:
            parts: list[str] = []
            if missing:
                parts.append("missing keys: " + ", ".join(sorted(missing)))
            if extra:
                parts.append("extra keys: " + ", ".join(sorted(extra)))
            raise ValueError("; ".join(parts))

        options = arguments["options"]
        raw_criteria = arguments["criteria"]
        raw_values = arguments["values"]
        if not isinstance(options, list) or not all(
            isinstance(option, str) and bool(option.strip()) for option in options
        ):
            raise ValueError("options must be a list of non-empty strings")
        if not isinstance(raw_criteria, list) or not raw_criteria:
            raise ValueError("criteria must be a non-empty list")
        if not isinstance(raw_values, dict):
            raise ValueError("values must be an object")
        if len(options) != len(set(options)):
            raise ValueError("options must be distinct")

        criteria: list[Criterion] = []
        for raw in raw_criteria:
            if not isinstance(raw, dict) or "name" not in raw:
                raise ValueError("each criterion must be an object with a name")
            if set(raw) - {"name", "direction"}:
                raise ValueError("criterion contains an unknown key")
            name = raw["name"]
            direction = raw.get("direction", "higher_is_better")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("criterion name must be a non-empty string")
            if direction not in ("higher_is_better", "lower_is_better"):
                raise ValueError("criterion direction is invalid")
            try:
                criteria.append(Criterion(name=name, direction=direction))
            except (ValidationError, ValueError) as exc:
                raise ValueError(str(exc)) from exc
        criterion_names = [criterion.name for criterion in criteria]
        if len(criterion_names) != len(set(criterion_names)):
            raise ValueError("criterion names must be distinct")

        values: dict[str, dict[str, float]] = {}
        for option, raw_row in raw_values.items():
            if not isinstance(option, str) or not isinstance(raw_row, dict):
                raise ValueError("values must map option names to criterion objects")
            row: dict[str, float] = {}
            for criterion_name, raw_value in raw_row.items():
                if not isinstance(criterion_name, str):
                    raise ValueError("criterion names in values must be strings")
                if not self._is_number(raw_value):
                    raise ValueError("criterion values must be finite numbers")
                if float(raw_value) <= 0.0:
                    raise ValueError("criterion values must be greater than zero")
                row[criterion_name] = float(raw_value)
            values[option] = row

        weights: dict[str, float] | None = None
        if "weights" in arguments:
            raw_weights = arguments["weights"]
            if not isinstance(raw_weights, dict):
                raise ValueError("weights must be an object")
            weights = {}
            for criterion_name, raw_weight in raw_weights.items():
                if not isinstance(criterion_name, str):
                    raise ValueError("weight names must be strings")
                if not self._is_number(raw_weight):
                    raise ValueError("weights must be finite numbers")
                weights[criterion_name] = float(raw_weight)

        if tool_name == "check_inputs":
            try:
                probe_weights = weights
                if probe_weights is None:
                    probe_weights = {criterion.name: 1.0 for criterion in criteria}
                decision = Decision(
                    options=options,
                    criteria=criteria,
                    values=values,
                    weights=probe_weights,
                )
            except ValidationError as exc:
                raise ValueError(self._pydantic_message(exc)) from exc
            problems = find_problems(decision)
            if problems:
                raise ValueError("; ".join(problems))

        return options, criteria, values, weights

    def _validate_weights(
        self,
        weights: dict[str, float],
        criterion_names: list[str],
    ) -> str | None:
        if not isinstance(weights, dict):
            return "weights must be an object"
        if set(weights) != set(criterion_names):
            return "weight keys must exactly match criterion names"

        positive = False
        for weight in weights.values():
            if not self._is_number(weight):
                return "weights must be finite numeric values"
            numeric = float(weight)
            if numeric < 0.0 or numeric > 10.0:
                return "each weight must be in [0.0, 10.0]"
            if numeric > 0.0:
                positive = True
        if not positive:
            return "at least one weight must be greater than zero"
        return None

    def _weights_match(
        self,
        left: dict[str, float],
        right: dict[str, float],
    ) -> bool:
        if set(left) != set(right):
            return False
        return all(
            math.isclose(
                float(left[name]),
                float(right[name]),
                rel_tol=0.0,
                abs_tol=1e-9,
            )
            for name in left
        )

    def _data_matches(
        self,
        options: list[str],
        criteria: list[Criterion],
        values: dict[str, dict[str, float]],
    ) -> bool:
        state = self.context.decision
        if not state.options or not state.criteria or not state.values:
            return False
        if options != state.options:
            return False

        recorded_pairs = [
            (
                item.get("name"),
                item.get("direction", "higher_is_better"),
            )
            for item in state.criteria
        ]
        argument_pairs = [(item.name, item.direction) for item in criteria]
        if argument_pairs != recorded_pairs:
            return False

        if set(values) != set(state.values):
            return False
        for option, row in values.items():
            recorded_row = state.values.get(option)
            if not isinstance(recorded_row, dict) or set(row) != set(recorded_row):
                return False
            for criterion_name, value in row.items():
                recorded_value = recorded_row.get(criterion_name)
                if (
                    isinstance(recorded_value, bool)
                    or not isinstance(recorded_value, (int, float))
                ):
                    return False
                if not math.isclose(
                    float(value),
                    float(recorded_value),
                    rel_tol=1e-9,
                    abs_tol=0.0,
                ):
                    return False
        return True

    def check_tool_call(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> RuleDecision:
        """Validate a tool request and decide whether policy allows it."""
        if name not in ALLOWED_TOOLS:
            return RuleDecision(
                allowed=False,
                code="unknown_tool",
                reason=f"unknown tool: {name}",
            )

        require_weights = name in ("score_options", "find_flip_points")
        try:
            options, criteria, values, weights = self._parse_shape(
                arguments,
                require_weights=require_weights,
                tool_name=name,
            )
        except (ValueError, TypeError) as exc:
            return RuleDecision(
                allowed=False,
                code="invalid_arguments",
                reason=str(exc),
            )

        criterion_names = [criterion.name for criterion in criteria]
        if name == "check_inputs":
            if weights is not None:
                problem = self._validate_weights(weights, criterion_names)
                if problem is not None:
                    return RuleDecision(
                        allowed=False,
                        code="invalid_arguments",
                        reason=problem,
                    )
            return RuleDecision(allowed=True)

        if weights is None:
            return RuleDecision(
                allowed=False,
                code="invalid_arguments",
                reason="weights are required",
            )
        problem = self._validate_weights(weights, criterion_names)
        if problem is not None:
            return RuleDecision(
                allowed=False,
                code="invalid_arguments",
                reason=problem,
            )

        if not self._data_matches(options, criteria, values):
            return RuleDecision(
                allowed=False,
                code="argument_mismatch",
                reason="tool arguments do not match the recorded decision data",
            )

        approved = self.context.decision.approved_weights
        if approved is not None and self._weights_match(weights, approved):
            return RuleDecision(allowed=True)

        self.context.decision.proposed_weights = dict(weights)
        self.context.decision.approval_status = "proposed"
        self.context.decision.stage = "awaiting_approval"
        return RuleDecision(
            allowed=False,
            code="approval_required",
            reason="approval is required for these weights",
        )

    def record_approval(self, weights: dict[str, float]) -> None:
        """Set explicit approval through the trusted policy path."""
        state = self.context.decision
        if not isinstance(weights, dict):
            raise PolicyError("weights must be an object")

        criterion_names = [
            item.get("name")
            for item in state.criteria
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        if not criterion_names:
            raise PolicyError("cannot approve weights before recorded criteria exist")

        problem = self._validate_weights(weights, criterion_names)
        if problem is not None:
            raise PolicyError(problem)

        approved = {name: float(weights[name]) for name in criterion_names}
        state.proposed_weights = dict(approved)
        state.approved_weights = dict(approved)
        state.approval_status = "approved"
        state.stage = "approved"

    def invalidate_approval(self) -> None:
        """Invalidate approval after recorded decision data changes."""
        state = self.context.decision
        had_approval = (
            state.approved_weights is not None
            or state.proposed_weights is not None
            or state.approval_status in ("proposed", "approved", "stale")
        )
        state.approved_weights = None
        state.proposed_weights = None
        state.approval_status = "stale" if had_approval else "none"
        state.stage = "collecting"

    def verify_response(
        self,
        text: str,
        score_result: dict[str, Any] | None,
    ) -> VerificationResult:
        """Apply the documented winner-and-total verification heuristic."""
        if score_result is None or not score_result.get("ok"):
            return VerificationResult(matches=True, mismatches=[])

        ranking = score_result.get("ranking", [])
        if not isinstance(ranking, list):
            ranking = []

        winners: list[str] = []
        totals: dict[str, float] = {}
        for row in ranking:
            if not isinstance(row, dict):
                continue
            option = row.get("option")
            if not isinstance(option, str):
                continue
            if row.get("rank") == 1:
                winners.append(option)
            try:
                totals[option] = float(row["total"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue

        mismatches: list[str] = []
        folded_text = text.casefold()
        for winner in winners:
            if winner.casefold() not in folded_text:
                mismatches.append(f"winner '{winner}' is not mentioned")

        for match in _DECIMAL_RE.finditer(text):
            number_text = match.group(0)
            number = float(number_text)
            if not (1.0 < number <= 100.0):
                continue

            if number <= 10.0:
                left = max(0, match.start() - 30)
                right = min(len(text), match.end() + 30)
                if "weight" in text[left:right].casefold():
                    continue

            if not any(
                math.isclose(
                    number,
                    total,
                    rel_tol=1e-3,
                    abs_tol=0.05,
                )
                for total in totals.values()
            ):
                mismatches.append(
                    f"reported score {number_text} does not match tool totals"
                )

        return VerificationResult(
            matches=len(mismatches) == 0,
            mismatches=mismatches,
        )
