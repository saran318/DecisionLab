"""DecisionLab — Module 1 Shared Data Model.

Pydantic v2 models and validation for the scoring engine.

Public contract (importable from ``backend.models.schemas``):
- Direction, DEFAULT_WEIGHT_RANGE
- Criterion, Decision, OptionScore, FlipPoint
- DecisionValidationError, find_problems, validate
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


Direction = Literal["higher_is_better", "lower_is_better"]

DEFAULT_WEIGHT_RANGE = (0.0, 10.0)


class Criterion(BaseModel):
    """A named criterion with a direction of optimisation."""

    name: str = Field(..., min_length=1)
    direction: Direction = "higher_is_better"

    @field_validator("name")
    @classmethod
    def _name_nonempty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("criterion name must be non-empty")
        return v


class Decision(BaseModel):
    """A decision with options, criteria, values and weights."""

    options: list[str]
    criteria: list[Criterion]
    values: dict[str, dict[str, float]]
    weights: dict[str, float]

    @model_validator(mode="after")
    def _options_at_least_one_no_dups(self) -> "Decision":
        opts = self.options
        if len(opts) < 1:
            raise ValueError("at least one option is required")
        if len(opts) != len(set(opts)):
            raise ValueError("duplicate options are not allowed")
        if any(not o.strip() for o in opts):
            raise ValueError("options must be non-empty strings")
        return self

    @model_validator(mode="after")
    def _criteria_at_least_one_no_dups(self) -> "Decision":
        crits = self.criteria
        if len(crits) < 1:
            raise ValueError("at least one criterion is required")
        names = [c.name for c in crits]
        if len(names) != len(set(names)):
            raise ValueError("duplicate criterion names are not allowed")
        return self

    @model_validator(mode="after")
    def _values_keys_match_options(self) -> "Decision":
        """Option names in ``values`` must exactly match the ``options`` list."""
        opt_set = set(self.options)
        val_set = set(self.values.keys())
        if val_set != opt_set:
            raise ValueError(
                f"values keys {val_set} must exactly match options {opt_set}"
            )
        return self

    @model_validator(mode="after")
    def _weights_match_criteria_and_range(self) -> "Decision":
        """Weight keys must exactly match criterion names; each in [0.0, 10.0]; at least one > 0."""
        crit_names = {c.name for c in self.criteria}
        weight_keys = set(self.weights.keys())
        if weight_keys != crit_names:
            raise ValueError(
                f"weight keys {weight_keys} must exactly match criterion names {crit_names}"
            )
        for wname, wval in self.weights.items():
            if not (0.0 <= float(wval) <= 10.0):
                raise ValueError(f"weight '{wname}' = {wval} must be in [0.0, 10.0]")
        if all(float(wval) == 0.0 for wval in self.weights.values()):
            raise ValueError("at least one weight must be > 0")
        return self

    @model_validator(mode="after")
    def _values_all_values_positive(self) -> "Decision":
        """Every value in every option's row must be > 0."""
        for opt_name, row in self.values.items():
            for crit_name, val in row.items():
                if not (float(val) > 0):
                    raise ValueError(
                        f"value for option '{opt_name}', criterion '{crit_name}' = {val} must be > 0"
                    )
        return self

    @model_validator(mode="after")
    def _criterion_names_match_values_rows(self) -> "Decision":
        """Each values-row's keys must exactly match the criterion names."""
        crit_names = {c.name for c in self.criteria}
        for opt_name, row in self.values.items():
            if set(row.keys()) != crit_names:
                raise ValueError(
                    f"values for option '{opt_name}' keys {set(row.keys())} must match criterion names {crit_names}"
                )
        return self


class DecisionValidationError(ValueError):
    """Raised when a ``Decision`` fails validation."""

    pass


class OptionScore(BaseModel):
    """One option's scored result."""

    option: str
    normalized: dict[str, float]  # criterion -> normalized score (0..1)
    total: float  # total score, 0..100
    rank: int | None = None  # filled by ranking; default None


class FlipPoint(BaseModel):
    """A weight change that would flip the winner for one criterion."""

    criterion: str
    direction: Literal["increase", "decrease", "none"]
    current_weight: float
    new_weight: float | None  # None => no possible change
    change: float | None  # None => no possible change; signed
    old_winners: list[str]  # winner(s) at current weights; len>1 => tie
    new_winners: list[str]  # winner(s) after change; len>1 => tie


def find_problems(decision: Decision) -> list[str]:
    """Return *all* human-readable validation problems.

    Empty list means the decision is fully valid. Never raises.

    Checks (all are REQUIRED):
    - options: at least 1; no duplicates; all non-empty; equal to sorted(values keys)
    - criteria: at least 1; no duplicate names; names equal to each values-row's keys
    - every criterion value > 0  (rejects 0 and negatives)
    - weights: keys exactly equal to criterion names; each weight in [0.0, 10.0]; at least one > 0
    - no inconsistent / missing / extra entries anywhere
    """
    problems: list[str] = []

    # --- options checks ---
    if len(decision.options) < 1:
        problems.append("at least one option is required")
    else:
        # no duplicates
        if len(decision.options) != len(set(decision.options)):
            problems.append("duplicate options found")
        # non-empty strings
        if any(not o.strip() for o in decision.options):
            problems.append("options must be non-empty strings")
        # values keys must exactly match options
        val_keys = set(decision.values.keys())
        opt_set = set(decision.options)
        if val_keys != opt_set:
            problems.append(
                f"values keys {val_keys} must exactly match options {opt_set}"
            )

    # --- criteria checks ---
    if len(decision.criteria) < 1:
        problems.append("at least one criterion is required")
    else:
        # no duplicate names
        crit_names = [c.name for c in decision.criteria]
        if len(crit_names) != len(set(crit_names)):
            problems.append("duplicate criterion names found")
        # each values-row's keys must match criterion names
        for opt_name, row in decision.values.items():
            if set(row.keys()) != set(crit_names):
                problems.append(
                    f"values for option '{opt_name}' keys {set(row.keys())} must match criterion names {set(crit_names)}"
                )

    # --- values > 0 checks ---
    for opt_name, row in decision.values.items():
        for crit_name, val in row.items():
            if not (float(val) > 0):
                problems.append(
                    f"value for option '{opt_name}', criterion '{crit_name}' = {val} must be > 0"
                )

    # --- weights checks ---
    weight_keys = set(decision.weights.keys())
    crit_names = {c.name for c in decision.criteria}
    if weight_keys != crit_names:
        problems.append(
            f"weight keys {weight_keys} must exactly match criterion names {crit_names}"
        )
    for wname, wval in decision.weights.items():
        if not (0.0 <= float(wval) <= 10.0):
            problems.append(
                f"weight '{wname}' = {wval} must be in [0.0, 10.0]"
            )
    if all(float(wval) == 0.0 for wval in decision.weights.values()):
        problems.append("at least one weight must be > 0")

    return problems


def validate(decision: Decision) -> None:
    """Raise ``DecisionValidationError`` with *all* problems joined, if any.

    No-op if the decision is fully valid. Calls ``find_problems`` as the
    single source of truth; gathers *every* problem rather than stopping at the first.
    """
    problems = find_problems(decision)
    if problems:
        raise DecisionValidationError("; ".join(problems))