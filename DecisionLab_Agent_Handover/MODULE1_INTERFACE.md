# DecisionLab — Module 1 Scoring Engine: Shared Interface Contract

**Status:** Binding contract for Module 1 parallel implementation.
**Owner:** Parent/Orchestrator agent (Claude). All four child agents implement against this file.
**Read before coding:** `PROJECT.md`, `ARCHITECTURE.md`, `MODULES.md`, `DEVELOPMENT_PLAN.md`, then this contract.

---

## 1. Module boundary

Module 1 is the **scoring engine**: data models + validation, scoring mathematics, and flip-point
calculation. It must be ready to be consumed by Module 2 (MCP Server and Tools).

**In scope:** `backend/models/schemas.py`, `backend/core/scoring.py`, `backend/core/flip_points.py`, `backend/tests/`.
**Out of scope (do NOT create):** MCP server/client, harness, model adapter, CLI, frontend,
database, logging/storage modules. Do not add files outside the four paths listed below unless you
first ask the orchestrator.

---

## 2. Package layout and file ownership

| Path | Owner | Purpose |
|---|---|---|
| `backend/__init__.py` | orchestrator (exists) | package marker |
| `backend/models/__init__.py` | orchestrator (exists) | package marker |
| `backend/models/schemas.py` | **Pi** | Pydantic models, validation, shared output models |
| `backend/core/__init__.py` | orchestrator (exists) | package marker |
| `backend/core/scoring.py` | **Cline** | normalization, weighted totals, ranking, tie detection |
| `backend/core/flip_points.py` | **Hermes** | flip-point calculation (imports `scoring.py`) |
| `backend/tests/__init__.py` | orchestrator (exists) | package marker |
| `backend/tests/test_schemas.py` | **Copilot** | validation tests |
| `backend/tests/test_scoring.py` | **Copilot** | scoring/ranking/tie tests |
| `backend/tests/test_flip_points.py` | **Copilot** | flip-point tests |
| `backend/tests/test_cross_component.py` | **Copilot** | decision → scores → flip-points end-to-end tests |

**Ownership rules:**
- You own only your file(s). Do not edit any file you do not own.
- Depend on other modules only through the public names below (absolute imports: `from backend.models.schemas import ...`).
- If a required name is missing in a dependency, do NOT implement a workaround in your file —
  stop and report the missing name to the orchestrator.

---

## 3. Shared data model — `backend/models/schemas.py` (Pi)

All of the following are **public contract**. Other modules import them from here.

```python
from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, Field

Direction = Literal["higher_is_better", "lower_is_better"]

DEFAULT_WEIGHT_RANGE = (0.0, 10.0)   # inclusive

class Criterion(BaseModel):
    name: str = Field(..., min_length=1)
    direction: Direction = "higher_is_better"

class Decision(BaseModel):
    options: list[str]                       # distinct option names
    criteria: list[Criterion]                # distinct criterion names
    values: dict[str, dict[str, float]]      # option -> {criterion -> value}
    weights: dict[str, float]                # criterion -> weight (0..10 inclusive)

class DecisionValidationError(ValueError):
    """Raised when a Decision fails validation."""

class OptionScore(BaseModel):
    option: str
    normalized: dict[str, float]             # criterion -> normalized score (0..1)
    total: float                             # total score, 0..100
    rank: int | None = None                  # set by ranking/binding use

class FlipPoint(BaseModel):
    criterion: str
    direction: Literal["increase", "decrease", "none"]
    current_weight: float
    new_weight: float | None                    # None => no possible change
    change: float | None                        # None => no possible change; signed
    old_winners: list[str]                      # winner(s) at current weights; len>1 => tie
    new_winners: list[str]                      # winner(s) after change; len>1 => tie

def find_problems(decision: Decision) -> list[str]:
    """Return a list of human-readable validation problems.
    Empty list means the decision is fully valid. Never raises.

    Checks (all are REQUIRED):
    - options: at least 1; no duplicates; all non-empty; equal to sorted(values keys)
    - criteria: at least 1; no duplicate names; names equal to each values-row's keys
    - every criterion value > 0  (rejects 0 and negatives)
    - weights: keys exactly equal to criterion names; each weight in [0.0, 10.0]; at least one > 0
    - no inconsistent / missing / extra entries anywhere
    """

def validate(decision: Decision) -> None:
    """Raise DecisionValidationError with ALL problems joined, if any. No-op if valid."""
```

**Implementation notes for Pi:**
- `find_problems` is the single source of truth for validation; `validate` calls it and raises.
- Use pydantic validators where natural, but ensure `find_problems` still runs on constructed models
  (validators can pre-reject blatant type errors; `find_problems` covers consistency rules).
- Do not silently repair or invent data. Missing value => problem, not a default.
- `OptionScore.rank` is filled by scoring/ranking; default `None`.

---

## 4. Scoring core — `backend/core/scoring.py` (Cline)

```python
from backend.models.schemas import Decision, OptionScore, DecisionValidationError

def normalize_higher_better(value: float, highest: float) -> float:
    """return value / highest   (highest > 0; result in (0,1])"""

def normalize_lower_better(value: float, lowest: float) -> float:
    """return lowest / value    (value > 0; result in (0,1])"""

def normalized_scores(decision: Decision) -> dict[str, dict[str, float]]:
    """Return {option: {criterion: normalized}} per the documented formulas.
    For each criterion: HIB uses max across options as its `highest`;
    LIB uses min across options as its `lowest`.
    Must call validate() first and raise DecisionValidationError if invalid."""

def calculate_scores(decision: Decision) -> list[OptionScore]:
    """Return one OptionScore per option (unsorted).
    OptionScore.normalized = normalized_scores row.
    total = 100 * sum(weight * normalized) / sum(weights)
    Must call validate() first and raise DecisionValidationError if invalid."""

def rank_options(decision: Decision) -> list[OptionScore]:
    """Return all options sorted by total DESCENDING (stable; equal totals keep
    relative input order). Fill OptionScore.rank with 1-based rank (equal totals
    share rank, next rank is skipped — standard competition ranking)."""

def detect_ties(scores: list[OptionScore], *, rel_tol: float = 1e-9) -> list[list[str]]:
    """Return groups of option names whose totals are equal within `rel_tol`
    relative equality (math.isclose). Each returned group has >= 2 options.
    Unknown/unsorted input is fine: compare totals only."""
```

**Formulas (non-negotiable):**
- HIB normalized = value / highest value of that criterion
- LIB normalized = lowest value / value
- total = `100 × sum(weight × normalized) / sum(weights)`
- weights sum > 0 guaranteed by validation.

**Constraints:** plain Python + `math`, no numpy; type hints on all public functions;
usable `docstring` per function; imports only `backend.models.schemas` + stdlib; never calls an LLM.

**Edge cases to handle:** single option; single criterion; value == highest/lowest (normalized == 1);
very different magnitudes (6 decimal relative tolerance); value slightly differing; equal totals.

---

## 5. Flip points — `backend/core/flip_points.py` (Hermes)

```python
from backend.models.schemas import Decision, FlipPoint

def flip_point_for_criterion(decision: Decision, criterion: str) -> FlipPoint:
    """Smallest change to ONE criterion's weight (others fixed) that produces a
    different winner. Must call validate() first; raises DecisionValidationError if invalid."""

def find_flip_points(decision: Decision) -> list[FlipPoint]:
    """One FlipPoint per criterion in decision.criteria order."""
```

**Semantics to implement and DOCUMENT in the module docstring:**
- For criterion c with current weight `w_c`, holding all other weights fixed, consider moving `w_c`
  within `[0, 10]`. The total of option i is `T_i(w) = 100*(S_i_other + w*n_i_c)/(W_other + w)`
  where `S_i_other` is the weighted sum of normalized scores for the fixed criteria and
  `W_other` is the sum of the fixed weights.
- A flip boundary between options A and B occurs where `T_A == T_B`:
  `w* = (S_B_other - S_A_other) / (n_A_c - n_B_c)` when `n_A_c != n_B_c`. Restrict to `w* in [0,10]`.
- **The winner at any w is the set of options with max total** (tie when two or more achieve that max).
- The flip point for criterion c is the boundary w* (in `[0,10]`, `w* != w_c`) closest to `w_c`
  at which the **set of winners differs** from the current set of winners.
- `change = w* - w_c` (signed positive = increase, negative = decrease).
- If no boundary within `[0,10]` (or none changes the winner set), return a FlipPoint with
  `direction="none"`, `new_weight=None`, `change=None`, `new_winners == old_winners`.
- Report ties exactly: if the new winner set has >1 option, put ALL into `new_winners`.
- Handle boundary conditions: current state already a tie; a boundary AT `w_c` (change would be 0
  — exclude `w* == w_c`); upper/lower clamp at 10 / 0.

**Documentation requirement:** module docstring must state the mathematical method + derivation.

---

## 6. Test suite — `backend/tests/` (Copilot)

- Compute expected values by hand from the formulas above (`100 × Σ(w·n)/Σw`, HIB/LIB rules).
- Use `pytest` + `pytest.approx`. No test may call `pydantic.model_dump` just to iterate the
  implementation — expected answers must be independently derived.
- Coverage required (from the module brief):
  - higher-is-better criteria; lower-is-better criteria
  - different weights; zero weights (with at least one positive weight); all weights equal
  - missing values; invalid values (0, negatives, blanks); missing criterion; extra criterion; duplicate options
  - minimal (no positive weight) rejection
  - equal scores / ties (exact and near-equal)
  - flip points: winner changes, tie results, no possible change, boundary at 0/10
  - single-option and single-criterion boundary cases
  - end-to-end: Decision → `calculate_scores` → `rank_options` → `find_flip_points`
- `pytest.approx` tolerances: use `rel=1e-6` unless asserting near-boundary flip weights where `abs=1e-6`.

---

## 7. Integration sequence (orchestrator)

1. **Wave A (parallel):** Pi → `schemas.py`; Cline → `scoring.py`; Hermes → `flip_points.py`.
2. **Review:** Hermes independently reviews `scoring.py` for math correctness (reports to orchestrator).
3. **Wave B (after Wave A lands):** Copilot → tests, then RUNS `pytest` in repo root and reports real output.
4. **Integration:** orchestrator runs the full suite, resolves signature/import mismatches,
   verifies results, writes the completion report.

Environment: Python 3.10+ (3.13 available), `pydantic>=2.0`, `pytest>=7.0` (see `requirements.txt`).
Run tests from the repo root: `python -m pytest`.
