import pytest

from backend.core.flip_points import flip_point_for_criterion, find_flip_points
from backend.core.scoring import calculate_scores
from backend.models.schemas import Criterion, Decision


def directional_decision():
    return Decision(
        options=["A", "B"],
        criteria=[
            Criterion(name="x", direction="higher_is_better"),
            Criterion(name="y", direction="higher_is_better"),
        ],
        values={
            "A": {"x": 10.0, "y": 2.0},
            "B": {"x": 5.0, "y": 10.0},
        },
        weights={"x": 2.0, "y": 4.0},
    )


def winners_after_weight_change(decision, criterion, new_weight):
    new_weights = dict(decision.weights)
    new_weights[criterion] = new_weight
    changed = Decision(
        options=decision.options,
        criteria=decision.criteria,
        values=decision.values,
        weights=new_weights,
    )
    scores = calculate_scores(changed)
    best = max(score.total for score in scores)
    return {
        score.option
        for score in scores
        if score.total == pytest.approx(best, rel=1e-9)
    }


def test_increasing_weight_finds_nearest_boundary_and_recomputed_tie():
    decision = directional_decision()
    point = flip_point_for_criterion(decision, "x")

    # The fixed y weighted scores are A=4*(2/10)=0.8 and B=4*(10/10)=4.
    # The x normalized-score difference is 1 - 1/2, so x*=(4-0.8)/(1-1/2)=6.4.
    assert point.direction == "increase"
    assert point.current_weight == pytest.approx(2.0)
    assert point.new_weight == pytest.approx(6.4, abs=1e-6)
    assert point.change == pytest.approx(4.4, abs=1e-6)
    assert set(point.old_winners) == {"B"}
    assert set(point.new_winners) == {"A", "B"}
    assert winners_after_weight_change(decision, "x", point.new_weight) == {"A", "B"}


def test_decreasing_weight_finds_nearest_boundary():
    decision = directional_decision()
    point = flip_point_for_criterion(decision, "y")

    # Holding x at 2 gives other sums A=2 and B=1; y norms are 1/5 and 1.
    # y*=(1-2)/(1/5-1)=1.25.
    assert point.direction == "decrease"
    assert point.current_weight == pytest.approx(4.0)
    assert point.new_weight == pytest.approx(1.25, abs=1e-6)
    assert point.change == pytest.approx(-2.75, abs=1e-6)
    assert set(point.old_winners) == {"B"}
    assert set(point.new_winners) == {"A", "B"}
    assert winners_after_weight_change(decision, "y", point.new_weight) == {"A", "B"}


def test_no_possible_winner_change_returns_none_fields():
    decision = Decision(
        options=["A", "B"],
        criteria=[
            Criterion(name="shared"),
            Criterion(name="quality"),
        ],
        values={
            "A": {"shared": 3.0, "quality": 10.0},
            "B": {"shared": 3.0, "quality": 5.0},
        },
        weights={"shared": 2.0, "quality": 5.0},
    )
    point = flip_point_for_criterion(decision, "shared")

    assert point.direction == "none"
    assert point.current_weight == pytest.approx(2.0)
    assert point.new_weight is None
    assert point.change is None
    assert point.old_winners == ["A"]
    assert point.new_winners == point.old_winners


def test_flip_boundary_at_weight_zero_is_included():
    decision = Decision(
        options=["A", "B"],
        criteria=[Criterion(name="x"), Criterion(name="shared")],
        values={
            "A": {"x": 10.0, "shared": 4.0},
            "B": {"x": 5.0, "shared": 4.0},
        },
        weights={"x": 2.0, "shared": 4.0},
    )
    point = flip_point_for_criterion(decision, "x")

    assert point.direction == "decrease"
    assert point.new_weight == pytest.approx(0.0, abs=1e-6)
    assert point.change == pytest.approx(-2.0, abs=1e-6)
    assert set(point.new_winners) == {"A", "B"}
    assert winners_after_weight_change(decision, "x", point.new_weight) == {"A", "B"}


def test_flip_boundary_at_weight_ten_is_included():
    decision = Decision(
        options=["A", "B"],
        criteria=[Criterion(name="x"), Criterion(name="y")],
        values={
            "A": {"x": 10.0, "y": 9.5},
            "B": {"x": 9.5, "y": 10.0},
        },
        weights={"x": 2.0, "y": 10.0},
    )
    point = flip_point_for_criterion(decision, "x")

    # The y score gap is 10*(1 - 0.95)=0.5; the x norm gap is 0.05.
    assert point.direction == "increase"
    assert point.new_weight == pytest.approx(10.0, abs=1e-6)
    assert point.change == pytest.approx(8.0, abs=1e-6)
    assert set(point.new_winners) == {"A", "B"}
    assert winners_after_weight_change(decision, "x", point.new_weight) == {"A", "B"}


def test_find_flip_points_preserves_criterion_order_and_reports_ties():
    decision = directional_decision()
    points = find_flip_points(decision)

    assert [point.criterion for point in points] == ["x", "y"]
    assert all(len(point.new_winners) > 1 for point in points)


def test_single_criterion_distinct_alternatives_no_zero_division():
    decision = Decision(
        options=["A", "B", "C"],
        criteria=[Criterion(name="score", direction="higher_is_better")],
        values={"A": {"score": 10.0}, "B": {"score": 7.0}, "C": {"score": 4.0}},
        weights={"score": 5.0},
    )
    points = find_flip_points(decision)
    assert len(points) == 1
    point = points[0]
    assert point.criterion == "score"
    assert point.direction == "none"
    assert point.new_weight is None
    assert point.change is None
    assert point.old_winners == ["A"]
    assert point.new_winners == ["A"]


def test_single_criterion_tied_alternatives_no_zero_division():
    decision = Decision(
        options=["A", "B"],
        criteria=[Criterion(name="price", direction="lower_is_better")],
        values={"A": {"price": 100.0}, "B": {"price": 100.0}},
        weights={"price": 4.0},
    )
    points = find_flip_points(decision)
    assert len(points) == 1
    point = points[0]
    assert point.direction == "none"
    assert point.new_weight is None
    assert point.old_winners == ["A", "B"]
    assert point.new_winners == ["A", "B"]


def test_zero_remaining_weight_multi_criterion_no_zero_division():
    decision = Decision(
        options=["A", "B"],
        criteria=[
            Criterion(name="primary", direction="higher_is_better"),
            Criterion(name="unused", direction="higher_is_better"),
        ],
        values={
            "A": {"primary": 10.0, "unused": 2.0},
            "B": {"primary": 5.0, "unused": 10.0},
        },
        weights={"primary": 4.0, "unused": 0.0},
    )
    points = find_flip_points(decision)
    assert len(points) == 2
    # Varying 'primary' cannot set it to 0 because 'unused' weight is 0 (total weight would be 0).
    assert points[0].criterion == "primary"
    assert points[0].direction == "none"
    assert points[0].new_weight is None
    # Varying 'unused' keeps 'primary' at 4.0 (> 0), so a valid flip boundary exists.
    assert points[1].criterion == "unused"
    assert points[1].direction == "increase"
    assert points[1].new_weight == pytest.approx(2.5, abs=1e-6)


def test_totals_at_weight_rejects_zero_total_weight():
    from backend.core.flip_points import _normalize_scores, _totals_at_weight
    from backend.models.schemas import DecisionValidationError

    decision = Decision(
        options=["A", "B"],
        criteria=[Criterion(name="score")],
        values={"A": {"score": 10.0}, "B": {"score": 5.0}},
        weights={"score": 3.0},
    )
    normalized = _normalize_scores(decision)
    with pytest.raises(DecisionValidationError):
        _totals_at_weight(decision, normalized, 0.0, "score")
