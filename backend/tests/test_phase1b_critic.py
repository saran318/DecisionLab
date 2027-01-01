"""Phase 1B tests: AI Decision Critic (deterministic checks + orchestration guardrails).

Covers all 20 mandatory scenarios without external API calls.
Deterministic checks run directly against backend.harness.critic using
independently constructed inputs and negative/counterexample cases.
"""

from __future__ import annotations

import asyncio

from backend.harness.agent import SYSTEM_PROMPT, AgentHarness
from backend.harness.context import ConversationContext, DecisionState
from backend.harness.critic import (
    check_direction_consistency,
    check_duplicate_criteria,
    check_overlooked_required_criteria,
    check_priority_weight_consistency,
    check_redundant_criteria,
    check_scale_consistency,
    format_critic_notes,
    review_decision_model,
)
from backend.harness.model_adapter import ModelResponse, ToolCall


class ScriptedAdapter:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate(self, messages, tools=None, *, system=None):
        return self._responses.pop(0) if self._responses else ModelResponse(text="Done.")


class StubMCP:
    async def list_tools(self):
        return [{"name": "check_inputs", "description": "", "parameters": {}}]

    async def call_tool(self, name, arguments):
        return {"ok": True, "ready": True, "problems": []}


def test_scenario_01_contradictory_priority_and_weights():
    findings = check_priority_weight_consistency(
        ["Price"],
        {"Price": 2.0, "Performance": 6.0, "Battery": 2.0},
    )
    assert len(findings) == 1
    assert findings[0].category == "contradictory_preference"
    assert "Price" in findings[0].message
    assert "Performance" in findings[0].message
    assert "20.0%" in findings[0].evidence
    assert "60.0%" in findings[0].evidence


def test_scenario_02_consistent_priority_and_weights_produce_no_warning():
    findings = check_priority_weight_consistency(
        ["Battery"],
        {"Battery": 6.0, "Price": 2.0, "Performance": 2.0},
    )
    assert findings == []


def test_scenario_03_and_18_critique_is_strictly_read_only():
    ctx = ConversationContext(
        decision=DecisionState(
            options=["A", "B"],
            criteria=[{"name": "Price", "direction": "higher_is_better"}],
            values={"A": {"Price": 10}, "B": {"Price": 10000}},
            proposed_weights={"Price": 2.0},
        )
    )
    harness = AgentHarness(ScriptedAdapter([]), StubMCP(), context=ctx)
    before = (list(harness.decision.options), list(harness.decision.criteria), dict(harness.decision.proposed_weights))
    findings = harness.critique_current_decision(stated_top_priorities=["Battery"])
    after = (list(harness.decision.options), list(harness.decision.criteria), dict(harness.decision.proposed_weights))
    assert findings  # found issues
    assert after == before  # zero mutation!


def test_scenario_04_latest_preference_wins():
    # Earlier user prioritized Price, then corrected to Performance
    latest_pref = ["Performance"]
    weights = {"Performance": 7.0, "Price": 3.0}
    assert check_priority_weight_consistency(latest_pref, weights) == []


def test_scenario_05_and_06_overlooked_required_criteria_and_no_duplicates():
    existing = [{"name": "Price", "direction": "lower_is_better"}, {"name": "Performance", "direction": "higher_is_better"}]
    findings = check_overlooked_required_criteria(["Battery life", "Price", "Portability"], existing)
    msgs = " ".join(f.message for f in findings)
    assert "Battery life" in msgs
    assert "Portability" in msgs
    assert "Price" not in msgs  # already present -> no duplicate suggestion


def test_scenario_07_and_08_system_prompt_respects_rejection_and_confirmation():
    assert "never add automatically" in SYSTEM_PROMPT.lower()
    assert "reintroduce rejected suggestions" in SYSTEM_PROMPT.lower()
    assert "never blocks valid scoring" in SYSTEM_PROMPT.lower()


def test_scenario_09_exact_duplicate_criteria_detected():
    findings = check_duplicate_criteria(
        [
            {"name": "Price", "direction": "lower_is_better"},
            {"name": " price ", "direction": "lower_is_better"},
        ]
    )
    assert len(findings) == 1
    assert "Exact duplicate" in findings[0].message


def test_scenario_10_and_11_semantic_overlap_flags_share_without_merging():
    criteria = [
        {"name": "Price", "direction": "lower_is_better"},
        {"name": "Purchase Cost", "direction": "lower_is_better"},
        {"name": "Performance", "direction": "higher_is_better"},
    ]
    weights = {"Price": 3.0, "Purchase Cost": 3.0, "Performance": 4.0}
    findings = check_redundant_criteria(criteria, weights)
    assert len(findings) == 1
    assert "60.0%" in findings[0].evidence
    assert "intentionally different" in findings[0].question
    # Original criteria untouched
    assert len(criteria) == 3


def test_scenario_12_direction_inversion_detected():
    findings = check_direction_consistency(
        [
            {"name": "Price", "direction": "higher_is_better"},
            {"name": "Battery Life", "direction": "lower_is_better"},
        ]
    )
    assert len(findings) == 2
    assert all(f.category == "direction_mismatch" for f in findings)


def test_scenario_13_subjective_ratings_and_balanced_scale_no_warning():
    findings = check_scale_consistency(
        ["A", "B", "C"],
        [{"name": "Comfort", "direction": "higher_is_better"}],
        {"A": {"Comfort": 9}, "B": {"Comfort": 7}, "C": {"Comfort": 5}},
    )
    assert findings == []


def test_scenario_14_extreme_scale_spread_flagged():
    findings = check_scale_consistency(
        ["A", "B"],
        [{"name": "Runtime", "direction": "higher_is_better"}],
        {"A": {"Runtime": 8}, "B": {"Runtime": 1200}},
    )
    assert len(findings) == 1
    assert findings[0].category == "scale_ambiguity"
    assert "8 to 1200" in findings[0].message


def test_scenario_15_and_16_complete_review_and_clean_no_issue_message():
    clean = review_decision_model(
        options=["A", "B"],
        criteria=[{"name": "Price", "direction": "lower_is_better"}, {"name": "Performance", "direction": "higher_is_better"}],
        values={"A": {"Price": 1000, "Performance": 80}, "B": {"Price": 1200, "Performance": 90}},
        weights={"Price": 6.0, "Performance": 4.0},
        stated_top_priorities=["Price"],
        required_criteria=["Price", "Performance"],
    )
    assert clean == []
    assert "No meaningful inconsistencies" in format_critic_notes(clean)


def test_scenario_17_and_19_unauthorized_weight_change_still_blocked():
    ctx = ConversationContext(
        decision=DecisionState(
            options=["A", "B"],
            criteria=[{"name": "Price", "direction": "lower_is_better"}],
            values={"A": {"Price": 10.0}, "B": {"Price": 20.0}},
            approved_weights={"Price": 5.0},
            approval_status="approved",
        )
    )
    harness = AgentHarness(
        ScriptedAdapter(
            [
                ModelResponse(
                    text="Adjusting weights and scoring.",
                    tool_calls=[
                        ToolCall(
                            id="s1",
                            name="score_options",
                            arguments={
                                "options": ["A", "B"],
                                "criteria": [{"name": "Price", "direction": "lower_is_better"}],
                                "values": {"A": {"Price": 10}, "B": {"Price": 20}},
                                "weights": {"Price": 9.0},
                            },
                        )
                    ],
                )
            ]
        ),
        StubMCP(),
        context=ctx,
    )
    res = asyncio.run(harness.handle_user_message("Use my revised weight."))
    assert res.awaiting_approval is True
    assert res.blocked_tools[0]["code"] == "approval_required"
    assert harness.decision.approved_weights == {"Price": 5.0}


def test_scenario_20_separate_decision_contexts_do_not_leak():
    h1 = AgentHarness(
        ScriptedAdapter([]),
        StubMCP(),
        context=ConversationContext(
            decision=DecisionState(
                options=["A", "B"],
                criteria=[{"name": "Price", "direction": "higher_is_better"}],
            )
        ),
    )
    h2 = AgentHarness(
        ScriptedAdapter([]),
        StubMCP(),
        context=ConversationContext(
            decision=DecisionState(
                options=["X", "Y"],
                criteria=[{"name": "Price", "direction": "lower_is_better"}],
            )
        ),
    )
    assert len(h1.critique_current_decision()) == 1
    assert h2.critique_current_decision() == []


def test_integration_api_chat_receives_critic_findings_and_deduplicates(monkeypatch):
    """Verify POST /api/chat -> AgentHarness actually injects read-only critic notes."""
    from fastapi.testclient import TestClient
    import backend.api as api_module

    captured_messages = []

    class CapturingAdapter:
        def generate(self, messages, tools=None, *, system=None):
            captured_messages.append(list(messages))
            return ModelResponse(text="I reviewed your criteria and noted the overlap.")

    ctx = ConversationContext(
        decision=DecisionState(
            options=["A", "B"],
            criteria=[
                {"name": "Price", "direction": "higher_is_better"},
                {"name": "Purchase Cost", "direction": "lower_is_better"},
            ],
            values={"A": {"Price": 100, "Purchase Cost": 100}, "B": {"Price": 200, "Purchase Cost": 200}},
            proposed_weights={"Price": 3.0, "Purchase Cost": 3.0},
        )
    )
    harness = AgentHarness(CapturingAdapter(), StubMCP(), context=ctx)
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-key")
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "nvidia_chat")
    monkeypatch.setitem(api_module._chat_harnesses, "critic-int-sess", harness)
    monkeypatch.setitem(
        api_module._session_meta,
        "critic-int-sess",
        api_module.SessionMeta("critic-int-sess", "2026-12-29T00:00:00Z", last_activity=1.0),
    )

    client = TestClient(api_module.app)

    # Turn 1: findings injected transiently into model prompt, not persisted in history
    r1 = client.post("/api/chat", json={"session_id": "critic-int-sess", "message": "Hello"})
    assert r1.status_code == 200
    assert r1.json()["ok"] is True
    turn1_sys = [m.content or "" for m in captured_messages[0] if m.role == "system"]
    assert any("ADVISORY_CRITIC_NOTES" in s and "100.0%" in s and "higher-is-better" in s for s in turn1_sys)
    # Transient note stripped from conversation history
    assert all("ADVISORY_CRITIC_NOTES" not in (m.content or "") for m in harness.context.messages)
    # Read-only guarantee: decision state untouched
    assert harness.decision.proposed_weights == {"Price": 3.0, "Purchase Cost": 3.0}

    # Turn 2: regular follow-up with unchanged state -> NOT repeated
    r2 = client.post("/api/chat", json={"session_id": "critic-int-sess", "message": "Thanks, continue."})
    assert r2.status_code == 200
    turn2_sys = [m.content or "" for m in captured_messages[1] if m.role == "system"]
    assert not any("ADVISORY_CRITIC_NOTES" in s for s in turn2_sys)

    # Turn 3: explicit review request -> findings ARE re-injected
    r3 = client.post("/api/chat", json={"session_id": "critic-int-sess", "message": "Please review my decision"})
    assert r3.status_code == 200
    turn3_sys = [m.content or "" for m in captured_messages[2] if m.role == "system"]
    assert any("ADVISORY_CRITIC_NOTES" in s for s in turn3_sys)

