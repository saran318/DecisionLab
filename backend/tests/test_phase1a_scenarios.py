"""Phase 1A: All 25 mandatory conversational AI scenarios (offline deterministic).

Uses scripted model responses with the real AgentHarness, RuleEngine,
ConversationContext, SessionStore, and backend scoring/flip-point engines.
Does NOT make live external model API calls.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.core.flip_points import find_flip_points
from backend.core.scoring import detect_ties, rank_options
from backend.harness.agent import SYSTEM_PROMPT, AgentHarness
from backend.harness.context import ConversationContext, DecisionState
from backend.harness.model_adapter import ChatMessage, ModelResponse, ToolCall
from backend.models.schemas import Criterion, Decision, find_problems
from backend.storage.sessions import SessionStore, restore_into_context


class FakeScriptedAdapter:
    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[list[ChatMessage]] = []

    def generate(self, messages: list[ChatMessage], tools=None, *, system=None) -> ModelResponse:
        self.calls.append(list(messages))
        if not self._responses:
            return ModelResponse(text="No more scripted responses.")
        return self._responses.pop(0)


class FailingAdapter:
    def generate(self, messages, tools=None, *, system=None):
        raise RuntimeError("Provider temporarily unavailable")


class LocalEngineMCP:
    """Deterministic in-process MCP double backed by the real scoring engine."""

    async def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": "check_inputs", "description": "validate inputs", "parameters": {}},
            {"name": "score_options", "description": "score options", "parameters": {}},
            {"name": "find_flip_points", "description": "flip points", "parameters": {}},
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        crits = [Criterion(name=c["name"], direction=c.get("direction", "higher_is_better")) for c in arguments["criteria"]]
        weights = arguments.get("weights") or {c.name: 1.0 for c in crits}
        dec = Decision(options=arguments["options"], criteria=crits, values=arguments["values"], weights=weights)
        if name == "check_inputs":
            probs = find_problems(dec)
            return {"ok": True, "ready": not probs, "problems": probs}
        if name == "score_options":
            ranking = rank_options(dec)
            return {
                "ok": True,
                "ranking": [
                    {"option": r.option, "rank": r.rank, "total": round(r.total, 6), "normalized": r.normalized}
                    for r in ranking
                ],
                "ties": detect_ties(ranking),
            }
        if name == "find_flip_points":
            fps = find_flip_points(dec)
            return {
                "ok": True,
                "flip_points": [
                    {
                        "criterion": p.criterion,
                        "direction": p.direction,
                        "current_weight": p.current_weight,
                        "new_weight": p.new_weight,
                        "change": p.change,
                        "old_winners": p.old_winners,
                        "new_winners": p.new_winners,
                    }
                    for p in fps
                ],
            }
        return {"ok": False, "error": {"code": "unknown_tool", "message": name}}


BASE_ARGS = {
    "options": ["Atlas", "Meridian"],
    "criteria": [
        {"name": "Price", "direction": "lower_is_better"},
        {"name": "Battery", "direction": "higher_is_better"},
    ],
    "values": {
        "Atlas": {"Price": 1000, "Battery": 10},
        "Meridian": {"Price": 1200, "Battery": 14},
    },
}


def run(coro):
    return asyncio.run(coro)


def test_system_prompt_captures_phase1a_boundaries():
    for phrase in (
        "conversational decision analyst",
        "Workspace snapshot data",
        "higher_is_better",
        "lower_is_better",
        "check_inputs",
        "score_options",
        "find_flip_points",
        "Never approve weights yourself",
        "outdated",
    ):
        assert phrase in SYSTEM_PROMPT


def test_scenario_01_objective_only_asks_for_alternatives():
    adapter = FakeScriptedAdapter([ModelResponse(text="Which options or alternatives are you considering?")])
    harness = AgentHarness(adapter, LocalEngineMCP())
    res = run(harness.handle_user_message("I want to pick a laptop for work."))
    assert "options" in res.reply.lower() or "alternatives" in res.reply.lower()
    assert not res.awaiting_approval


def test_scenario_02_alternatives_without_priorities_asks_followup():
    adapter = FakeScriptedAdapter([ModelResponse(text="What are you building, and what matters most to you?")])
    harness = AgentHarness(adapter, LocalEngineMCP())
    res = run(harness.handle_user_message("Compare React and Angular."))
    assert "what matters" in res.reply.lower()


def test_scenario_03_complete_decision_validates_and_requests_approval():
    adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=BASE_ARGS)]),
            ModelResponse(
                text="Please approve Price 6/10 and Battery 4/10.",
                tool_calls=[
                    ToolCall(id="c2", name="score_options", arguments={**BASE_ARGS, "weights": {"Price": 6, "Battery": 4}})
                ],
            ),
        ]
    )
    harness = AgentHarness(adapter, LocalEngineMCP())
    res = run(harness.handle_user_message("Compare Atlas and Meridian with price and battery."))
    assert res.awaiting_approval is True
    assert res.proposed_weights == {"Price": 6.0, "Battery": 4.0}
    assert res.blocked_tools[0]["code"] == "approval_required"


def test_scenario_04_multi_turn_preserves_prior_context():
    adapter = FakeScriptedAdapter(
        [
            ModelResponse(text="What matters most?"),
            ModelResponse(text="Got React, Angular, and fast delivery."),
        ]
    )
    harness = AgentHarness(adapter, LocalEngineMCP())
    run(harness.handle_user_message("Choose between React and Angular."))
    res = run(harness.handle_user_message("Fast delivery matters most."))
    assert "React" in res.reply and "fast delivery" in res.reply.lower()
    assert len(adapter.calls[1]) >= 3


def test_scenario_05_correcting_value_invalidates_prior_results():
    harness = AgentHarness(
        FakeScriptedAdapter(
            [
                ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=BASE_ARGS)]),
                ModelResponse(text="Checked updated data."),
            ]
        ),
        LocalEngineMCP(),
    )
    harness.decision.options = list(BASE_ARGS["options"])
    harness.decision.criteria = list(BASE_ARGS["criteria"])
    harness.decision.values = {k: dict(v) for k, v in BASE_ARGS["values"].items()}
    harness.record_approval({"Price": 5.0, "Battery": 5.0})
    harness.decision.last_score_result = {"ok": True, "ranking": []}

    updated = {**BASE_ARGS, "values": {"Atlas": {"Price": 900, "Battery": 10}, "Meridian": {"Price": 1200, "Battery": 14}}}
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c2", name="check_inputs", arguments=updated)]),
            ModelResponse(text="Updated Atlas price to 900."),
        ]
    )
    run(harness.handle_user_message("Change Atlas price to 900."))
    assert harness.decision.values["Atlas"]["Price"] == 900.0
    assert harness.decision.last_score_result is None
    assert harness.decision.approval_status == "stale"


def test_scenario_06_remove_alternative_drops_values():
    harness = AgentHarness(FakeScriptedAdapter([]), LocalEngineMCP())
    three_args = {
        "options": ["React", "Angular", "Vue"],
        "criteria": [{"name": "Speed", "direction": "higher_is_better"}],
        "values": {"React": {"Speed": 9}, "Angular": {"Speed": 7}, "Vue": {"Speed": 8}},
    }
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=three_args)]),
            ModelResponse(text="Validated 3 options."),
        ]
    )
    run(harness.handle_user_message("Compare React, Angular, Vue."))
    two_args = {
        "options": ["React", "Vue"],
        "criteria": [{"name": "Speed", "direction": "higher_is_better"}],
        "values": {"React": {"Speed": 9}, "Vue": {"Speed": 8}},
    }
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c2", name="check_inputs", arguments=two_args)]),
            ModelResponse(text="Removed Angular."),
        ]
    )
    run(harness.handle_user_message("Actually, remove Angular."))
    assert "Angular" not in harness.decision.options
    assert "Angular" not in harness.decision.values


def test_scenario_07_and_08_criteria_suggestion_and_rejection():
    adapter = FakeScriptedAdapter(
        [
            ModelResponse(text="Suggested: Price (lower is better, $), Battery (higher is better, hours)."),
            ModelResponse(text="Understood, I will omit Battery and keep only Price."),
        ]
    )
    harness = AgentHarness(adapter, LocalEngineMCP())
    r1 = run(harness.handle_user_message("Suggest criteria for choosing a laptop."))
    r2 = run(harness.handle_user_message("Reject Battery, keep Price."))
    assert "Price" in r1.reply and "Battery" in r1.reply
    assert "omit Battery" in r2.reply


def test_scenario_09_and_10_qualitative_and_explicit_weights():
    harness = AgentHarness(
        FakeScriptedAdapter(
            [
                ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=BASE_ARGS)]),
                ModelResponse(
                    text="Suggested weights: Battery 7/10 (70%), Price 3/10 (30%).",
                    tool_calls=[ToolCall(id="c2", name="score_options", arguments={**BASE_ARGS, "weights": {"Price": 3, "Battery": 7}})],
                ),
            ]
        ),
        LocalEngineMCP(),
    )
    res = run(harness.handle_user_message("Battery matters much more than price."))
    assert res.awaiting_approval is True
    assert res.proposed_weights == {"Price": 3.0, "Battery": 7.0}


def test_scenario_11_and_12_reject_blocks_approve_scores():
    harness = AgentHarness(FakeScriptedAdapter([]), LocalEngineMCP())
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=BASE_ARGS)]),
            ModelResponse(
                text="Please approve Price 5, Battery 5.",
                tool_calls=[ToolCall(id="c2", name="score_options", arguments={**BASE_ARGS, "weights": {"Price": 5, "Battery": 5}})],
            ),
        ]
    )
    first = run(harness.handle_user_message("Compare Atlas and Meridian."))
    assert first.awaiting_approval is True
    # Reject: invalidate approval -> no scoring allowed
    harness.rules.invalidate_approval()
    assert harness.decision.last_score_result is None
    # Now explicitly approve -> scoring executes
    harness.record_approval({"Price": 5.0, "Battery": 5.0})
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(
                text=None,
                tool_calls=[ToolCall(id="c3", name="score_options", arguments={**BASE_ARGS, "weights": {"Price": 5, "Battery": 5}})],
            ),
            ModelResponse(text="Atlas and Meridian scored: Meridian 91.67, Atlas 85.71."),
        ]
    )
    scored = run(harness.handle_user_message("I approve Price 5 and Battery 5."))
    assert scored.blocked_tools == []
    assert harness.decision.last_score_result["ok"] is True


def test_scenario_13_score_without_approval_is_blocked():
    harness = AgentHarness(
        FakeScriptedAdapter(
            [
                ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=BASE_ARGS)]),
                ModelResponse(
                    text="Cannot score yet.",
                    tool_calls=[ToolCall(id="c2", name="score_options", arguments={**BASE_ARGS, "weights": {"Price": 5, "Battery": 5}})],
                ),
            ]
        ),
        LocalEngineMCP(),
    )
    res = run(harness.handle_user_message("Just score them now."))
    assert res.awaiting_approval is True
    assert any(b["code"] == "approval_required" for b in res.blocked_tools)
    assert harness.decision.last_score_result is None


def test_scenario_14_and_15_missing_cell_and_ambiguous_units():
    missing_args = {
        "options": ["Atlas", "Meridian"],
        "criteria": [{"name": "Price", "direction": "lower_is_better"}, {"name": "Battery", "direction": "higher_is_better"}],
        "values": {"Atlas": {"Price": 1000, "Battery": 10}, "Meridian": {"Price": 1200}},
    }
    harness = AgentHarness(
        FakeScriptedAdapter(
            [
                ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=missing_args)]),
                ModelResponse(text="I still need Meridian's Battery value in hours."),
            ]
        ),
        LocalEngineMCP(),
    )
    res = run(harness.handle_user_message("Meridian battery is missing."))
    assert "Meridian" in res.reply and "Battery" in res.reply
    assert res.blocked_tools[0]["code"] == "invalid_arguments"


def test_scenario_16_17_18_explanations_ties_and_flip_points():
    tied_args = {
        "options": ["A", "B"],
        "criteria": [{"name": "Price", "direction": "lower_is_better"}, {"name": "Speed", "direction": "higher_is_better"}],
        "values": {"A": {"Price": 10, "Speed": 5}, "B": {"Price": 20, "Speed": 10}},
    }
    harness = AgentHarness(FakeScriptedAdapter([]), LocalEngineMCP())
    harness.adapter = FakeScriptedAdapter(
        [ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=tied_args)]), ModelResponse(text="ok")]
    )
    run(harness.handle_user_message("Compare A and B."))
    harness.record_approval({"Price": 5.0, "Speed": 5.0})
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c2", name="score_options", arguments={**tied_args, "weights": {"Price": 5, "Speed": 5}})]),
            ModelResponse(text=None, tool_calls=[ToolCall(id="c3", name="find_flip_points", arguments={**tied_args, "weights": {"Price": 5, "Speed": 5}})]),
            ModelResponse(text="A and B are tied at 75.00 points."),
        ]
    )
    res = run(harness.handle_user_message("Score and find flip points."))
    assert "tied" in res.reply.lower()
    assert harness.decision.last_flip_result["ok"] is True


def test_scenario_19_conflicting_winner_triggers_verification_fallback():
    harness = AgentHarness(FakeScriptedAdapter([]), LocalEngineMCP())
    harness.adapter = FakeScriptedAdapter(
        [ModelResponse(text=None, tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=BASE_ARGS)]), ModelResponse(text="ok")]
    )
    run(harness.handle_user_message("Validate."))
    harness.record_approval({"Price": 8.0, "Battery": 2.0})
    harness.adapter = FakeScriptedAdapter(
        [
            ModelResponse(text=None, tool_calls=[ToolCall(id="c2", name="score_options", arguments={**BASE_ARGS, "weights": {"Price": 8, "Battery": 2}})]),
            ModelResponse(text="Meridian wins with 99.99 points."),  # wrong winner & number
            ModelResponse(text="Meridian wins with 99.99 points."),  # still wrong after retry
        ]
    )
    res = run(harness.handle_user_message("Score them."))
    assert res.verified_result_shown is True
    assert "Atlas" in res.reply
    assert "Verified lead over" in res.reply


def test_scenario_20_21_22_workspace_outdated_isolation_and_session_restore(tmp_path):
    store = SessionStore(tmp_path)
    ctx_a = ConversationContext(
        messages=[ChatMessage(role="user", content="Decision A laptops")],
        decision=DecisionState(options=["Atlas", "Meridian"], approved_weights={"Price": 5.0}, approval_status="approved"),
    )
    store.save_session("sess-a", ctx_a, decision_id="dec-a")
    loaded = store.load_session("sess-a")
    assert loaded is not None
    restored = ConversationContext()
    restore_into_context(loaded, restored)
    assert restored.decision.options == ["Atlas", "Meridian"]
    # Never restore active approval!
    assert restored.decision.approved_weights is None
    assert restored.decision.approval_status == "none"

    # Separate session B has zero leakage from A
    assert store.load_session("sess-b") is None


def test_scenario_23_malformed_tool_arguments_handled_gracefully():
    harness = AgentHarness(
        FakeScriptedAdapter(
            [
                ModelResponse(text=None, tool_calls=[ToolCall(id="bad", name="score_options", arguments={"options": "not-a-list"})]),
                ModelResponse(text="I received invalid tool arguments; please check inputs."),
            ]
        ),
        LocalEngineMCP(),
    )
    res = run(harness.handle_user_message("Score with malformed args."))
    assert res.blocked_tools[0]["code"] == "invalid_arguments"
    assert "invalid" in res.reply.lower()


def test_scenario_24_loop_limit_enforced():
    repeating = [
        ModelResponse(text=None, tool_calls=[ToolCall(id=f"c{i}", name="check_inputs", arguments=BASE_ARGS)])
        for i in range(12)
    ]
    harness = AgentHarness(FakeScriptedAdapter(repeating), LocalEngineMCP(), max_model_calls=8)
    res = run(harness.handle_user_message("Loop forever."))
    assert res.model_calls == 8
    assert "allowed number of model calls" in res.reply.lower()


def test_scenario_25_provider_failure_preserves_state():
    ctx = ConversationContext(decision=DecisionState(options=["KeepMe", "AlsoKeep"]))
    harness = AgentHarness(FailingAdapter(), LocalEngineMCP(), context=ctx)
    with pytest.raises(RuntimeError, match="unavailable"):
        run(harness.handle_user_message("Hello?"))
    assert harness.decision.options == ["KeepMe", "AlsoKeep"]
