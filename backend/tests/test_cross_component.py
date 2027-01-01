import pytest

from backend.core.flip_points import find_flip_points
from backend.core.scoring import calculate_scores, detect_ties, rank_options
from backend.models.schemas import Criterion, Decision, find_problems, validate


def test_decision_scoring_ranking_ties_and_flip_points_end_to_end():
    decision = Decision(
        options=["A", "B"],
        criteria=[
            Criterion(name="performance", direction="higher_is_better"),
            Criterion(name="battery", direction="higher_is_better"),
        ],
        values={
            "A": {"performance": 10.0, "battery": 2.0},
            "B": {"performance": 5.0, "battery": 10.0},
        },
        weights={"performance": 2.0, "battery": 4.0},
    )

    assert find_problems(decision) == []
    validate(decision)

    scores = calculate_scores(decision)
    by_option = {score.option: score for score in scores}
    assert by_option["A"].normalized == pytest.approx(
        {"performance": 1.0, "battery": 0.2}
    )
    assert by_option["B"].normalized == pytest.approx(
        {"performance": 0.5, "battery": 1.0}
    )
    assert by_option["A"].total == pytest.approx(140.0 / 3.0)
    assert by_option["B"].total == pytest.approx(250.0 / 3.0)

    ranked = rank_options(decision)
    assert [(score.option, score.rank) for score in ranked] == [("B", 1), ("A", 2)]
    assert detect_ties(ranked) == []

    points = find_flip_points(decision)
    assert [point.criterion for point in points] == ["performance", "battery"]
    performance_flip, battery_flip = points
    assert performance_flip.direction == "increase"
    assert performance_flip.new_weight == pytest.approx(6.4, abs=1e-6)
    assert set(performance_flip.new_winners) == {"A", "B"}
    assert battery_flip.direction == "decrease"
    assert battery_flip.new_weight == pytest.approx(1.25, abs=1e-6)
    assert set(battery_flip.new_winners) == {"A", "B"}
