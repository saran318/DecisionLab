import pytest

from backend.harness.context import ConversationContext
from backend.harness.rules import ALLOWED_TOOLS, PolicyError, RuleEngine


@pytest.fixture
def context():
    return ConversationContext()


@pytest.fixture
def engine(context):
    return RuleEngine(context)


def record_decision(context):
    context.decision.options = ["A", "B"]
    context.decision.criteria = [
        {"name": "price", "direction": "lower_is_better"},
        {"name": "speed", "direction": "higher_is_better"},
    ]
    context.decision.values = {
        "A": {"price": 10.0, "speed": 5.0},
        "B": {"price": 20.0, "speed": 10.0},
    }


def shared_arguments():
    return {
        "options": ["A", "B"],
        "criteria": [
            {"name": "price", "direction": "lower_is_better"},
            {"name": "speed"},
        ],
        "values": {
            "A": {"price": 10.0, "speed": 5.0},
            "B": {"price": 20.0, "speed": 10.0},
        },
        "weights": {"price": 5.0, "speed": 5.0},
    }


def test_public_allowed_tools():
    assert ALLOWED_TOOLS == frozenset(
        {"check_inputs", "score_options", "find_flip_points"}
    )


def test_unknown_tool(engine):
    result = engine.check_tool_call("unknown", {})
    assert not result.allowed
    assert result.code == "unknown_tool"


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("check_inputs", {}),
        ("check_inputs", {"options": "A", "criteria": [], "values": {}}),
        (
            "check_inputs",
            {
                "options": ["A"],
                "criteria": [{"name": "price", "direction": "sideways"}],
                "values": {"A": {"price": 10}},
            },
        ),
        (
            "check_inputs",
            {
                "options": ["A"],
                "criteria": [{"name": "price"}],
                "values": {"A": {"price": 10}},
                "weights": {"price": 11.0},
            },
        ),
        (
            "score_options",
            {"options": ["A"], "criteria": [], "values": {}},
        ),
        (
            "find_flip_points",
            {
                "options": ["A"],
                "criteria": [{"name": "price"}],
                "values": {"A": {"price": 10}},
                "weights": {"price": 0.0},
            },
        ),
        (
            "check_inputs",
            {
                "options": ["A"],
                "criteria": [{"name": "price"}],
                "values": {"A": {"price": 10}},
                "unexpected": True,
            },
        ),
    ],
)
def test_malformed_missing_extra_or_invalid_args(engine, name, arguments):
    result = engine.check_tool_call(name, arguments)
    assert not result.allowed
    assert result.code == "invalid_arguments"


def test_check_inputs_allowed_with_optional_weights(engine):
    arguments = {
        "options": ["A", "B"],
        "criteria": [{"name": "price", "direction": "lower_is_better"}],
        "values": {"A": {"price": 10.0}, "B": {"price": 20.0}},
    }
    assert engine.check_tool_call("check_inputs", arguments).allowed

    arguments["weights"] = {"price": 5.0}
    assert engine.check_tool_call("check_inputs", arguments).allowed


@pytest.mark.parametrize("tool_name", ["score_options", "find_flip_points"])
def test_score_and_flip_block_before_approval_and_record_proposal(
    engine, context, tool_name
):
    record_decision(context)
    result = engine.check_tool_call(tool_name, shared_arguments())
    assert not result.allowed
    assert result.code == "approval_required"
    assert context.decision.proposed_weights == {"price": 5.0, "speed": 5.0}
    assert context.decision.approval_status == "proposed"
    assert context.decision.stage == "awaiting_approval"


def test_score_blocked_when_no_decision_data_recorded(engine):
    result = engine.check_tool_call("score_options", shared_arguments())
    assert not result.allowed
    assert result.code == "argument_mismatch"


@pytest.mark.parametrize(
    "change",
    [
        lambda arguments: arguments.update(options=["B", "A"]),
        lambda arguments: arguments["criteria"][1].update(direction="lower_is_better"),
        lambda arguments: arguments["values"]["A"].update(speed=5.0000001),
        lambda arguments: arguments["values"].update(C={"price": 1.0, "speed": 1.0}),
    ],
)
def test_score_blocked_when_data_differs(engine, context, change):
    record_decision(context)
    arguments = shared_arguments()
    change(arguments)
    result = engine.check_tool_call("score_options", arguments)
    assert not result.allowed
    assert result.code == "argument_mismatch"


def test_score_allowed_with_matching_approved_weights(engine, context):
    record_decision(context)
    engine.record_approval({"price": 5.0, "speed": 5.0})
    result = engine.check_tool_call("score_options", shared_arguments())
    assert result.allowed
    assert result.code == "ok"


def test_changed_weights_do_not_use_old_approval(engine, context):
    record_decision(context)
    engine.record_approval({"price": 5.0, "speed": 5.0})
    arguments = shared_arguments()
    arguments["weights"] = {"price": 6.0, "speed": 4.0}

    result = engine.check_tool_call("score_options", arguments)
    assert not result.allowed
    assert result.code == "approval_required"
    assert context.decision.approved_weights == {"price": 5.0, "speed": 5.0}
    assert context.decision.proposed_weights == {"price": 6.0, "speed": 4.0}
    assert context.decision.approval_status == "proposed"


def test_record_approval_sets_state(engine, context):
    record_decision(context)
    engine.record_approval({"price": 7.0, "speed": 3.0})
    assert context.decision.proposed_weights == {"price": 7.0, "speed": 3.0}
    assert context.decision.approved_weights == {"price": 7.0, "speed": 3.0}
    assert context.decision.approval_status == "approved"
    assert context.decision.stage == "approved"


@pytest.mark.parametrize(
    "weights",
    [
        {},
        {"price": 5.0},
        {"price": 11.0, "speed": -1.0},
        {"price": 0.0, "speed": 0.0},
        {"price": True, "speed": 5.0},
    ],
)
def test_invalid_record_approval_weights_raise_policy_error(
    engine, context, weights
):
    record_decision(context)
    with pytest.raises(PolicyError):
        engine.record_approval(weights)


def test_invalidate_approval_clears_to_stale_or_none(engine, context):
    record_decision(context)
    engine.record_approval({"price": 5.0, "speed": 5.0})
    engine.invalidate_approval()
    assert context.decision.approved_weights is None
    assert context.decision.proposed_weights is None
    assert context.decision.approval_status == "stale"
    assert context.decision.stage == "collecting"

    empty = ConversationContext()
    RuleEngine(empty).invalidate_approval()
    assert empty.decision.approval_status == "none"


def test_find_flip_points_requires_approval(engine, context):
    record_decision(context)
    engine.record_approval({"price": 5.0, "speed": 5.0})
    assert engine.check_tool_call("find_flip_points", shared_arguments()).allowed

    arguments = shared_arguments()
    arguments["weights"] = {"price": 4.0, "speed": 6.0}
    assert (
        engine.check_tool_call("find_flip_points", arguments).code
        == "approval_required"
    )


def test_verify_none_and_not_ok_results_match(engine):
    assert engine.verify_response("anything", None).matches
    assert engine.verify_response("anything", {"ok": False}).matches


def test_verify_winner_and_matching_decimal_match(engine):
    score_result = {
        "ok": True,
        "ranking": [
            {"option": "A", "rank": 1, "total": 75.0},
            {"option": "B", "rank": 2, "total": 50.0},
        ],
    }
    result = engine.verify_response("A is the winner with 75.0 points.", score_result)
    assert result.matches


def test_verify_missing_winner_mismatch(engine):
    score_result = {
        "ok": True,
        "ranking": [{"option": "A", "rank": 1, "total": 75.0}],
    }
    result = engine.verify_response("The option wins.", score_result)
    assert not result.matches
    assert "winner 'A' is not mentioned" in result.mismatches


def test_verify_wrong_decimal_mismatch(engine):
    score_result = {
        "ok": True,
        "ranking": [{"option": "A", "rank": 1, "total": 75.0}],
    }
    result = engine.verify_response("A scored 80.0 points.", score_result)
    assert not result.matches
    assert "reported score 80.0 does not match tool totals" in result.mismatches


def test_verify_tie_mentions_both_winners(engine):
    score_result = {
        "ok": True,
        "ranking": [
            {"option": "A", "rank": 1, "total": 75.0},
            {"option": "B", "rank": 1, "total": 75.0},
        ],
    }
    assert engine.verify_response("A and B tie at 75.0.", score_result).matches


def test_verify_decimal_within_absolute_tolerance_matches(engine):
    score_result = {
        "ok": True,
        "ranking": [{"option": "A", "rank": 1, "total": 75.0}],
    }
    assert engine.verify_response("A scored 75.04 points.", score_result).matches


def test_verify_weight_context_decimal_is_skipped(engine):
    score_result = {
        "ok": True,
        "ranking": [{"option": "A", "rank": 1, "total": 75.0}],
    }
    assert engine.verify_response(
        "A wins. The weight is 5.0 for price.",
        score_result,
    ).matches


def test_zero_weight_alongside_positive_is_valid(engine, context):
    record_decision(context)
    engine.record_approval({"price": 0.0, "speed": 5.0})
    assert context.decision.approved_weights == {"price": 0.0, "speed": 5.0}
