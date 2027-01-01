"""M5 — Agent Harness & Context tests.

Uses an in-memory scripted adapter and a fake MCP client (no network) with the
real ConversationContext, RuleEngine and EventLogger(tmp_path).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.client.mcp_client import MCPClientError, MCPToolError
from backend.harness.agent import AgentHarness, AgentTurnResult
from backend.harness.context import ConversationContext, DecisionState
from backend.harness.model_adapter import (
    ChatMessage,
    ModelAdapterError,
    ModelResponse,
    ToolCall,
)
from backend.harness.rules import RuleEngine
from backend.storage.logs import EventLogger

CHECK_ARGS = {
    "options": ["A", "B"],
    "criteria": [
        {"name": "price", "direction": "lower_is_better"},
        {"name": "speed", "direction": "higher_is_better"},
    ],
    "values": {
        "A": {"price": 10, "speed": 5},
        "B": {"price": 20, "speed": 10},
    },
}
SCORE_ARGS = {**CHECK_ARGS, "weights": {"price": 5, "speed": 5}}
SCORE_RESULT = {
    "ok": True,
    "ranking": [
        {"option": "A", "rank": 1, "total": 75.0, "normalized": {"price": 1.0, "speed": 0.5}},
        {"option": "B", "rank": 1, "total": 75.0, "normalized": {"price": 0.5, "speed": 1.0}},
    ],
    "ties": [["A", "B"]],
}
FLIP_RESULT = {
    "ok": True,
    "flip_points": [
        {
            "criterion": "price",
            "direction": "increase",
            "current_weight": 5.0,
            "new_weight": 7.5,
            "change": 2.5,
            "old_winners": ["B"],
            "new_winners": ["A"],
        }
    ],
}


class ScriptedAdapter:
    def __init__(self, responses: list[ModelResponse | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate(self, messages: list[ChatMessage], tools: list[dict] | None = None) -> ModelResponse:
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self._responses:
            return ModelResponse(text="No further scripted response.", model="fake")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeMCP:
    """Scripted MCP client: no network, records every call."""

    def __init__(self, results: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.results = results or {
            "check_inputs": {"ok": True, "ready": True, "problems": []},
            "score_options": SCORE_RESULT,
            "find_flip_points": FLIP_RESULT,
        }

    async def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": "check_inputs", "description": "Validate inputs.", "parameters": {"type": "object"}},
            {"name": "score_options", "description": "Score options.", "parameters": {"type": "object"}},
            {"name": "find_flip_points", "description": "Flip points.", "parameters": {"type": "object"}},
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, arguments))
        result = self.results.get(name)
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return result(arguments)
        if result is None:
            raise MCPToolError(f"Unknown tool: {name}")
        return result


def run(coro):
    import asyncio

    return asyncio.run(coro)


@pytest.fixture
def logger(tmp_path):
    return EventLogger(log_dir=tmp_path)


def make_harness(responses, *, client=None, logger=None, max_model_calls=8):
    adapter = ScriptedAdapter(responses)
    client = client or FakeMCP()
    harness = AgentHarness(
        adapter, client, logger=logger, max_model_calls=max_model_calls
    )
    return harness, adapter, client


# ---------------------------------------------------------------------------
# Context / initialization
# ---------------------------------------------------------------------------


def test_harness_default_setup_adds_system_prompt_and_shares_rules_context():
    harness, _, _ = make_harness([])
    assert harness.context.messages
    assert harness.context.messages[0].role == "system"
    assert "DecisionLab" in (harness.context.messages[0].content or "")
    assert harness.rules.context is harness.context
    assert harness.decision is harness.context.decision


def test_system_prompt_explains_rules_without_leaking_tool_spec_details():
    harness, _, _ = make_harness([])
    prompt = harness.context.messages[0].content.lower()
    for phrase in ("never calculate", "approv", "check_inputs", "score_options", "find_flip_points"):
        assert phrase in prompt


def test_context_build_messages_trims_preserving_system_and_no_orphan_tools():
    ctx = ConversationContext(max_messages=4)
    ctx.add_system("system one")
    ctx.add_user("u1")
    ctx.add_assistant("", [ToolCall(id="c1", name="check_inputs", arguments={})])
    ctx.add_tool_result("c1", "check_inputs", '{"ok": true}')
    ctx.add_user("u2")
    ctx.add_assistant("a2")
    ctx.add_user("u3")
    ctx.add_assistant("", [ToolCall(id="c2", name="score_options", arguments={})])
    ctx.add_tool_result("c2", "score_options", '{"ok": true}')
    ctx.decision.options = ["A"]

    built = ctx.build_messages()
    assert built[0].role == "system" and built[0].content == "system one"
    assert len([m for m in built if m.role != "system"]) == 4
    assert built[1].role != "tool", "window must not start with an orphan tool message"
    # assistant+tool pair that IS in the window is kept
    assert any(m.role == "tool" and m.tool_call_id == "c2" for m in built)
    # decision state untouched by trimming
    assert ctx.decision.options == ["A"]
    # copies, not shared objects
    built[-1].content = "mutated"
    assert ctx.messages[-1].content != "mutated"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_plain_text_answer_no_tools(logger):
    harness, adapter, client = make_harness(
        [ModelResponse(text="The winner is option A.", model="fake")], logger=logger
    )
    result = run(harness.handle_user_message("Which option is best?"))
    assert result.reply == "The winner is option A."
    assert result.model_calls == 1
    assert result.verification is not None and result.verification.matches is True
    assert result.awaiting_approval is False
    assert client.calls == []
    # tool specs were loaded once and passed to the model
    assert adapter.calls[0]["tools"] is not None


def test_check_inputs_records_decision_and_feeds_tool_result_back():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(text="The inputs are valid."),
        ]
    )
    result = run(harness.handle_user_message("Compare A and B."))
    assert result.model_calls == 2
    assert result.reply == "The inputs are valid."
    assert harness.decision.options == ["A", "B"]
    assert harness.decision.criteria == [
        {"name": "price", "direction": "lower_is_better"},
        {"name": "speed", "direction": "higher_is_better"},
    ]
    assert harness.decision.values == {
        "A": {"price": 10.0, "speed": 5.0},
        "B": {"price": 20.0, "speed": 10.0},
    }
    assert [name for name, _ in client.calls] == ["check_inputs"]
    second_call_messages = adapter.calls[1]["messages"]
    tool_msgs = [m for m in second_call_messages if m.role == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0].tool_call_id == "c1"
    assert json.loads(tool_msgs[0].content) == {
        "ok": True,
        "ready": True,
        "problems": [],
    }


def test_check_inputs_not_ready_does_not_record_data():
    harness, _, _ = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(text="There is a problem with the values."),
        ]
    )
    harness.mcp_client.results["check_inputs"] = {
        "ok": True,
        "ready": False,
        "problems": ["value must be > 0"],
    }
    result = run(harness.handle_user_message("Compare A and B."))
    assert harness.decision.options == []
    assert harness.decision.values == {}
    assert result.reply == "There is a problem with the values."


def test_score_options_before_approval_is_blocked_and_mcp_not_called():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(
                text="Scoring now.",
                tool_calls=[ToolCall(id="c2", name="score_options", arguments=SCORE_ARGS)],
            ),
        ]
    )
    result = run(harness.handle_user_message("Score A and B."))
    assert result.awaiting_approval is True
    assert result.proposed_weights == {"price": 5.0, "speed": 5.0}
    assert harness.decision.proposed_weights == {"price": 5.0, "speed": 5.0}
    assert harness.decision.approved_weights is None
    assert harness.decision.approval_status == "proposed"
    assert harness.decision.stage == "awaiting_approval"
    assert harness.decision.last_score_result is None
    assert [name for name, _ in client.calls] == ["check_inputs"]
    assert result.model_calls == 2
    assert [b["code"] for b in result.blocked_tools] == ["approval_required"]
    assert result.reply == "Scoring now."


def test_record_approval_then_next_turn_scores_and_verifies():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c2", name="score_options", arguments=SCORE_ARGS)],
            ),
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c3", name="score_options", arguments=SCORE_ARGS)],
            ),
            ModelResponse(
                text="The result is a tie between A and B, each scoring 75.0."
            ),
        ]
    )
    first = run(harness.handle_user_message("Score A and B."))
    assert first.awaiting_approval is True

    harness.record_approval(first.proposed_weights)
    assert harness.decision.approved_weights == {"price": 5.0, "speed": 5.0}
    assert harness.decision.approval_status == "approved"
    assert harness.decision.stage == "approved"

    second = run(harness.handle_user_message("I approve these weights. Please continue."))
    assert second.awaiting_approval is False
    assert second.model_calls == 2
    assert second.verification is not None and second.verification.matches is True
    assert second.verified_result_shown is False
    assert harness.decision.last_score_result == SCORE_RESULT
    assert harness.decision.stage == "scored"
    assert any(r.get("ok") is True and "ranking" in r for r in second.tool_results)
    assert [name for name, _ in client.calls] == ["check_inputs", "score_options"]
    assert client.calls[1][1]["weights"] == {"price": 5, "speed": 5}


def test_weight_change_after_approval_reblocks_until_new_approval():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c2", name="score_options", arguments=SCORE_ARGS)],
            ),
            # After approval: model tries a different weight for speed.
            ModelResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="c3",
                        name="score_options",
                        arguments={**SCORE_ARGS, "weights": {"price": 5, "speed": 8}},
                    )
                ],
            ),
        ]
    )
    first = run(harness.handle_user_message("Score A and B."))
    harness.record_approval(first.proposed_weights)

    second = run(harness.handle_user_message("Actually use speed 8."))
    assert second.awaiting_approval is True
    assert second.proposed_weights == {"price": 5.0, "speed": 8.0}
    assert harness.decision.approved_weights == {"price": 5.0, "speed": 5.0}
    assert harness.decision.approval_status == "proposed"
    assert harness.decision.last_score_result is None
    # Only check_inputs was really called; neither scoring attempt reached MCP.
    assert [name for name, _ in client.calls] == ["check_inputs"]


def test_find_flip_points_blocked_until_approval_then_allowed():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(
                text="",
                tool_calls=[
                    ToolCall(id="c2", name="find_flip_points", arguments=SCORE_ARGS)
                ],
            ),
            ModelResponse(
                text="",
                tool_calls=[
                    ToolCall(id="c3", name="find_flip_points", arguments=SCORE_ARGS)
                ],
            ),
            ModelResponse(
                text="Increasing the price weight to 7.5 makes A the winner."
            ),
        ]
    )
    first = run(harness.handle_user_message("What could change the winner?"))
    assert first.awaiting_approval is True
    assert [name for name, _ in client.calls] == ["check_inputs"]

    harness.record_approval(first.proposed_weights)
    second = run(harness.handle_user_message("I approve these weights. Continue."))
    assert second.awaiting_approval is False
    assert second.model_calls == 2
    assert harness.decision.last_flip_result == FLIP_RESULT
    assert [name for name, _ in client.calls] == ["check_inputs", "find_flip_points"]


def test_unknown_tool_blocked_and_fed_back_then_loop_continues():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="delete_everything", arguments={"x": 1})],
            ),
            ModelResponse(text="Sorry, that tool is not available."),
        ]
    )
    result = run(harness.handle_user_message("Do something."))
    assert result.model_calls == 2
    assert result.reply == "Sorry, that tool is not available."
    assert [b["code"] for b in result.blocked_tools] == ["unknown_tool"]
    assert client.calls == []
    tool_msgs = [m for m in adapter.calls[1]["messages"] if m.role == "tool"]
    assert len(tool_msgs) == 1
    payload = json.loads(tool_msgs[0].content)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unknown_tool"


def test_score_arguments_mismatch_recorded_data_is_blocked(logger, tmp_path):
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="c2",
                        name="score_options",
                        arguments={
                            **SCORE_ARGS,
                            "values": {
                                "A": {"price": 11, "speed": 5},
                                "B": {"price": 20, "speed": 10},
                            },
                        },
                    )
                ],
            ),
            ModelResponse(text="I need to re-check the values."),
        ],
        logger=logger,
    )
    result = run(harness.handle_user_message("Score with price 11 for A."))
    assert result.awaiting_approval is False
    assert result.model_calls == 3
    assert [b["code"] for b in result.blocked_tools] == ["argument_mismatch"]
    assert [name for name, _ in client.calls] == ["check_inputs"]
    assert harness.decision.proposed_weights is None


def test_max_model_calls_enforced_at_eight():
    always = [
        ModelResponse(
            text="",
            tool_calls=[ToolCall(id=f"c{i}", name="check_inputs", arguments=CHECK_ARGS)],
        )
        for i in range(12)
    ]
    harness, adapter, client = make_harness(always)
    result = run(harness.handle_user_message("Loop forever."))
    assert result.model_calls == 8
    assert len(adapter.calls) == 8
    assert "couldn't finish within the allowed number" in result.reply.lower()
    assert len(client.calls) == 8


def test_budget_is_per_user_message():
    responses = [
        ModelResponse(
            text="",
            tool_calls=[ToolCall(id="a1", name="check_inputs", arguments=CHECK_ARGS)],
        )
    ]
    for _ in range(7):
        responses.append(
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="a2", name="check_inputs", arguments=CHECK_ARGS)],
            )
        )
    # First message uses 8 calls and exhausts; second message gets a fresh budget.
    responses.append(ModelResponse(text="Fresh answer on the next message."))
    harness, adapter, _ = make_harness(responses)
    first = run(harness.handle_user_message("First message."))
    assert first.model_calls == 8
    second = run(harness.handle_user_message("Second message."))
    assert second.model_calls == 1
    assert second.reply == "Fresh answer on the next message."


def _approval_then_mismatch_responses():
    return [
        ModelResponse(
            text="",
            tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
        ),
        ModelResponse(
            text="",
            tool_calls=[ToolCall(id="c2", name="score_options", arguments=SCORE_ARGS)],
        ),
        ModelResponse(
            text="",
            tool_calls=[ToolCall(id="c3", name="score_options", arguments=SCORE_ARGS)],
        ),
        ModelResponse(text="Option A is the clear winner with a total of 99.0."),
    ]


def test_verification_mismatch_retries_once_then_shows_deterministic_fallback():
    harness, adapter, _ = make_harness(_approval_then_mismatch_responses())
    first = run(harness.handle_user_message("Score A and B."))
    harness.record_approval(first.proposed_weights)

    # Turn 2: score (call 1), bad reply (call 2), retry still bad (call 3) -> fallback.
    second = run(harness.handle_user_message("Continue."))
    assert second.model_calls == 3
    assert second.verified_result_shown is True
    assert second.verification is not None and second.verification.matches is False
    # Deterministic fallback is built from tool output only and mentions the real (tied) winners.
    assert "A" in second.reply and "B" in second.reply
    assert "75.00" in second.reply
    assert "tie" in second.reply.lower()
    assert "99.0" not in second.reply
    corrective = [m for m in adapter.calls[4]["messages"] if m.role == "user"]
    assert "did not match the verified tool output" in (corrective[-1].content or "")


def test_verification_retry_can_succeed_on_second_attempt():
    responses = _approval_then_mismatch_responses()
    responses.append(ModelResponse(text="The result is a tie between A and B; both score 75.0."))
    harness, adapter, _ = make_harness(responses)
    first = run(harness.handle_user_message("Score A and B."))
    harness.record_approval(first.proposed_weights)

    second = run(harness.handle_user_message("Continue."))
    assert second.model_calls == 3
    assert second.verification is not None and second.verification.matches is True
    assert second.verified_result_shown is False
    assert second.reply == "The result is a tie between A and B; both score 75.0."


def test_verification_retry_budget_still_respects_max_model_calls():
    # Budget 2: score + first (bad) answer leaves no room for a retry.
    harness, adapter, _ = make_harness(
        _approval_then_mismatch_responses(), max_model_calls=2
    )
    first = run(harness.handle_user_message("Score A and B."))
    harness.record_approval(first.proposed_weights)
    second = run(harness.handle_user_message("Continue."))
    # Call 1 = score attempt; call 2 = bad reply; retry cannot be made -> exhaustion reply.
    assert second.model_calls == 2
    assert "couldn't finish within the allowed number" in second.reply.lower()
    assert len(adapter.calls) <= 4


def test_tool_timeout_is_converted_to_error_envelope_and_loop_continues():
    from backend.client.mcp_client import MCPTimeoutError

    def raise_timeout(arguments):
        raise MCPTimeoutError("timed out")

    client = FakeMCP(results={"check_inputs": raise_timeout})
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(text="The validation tool timed out; please try again."),
        ],
        client=client,
    )
    result = run(harness.handle_user_message("Compare A and B."))
    assert result.model_calls == 2
    assert result.reply == "The validation tool timed out; please try again."
    assert result.tool_results[-1]["ok"] is False
    assert result.tool_results[-1]["error"]["code"] == "tool_timeout"
    tool_msgs = [m for m in adapter.calls[1]["messages"] if m.role == "tool"]
    assert tool_msgs[0].tool_call_id == "c1"
    assert json.loads(tool_msgs[0].content)["error"]["code"] == "tool_timeout"


def test_model_error_is_logged_and_reraised(logger, tmp_path):
    harness, _, _ = make_harness(
        [ModelAdapterError("provider unavailable")], logger=logger
    )
    with pytest.raises(ModelAdapterError):
        run(harness.handle_user_message("Hello"))
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").strip().splitlines()
    records = [json.loads(line) for line in lines]
    assert any(
        r["event"] == "model_call"
        and r.get("status") == "error"
        and "provider unavailable" in (r.get("error") or "")
        for r in records
    )


def test_logs_written_for_model_and_tool_calls(logger, tmp_path):
    harness, _, _ = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
                model="fake-model",
                usage={"input_tokens": 12, "output_tokens": 3},
            ),
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c2", name="score_options", arguments=SCORE_ARGS)],
                model="fake-model",
                usage={"input_tokens": 15, "output_tokens": 4},
            ),
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c3", name="score_options", arguments=SCORE_ARGS)],
                model="fake-model",
                usage={"input_tokens": 20, "output_tokens": 4},
            ),
            ModelResponse(
                text="The result is a tie between A and B at 75.0 each.",
                model="fake-model",
                usage={"input_tokens": 25, "output_tokens": 8},
            ),
        ],
        logger=logger,
    )
    first = run(harness.handle_user_message("Score A and B."))
    harness.record_approval(first.proposed_weights)
    run(harness.handle_user_message("Continue."))

    records = [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    model_events = [r for r in records if r["event"] == "model_call"]
    tool_events = [r for r in records if r["event"] == "tool_call"]
    assert len(model_events) == 4
    assert all(r["status"] == "ok" for r in model_events)
    assert all(r["model"] == "fake-model" for r in model_events)
    assert model_events[0]["input_tokens"] == 12
    assert model_events[0]["output_tokens"] == 3
    statuses = [(r["tool"], r["status"]) for r in tool_events]
    assert ("check_inputs", "ok") in statuses
    assert ("score_options", "blocked") in statuses
    assert ("score_options", "ok") in statuses


def test_record_approval_invalid_weights_raises_policy_error():
    from backend.harness.rules import PolicyError

    harness, _, _ = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(text="Inputs valid."),
        ]
    )
    run(harness.handle_user_message("Compare."))
    with pytest.raises(PolicyError):
        harness.record_approval({"price": 15, "speed": 5})


def test_data_change_invalidates_approval_and_clears_results():
    harness, adapter, client = make_harness(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=CHECK_ARGS)],
            ),
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c2", name="score_options", arguments=SCORE_ARGS)],
            ),
            # Turn 2 after approval: score again, then final verified answer.
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="c2b", name="score_options", arguments=SCORE_ARGS)],
            ),
            ModelResponse(
                text="The result is a tie between A and B at 75.0 each."
            ),
            ModelResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="c3",
                        name="check_inputs",
                        arguments={
                            **CHECK_ARGS,
                            "values": {
                                "A": {"price": 10, "speed": 5},
                                "B": {"price": 20, "speed": 12},
                            },
                        },
                    )
                ],
            ),
            ModelResponse(text="I updated B's speed to 12."),
        ]
    )
    first = run(harness.handle_user_message("Score A and B."))
    harness.record_approval(first.proposed_weights)
    run(harness.handle_user_message("Continue."))
    assert harness.decision.last_score_result is not None
    assert harness.decision.approval_status == "approved"

    run(harness.handle_user_message("Actually B's speed is 12."))
    assert harness.decision.approved_weights is None
    assert harness.decision.proposed_weights is None
    assert harness.decision.approval_status == "stale"
    assert harness.decision.stage == "collecting"
    assert harness.decision.last_score_result is None
    assert harness.decision.last_flip_result is None
    assert harness.decision.values["B"]["speed"] == 12.0
