import pytest

from backend.core.scoring import (
    calculate_scores,
    detect_ties,
    normalize_higher_better,
    normalize_lower_better,
    normalized_scores,
    rank_options,
)
from backend.models.schemas import Criterion, Decision, OptionScore


def mixed_decision(weights=None):
    return Decision(
        options=["A", "B", "C"],
        criteria=[
            Criterion(name="performance", direction="higher_is_better"),
            Criterion(name="price", direction="lower_is_better"),
        ],
        values={
            "A": {"performance": 10.0, "price": 2.0},
            "B": {"performance": 5.0, "price": 1.0},
            "C": {"performance": 2.0, "price": 4.0},
        },
        weights=weights or {"performance": 2.0, "price": 1.0},
    )


def scores_by_option(decision):
    return {score.option: score for score in calculate_scores(decision)}


def test_normalization_formulas():
    assert normalize_higher_better(5.0, 10.0) == pytest.approx(0.5)
    assert normalize_lower_better(4.0, 2.0) == pytest.approx(0.5)


def test_higher_and_lower_criteria_with_different_weights():
    decision = mixed_decision()
    normalized = normalized_scores(decision)
    assert normalized["A"] == pytest.approx({"performance": 1.0, "price": 0.5})
    assert normalized["B"] == pytest.approx({"performance": 0.5, "price": 1.0})
    assert normalized["C"] == pytest.approx({"performance": 0.2, "price": 0.25})

    scores = scores_by_option(decision)
    assert scores["A"].total == pytest.approx(250.0 / 3.0)
    assert scores["B"].total == pytest.approx(200.0 / 3.0)
    assert scores["C"].total == pytest.approx(65.0 / 3.0)


def test_zero_weight_is_allowed_alongside_a_positive_weight():
    decision = mixed_decision({"performance": 2.0, "price": 0.0})
    scores = scores_by_option(decision)
    assert [scores[name].total for name in ["A", "B", "C"]] == pytest.approx(
        [100.0, 50.0, 20.0]
    )


def test_equal_weights_produce_hand_calculated_scores():
    decision = mixed_decision({"performance": 1.0, "price": 1.0})
    scores = scores_by_option(decision)
    assert [scores[name].total for name in ["A", "B", "C"]] == pytest.approx(
        [75.0, 75.0, 22.5]
    )


def test_single_criterion_at_weight_ten():
    decision = Decision(
        options=["A", "B", "C"],
        criteria=[Criterion(name="quality")],
        values={
            "A": {"quality": 3.0},
            "B": {"quality": 6.0},
            "C": {"quality": 2.0},
        },
        weights={"quality": 10.0},
    )
    scores = scores_by_option(decision)
    assert [scores[name].total for name in ["A", "B", "C"]] == pytest.approx(
        [50.0, 100.0, 100.0 / 3.0]
    )


def test_single_option_has_normalized_scores_and_total_of_one_hundred():
    decision = Decision(
        options=["Only"],
        criteria=[
            Criterion(name="quality"),
            Criterion(name="price", direction="lower_is_better"),
        ],
        values={"Only": {"quality": 8.0, "price": 4.0}},
        weights={"quality": 3.0, "price": 7.0},
    )
    score = calculate_scores(decision)[0]
    assert score.option == "Only"
    assert score.normalized == pytest.approx({"quality": 1.0, "price": 1.0})
    assert score.total == pytest.approx(100.0)
    assert [(item.option, item.rank) for item in rank_options(decision)] == [
        ("Only", 1)
    ]


def test_all_values_equal_give_equal_scores_and_one_tie_group():
    decision = Decision(
        options=["A", "B", "C"],
        criteria=[Criterion(name="quality"), Criterion(name="price")],
        values={
            "A": {"quality": 5.0, "price": 7.0},
            "B": {"quality": 5.0, "price": 7.0},
            "C": {"quality": 5.0, "price": 7.0},
        },
        weights={"quality": 4.0, "price": 6.0},
    )
    assert [score.total for score in calculate_scores(decision)] == pytest.approx(
        [100.0, 100.0, 100.0]
    )
    assert detect_ties(calculate_scores(decision)) == [["A", "B", "C"]]


def test_exact_ties_share_rank_and_next_rank_is_skipped_stably():
    decision = mixed_decision({"performance": 1.0, "price": 1.0})
    ranked = rank_options(decision)
    assert [(score.option, score.rank) for score in ranked] == [
        ("A", 1),
        ("B", 1),
        ("C", 3),
    ]
    assert detect_ties(ranked) == [["A", "B"]]


def test_near_equal_totals_within_tolerance_are_detected_as_ties():
    scores = [
        OptionScore(option="A", normalized={}, total=100.0),
        OptionScore(option="B", normalized={}, total=99.99999995),
        OptionScore(option="C", normalized={}, total=99.99999),
    ]
    assert detect_ties(scores) == [["A", "B"]]


def test_detect_ties_handles_unsorted_input_and_custom_tolerance():
    scores = [
        OptionScore(option="lower", normalized={}, total=20.0),
        OptionScore(option="near", normalized={}, total=50.0 - 0.01),
        OptionScore(option="top", normalized={}, total=50.0),
    ]
    assert detect_ties(scores, rel_tol=1e-3) == [["top", "near"]]
