import pytest
from pydantic import ValidationError

from backend.models.schemas import (
    DEFAULT_WEIGHT_RANGE,
    Criterion,
    Decision,
    DecisionValidationError,
    find_problems,
    validate,
)


def unchecked_decision(*, options, criteria, values, weights):
    """Build a deliberately inconsistent model to exercise the validation API."""
    return Decision.model_construct(
        options=options,
        criteria=criteria,
        values=values,
        weights=weights,
    )


def valid_fields():
    return {
        "options": ["A", "B"],
        "criteria": [Criterion(name="quality")],
        "values": {"A": {"quality": 8.0}, "B": {"quality": 4.0}},
        "weights": {"quality": 5.0},
    }


def assert_invalid(decision):
    assert find_problems(decision)
    with pytest.raises(DecisionValidationError):
        validate(decision)


def test_public_defaults_and_valid_decision_construction_regression():
    assert DEFAULT_WEIGHT_RANGE == (0.0, 10.0)
    criterion = Criterion(name="quality")
    assert criterion.direction == "higher_is_better"

    decision = Decision(**valid_fields())
    assert decision.options == ["A", "B"]
    assert find_problems(decision) == []
    validate(decision)


def test_criterion_rejects_blank_name():
    with pytest.raises(ValidationError):
        Criterion(name="")
    with pytest.raises(ValidationError):
        Criterion(name="   ")


def test_empty_options_are_reported():
    fields = valid_fields()
    decision = unchecked_decision(
        options=[],
        criteria=fields["criteria"],
        values={},
        weights=fields["weights"],
    )
    assert_invalid(decision)


def test_empty_criteria_are_reported():
    decision = unchecked_decision(
        options=["A"],
        criteria=[],
        values={"A": {}},
        weights={},
    )
    assert_invalid(decision)


def test_duplicate_options_are_reported():
    fields = valid_fields()
    decision = unchecked_decision(
        options=["A", "A"],
        criteria=fields["criteria"],
        values={"A": {"quality": 8.0}},
        weights=fields["weights"],
    )
    assert_invalid(decision)


def test_duplicate_criteria_are_reported():
    decision = unchecked_decision(
        options=["A"],
        criteria=[Criterion(name="quality"), Criterion(name="quality")],
        values={"A": {"quality": 8.0}},
        weights={"quality": 5.0},
    )
    assert_invalid(decision)


def test_missing_option_row_is_reported():
    fields = valid_fields()
    decision = unchecked_decision(
        options=["A", "B"],
        criteria=fields["criteria"],
        values={"A": {"quality": 8.0}},
        weights=fields["weights"],
    )
    assert_invalid(decision)


@pytest.mark.parametrize(
    "row",
    [
        {"quality": 8.0, "speed": 3.0},
        {"speed": 3.0},
    ],
    ids=["extra-criterion", "missing-criterion"],
)
def test_extra_or_missing_criterion_cell_is_reported(row):
    fields = valid_fields()
    decision = unchecked_decision(
        options=["A"],
        criteria=fields["criteria"],
        values={"A": row},
        weights=fields["weights"],
    )
    assert_invalid(decision)


@pytest.mark.parametrize("value", [0.0, -2.0], ids=["zero", "negative"])
def test_nonpositive_values_are_reported(value):
    decision = unchecked_decision(
        options=["A"],
        criteria=[Criterion(name="quality")],
        values={"A": {"quality": value}},
        weights={"quality": 1.0},
    )
    assert_invalid(decision)


@pytest.mark.parametrize("weight", [-0.1, 10.1], ids=["below-zero", "above-ten"])
def test_weight_outside_inclusive_range_is_reported(weight):
    decision = unchecked_decision(
        options=["A"],
        criteria=[Criterion(name="quality")],
        values={"A": {"quality": 8.0}},
        weights={"quality": weight},
    )
    assert_invalid(decision)


@pytest.mark.parametrize(
    "weights",
    [
        {},
        {"quality": 2.0, "speed": 1.0},
    ],
    ids=["missing-criterion-weight", "extra-criterion-weight"],
)
def test_missing_or_extra_weight_criterion_name_is_reported(weights):
    decision = unchecked_decision(
        options=["A"],
        criteria=[Criterion(name="quality")],
        values={"A": {"quality": 8.0}},
        weights=weights,
    )
    assert_invalid(decision)


def test_no_positive_weight_is_reported():
    decision = unchecked_decision(
        options=["A", "B"],
        criteria=[Criterion(name="quality"), Criterion(name="speed")],
        values={
            "A": {"quality": 8.0, "speed": 3.0},
            "B": {"quality": 4.0, "speed": 9.0},
        },
        weights={"quality": 0.0, "speed": 0.0},
    )
    assert_invalid(decision)


def test_valid_weights_may_include_zero_when_another_is_positive():
    fields = valid_fields()
    fields["criteria"].append(Criterion(name="speed"))
    fields["values"] = {
        "A": {"quality": 8.0, "speed": 3.0},
        "B": {"quality": 4.0, "speed": 9.0},
    }
    fields["weights"] = {"quality": 5.0, "speed": 0.0}
    decision = Decision(**fields)
    assert find_problems(decision) == []
    validate(decision)
