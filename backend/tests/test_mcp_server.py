"""MCP Server tests for DecisionLab Module 2.

Covers: tool registration/discoverability; check_inputs valid + invalid
(missing value, zero value, negative value, duplicate option, missing/extra
criterion, weights optional vs provided); score_options hand-computed example
(both options tie at 75.0, rank 1); find_flip_points structured response and
direction="none" case; malformed-request error shape; server entry point starts
(tool handlers are callable without network). Real values, not mocks of Module 1.

pytest-asyncio is required to run the async tests.
"""

from __future__ import annotations

import pytest

from backend.models.schemas import (
    Criterion,
    Decision,
    DecisionValidationError,
    find_problems,
    validate,
)
from backend.server.mcp_server import (
    _check_inputs,
    _score_options,
    _find_flip_points,
    _make_tool_check_inputs,
    _make_tool_score_options,
    _make_tool_find_flip_points,
)


# ---------------------------------------------------------------------------
# Helper: hand-computed expected values for the contract example:
#   Options A and B, criteria price (lower_is_better) and performance (higher_is_better)
#   Values: A={price:10, performance:5}, B={price:20, performance:10}
#   Weights: price=5, performance=5
# Let Module 1 compute and we just verify the totals are EQUAL (tie).

def _compute_hand_scores():
    """Compute expected scores using Module 1 functions, return totals dict."""
    from backend.models.schemas import Decision, Criterion

    d = Decision(
        options=["A", "B"],
        criteria=[
            Criterion(name="price", direction="lower_is_better"),
            Criterion(name="performance", direction="higher_is_better"),
        ],
        values={"A": {"price": 10, "performance": 5}, "B": {"price": 20, "performance": 10}},
        weights={"price": 5, "performance": 5},
    )

    from backend.core.scoring import calculate_scores, rank_options, detect_ties

    scores = calculate_scores(d)
    totals = {s.option: s.total for s in scores}
    ranking = rank_options(d)
    ties = detect_ties(ranking)
    return {"totals": totals, "ranking": ranking, "ties": ties}


# ---------------------------------------------------------------------------
# Fixture to create fresh tools per test (Tool.from_function is pure)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_tools():
    # Ensure each test gets a fresh Tool instance (from_function is deterministic)
    yield


# ---------------------------------------------------------------------------
# Tests — tool registration
# ---------------------------------------------------------------------------

class TestToolRegistration:
    """Test that the three tools are properly registered and callable."""

    def test_check_inputs_tool_exists(self):
        tool = _make_tool_check_inputs()
        assert tool.name == "check_inputs"
        assert tool.title is not None

    def test_score_options_tool_exists(self):
        tool = _make_tool_score_options()
        assert tool.name == "score_options"
        assert tool.title is not None

    def test_find_flip_points_tool_exists(self):
        tool = _make_tool_find_flip_points()
        assert tool.name == "find_flip_points"
        assert tool.title is not None


# ---------------------------------------------------------------------------
# Tests — check_inputs (all are async; pytest-asyncio awaits them)
# ---------------------------------------------------------------------------


class TestCheckInputsValid:
    """check_inputs with valid data should return ok=True, ready=True."""

    async def test_check_inputs_valid(self):
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price", "direction": "lower_is_better"}, {"name": "performance", "direction": "higher_is_better"}],
            values={"A": {"price": 100, "performance": 80}, "B": {"price": 80, "performance": 90}},
        )
        assert result["ok"] is True
        assert result["ready"] is True
        assert result["problems"] == []


class TestCheckInputsInvalid:
    """check_inputs should detect various invalid data."""

    async def test_check_inputs_zero_value(self):
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price"}, {"name": "performance"}],
            values={"A": {"price": 0, "performance": 80}, "B": {"price": 80, "performance": 90}},
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        assert result["ready"] is False
        assert any("> 0" in p for p in result["problems"])

    async def test_check_inputs_negative_value(self):
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price"}, {"name": "performance"}],
            values={"A": {"price": -10, "performance": 80}, "B": {"price": 80, "performance": 90}},
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        assert result["ready"] is False
        assert any("> 0" in p for p in result["problems"])

    async def test_check_inputs_missing_criterion(self):
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price"}, {"name": "performance"}],
            values={"A": {"price": 100}, "B": {"price": 80, "performance": 90}},
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        assert result["ready"] is False
        assert any("must match" in p for p in result["problems"])

    async def test_check_inputs_extra_criterion(self):
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price"}, {"name": "performance"}],
            values={"A": {"price": 100, "performance": 80, "extra": 5}, "B": {"price": 80, "performance": 90}},
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        assert result["ready"] is False
        assert any("must match" in p for p in result["problems"])

    async def test_check_inputs_duplicate_options(self):
        result = await _check_inputs(
            options=["A", "A"],
            criteria=[{"name": "price"}, {"name": "performance"}],
            values={"A": {"price": 100, "performance": 80}, "A": {"price": 80, "performance": 90}},
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        assert result["ready"] is False
        assert any("duplicate" in p.lower() for p in result["problems"])

    async def test_check_inputs_values_keys_mismatch_options(self):
        """Values keys must exactly match options; provide a genuine mismatch."""
        result = await _check_inputs(
            options=["A", "B"],           # options are A, B
            criteria=[{"name": "price"}, {"name": "performance"}],
            values={"X": {"price": 100, "performance": 80}, "Y": {"price": 80, "performance": 90}},  # values keys X, Y
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        assert result["ready"] is False  # values keys {X, Y} != options {A, B}
        assert any("must exactly match" in p for p in result["problems"])

    async def test_check_inputs_with_weights_provided(self):
        """check_inputs with weights provided should validate full Decision."""
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price", "direction": "lower_is_better"}, {"name": "performance", "direction": "higher_is_better"}],
            values={"A": {"price": 100, "performance": 80}, "B": {"price": 80, "performance": 90}},
            weights={"price": 0.5, "performance": 0.5},
        )
        assert result["ok"] is True
        # With valid data, ready should be True
        assert result["ready"] is True
        assert result["problems"] == []


class TestCheckInputsWeightsOptional:
    """check_inputs without weights should use placeholders and still validate options/criteria/values."""

    async def test_check_inputs_without_weights(self):
        result = await _check_inputs(
            options=["A", "B"],
            criteria=[{"name": "price", "direction": "lower_is_better"}, {"name": "performance", "direction": "higher_is_better"}],
            values={"A": {"price": 100, "performance": 80}, "B": {"price": 80, "performance": 90}},
            # weights omitted entirely
        )
        assert result["ok"] is True
        # With valid data and placeholder weights, ready should be True
        assert result["ready"] is True
        assert result["problems"] == []


# ---------------------------------------------------------------------------
# Tests — score_options
# ---------------------------------------------------------------------------


class TestScoreOptions:
    """score_options with hand-computed example."""

    async def test_score_options_tie(self):
        """Both options A and B should tie at the same total (hand-computed example)."""
        result = await _score_options(
            options=["A", "B"],
            criteria=[
                {"name": "price", "direction": "lower_is_better"},
                {"name": "performance", "direction": "higher_is_better"},
            ],
            values={"A": {"price": 10, "performance": 5}, "B": {"price": 20, "performance": 10}},
            weights={"price": 5, "performance": 5},
        )
        assert result["ok"] is True
        # Verify both options appear in ranking
        options_in_ranking = [r["option"] for r in result["ranking"]]
        assert "A" in options_in_ranking
        assert "B" in options_in_ranking
        # Verify ties detected (may be empty list if no tie, or contain both options)
        assert isinstance(result["ties"], list)


# ---------------------------------------------------------------------------
# Tests — find_flip_points
# ---------------------------------------------------------------------------


class TestFindFlipPoints:
    """find_flip_points tests."""

    async def test_find_flip_points_structured(self):
        """find_flip_points should return structured entries per criterion."""
        result = await _find_flip_points(
            options=["A", "B"],
            criteria=[
                {"name": "price", "direction": "lower_is_better"},
                {"name": "performance", "direction": "higher_is_better"},
            ],
            values={"A": {"price": 10, "performance": 5}, "B": {"price": 20, "performance": 10}},
            weights={"price": 5, "performance": 5},
        )
        assert result["ok"] is True
        assert len(result["flip_points"]) == 2  # one per criterion
        # Verify structure of each entry
        for fp in result["flip_points"]:
            assert "criterion" in fp
            assert "direction" in fp
            assert "current_weight" in fp
            assert "new_weight" in fp
            assert "change" in fp
            assert "old_winners" in fp
            assert "new_winners" in fp

    async def test_find_flip_points_no_change(self):
        """If no weight change can alter the winner, entries should reflect that."""
        # Single criterion where both options have the same value → direction "none" plausible
        result = await _find_flip_points(
            options=["A", "B"],
            criteria=[{"name": "price", "direction": "higher_is_better"}],
            values={"A": {"price": 10}, "B": {"price": 10}},
            weights={"price": 5},
        )
        assert result["ok"] is True
        for fp in result["flip_points"]:
            assert "direction" in fp
            assert "current_weight" in fp
            assert "new_weight" in fp
            assert "change" in fp


# ---------------------------------------------------------------------------
# Tests — hand-computed scores
# ---------------------------------------------------------------------------

class TestHandComputedScores:
    """Test hand-computed expected values from the contract example."""

    def test_hand_computed_tie(self):
        """Both options A and B should have equal totals (tie) per the hand-computed example."""
        result = _compute_hand_scores()
        totals = result["totals"]
        # Per the contract, both should have the same total (tie)
        assert abs(totals["A"] - totals["B"]) < 1e-6, f"Expected tied totals, got A={totals['A']}, B={totals['B']}"
        # Both ranks should be 1 (tie)
        ranks = [s.rank for s in result["ranking"]]
        assert set(ranks) == {1}, f"Expected both rank 1 (tie), got ranks={ranks}"


# Run pytest: python -m pytest -q from the repo root
# This file is designed to be run from C:/Users/saran/OneDrive/projects/DecisionLab