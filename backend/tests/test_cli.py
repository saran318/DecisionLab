"""M9 tests for the DecisionLab CLI.

No network and no real API keys: uses scripted fake adapter/MCP client and
fake input/print functions. All async entry points run via asyncio.run(...).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend.cli import main, parse_weight_edits, run_cli
from backend.client.mcp_client import MCPConnectionError
from backend.harness.model_adapter import (
    ModelAdapterError,
    ModelConfigError,
    ModelResponse,
    ToolCall,
)
from backend.storage.logs import EventLogger

REPO_ROOT = Path(__file__).resolve().parents[2]

CHECK_ARGS = {
    "options": ["A", "B"],
    "criteria": [
        {"name": "price", "direction": "lower_is_better"},
        {"name": "speed", "direction": "higher_is_better"},
    ],
    "values": {"A": {"price": 10, "speed": 5}, "B": {"price": 20, "speed": 10}},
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
TIE_FINAL = "The result is a tie between A and B with 75.0 each."


class FakeAdapter:
    def __init__(self, responses=None):
        self._responses = list(responses or [])
        self.calls = []

    def generate(self, messages, tools=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self._responses:
            return ModelResponse(text="(no more scripted responses)", model="fake")
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeMCP:
    def __init__(self, results=None):
        self.calls = []
        self.results = results or {
            "check_inputs": {"ok": True, "ready": True, "problems": []},
            "score_options": SCORE_RESULT,
            "find_flip_points": {"ok": True, "flip_points": []},
        }
        self.closed = False

    async def connect(self):
        return None

    async def close(self):
        self.closed = True

    async def list_tools(self):
        return [
            {"name": "check_inputs", "description": "Validate.", "parameters": {"type": "object"}},
            {"name": "score_options", "description": "Score.", "parameters": {"type": "object"}},
            {"name": "find_flip_points", "description": "Flips.", "parameters": {"type": "object"}},
        ]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return self.results[name]


class ScriptedInput:
    def __init__(self, answers):
        self._answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt=""):
        self.prompts.append(prompt)
        if not self._answers:
            raise EOFError
        item = self._answers.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class Printer:
    def __init__(self):
        self.lines: list[str] = []

    def __call__(self, *args, **kwargs):
        self.lines.append(" ".join(str(a) for a in args))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _blocks_for_scoring(weights=None):
    # Responses: check inputs, propose initial weights (blocked), then after
    # approval call score_options with the approved weights and write the reply.
    final_weights = SCORE_ARGS["weights"] if weights is None else weights
    final_args = {**SCORE_ARGS, "weights": final_weights}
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
            tool_calls=[ToolCall(id="c3", name="score_options", arguments=final_args)],
        ),
        ModelResponse(text=TIE_FINAL, model="fake"),
    ]


@pytest.fixture
def logger(tmp_path):
    return EventLogger(log_dir=tmp_path)


def run_cli_sync(**kwargs):
    return asyncio.run(run_cli(**kwargs))


# ---------------------------------------------------------------------------
# Unit tests for parsing
# ---------------------------------------------------------------------------


def test_parse_weight_edits_requires_exact_criteria_names():
    assert parse_weight_edits("price=7, speed=3", ["price", "speed"]) == {
        "price": 7.0,
        "speed": 3.0,
    }
    assert parse_weight_edits("speed=3 price=7", ["price", "speed"]) == {
        "price": 7.0,
        "speed": 3.0,
    }
    assert parse_weight_edits("price=7", ["price", "speed"]) is None
    assert parse_weight_edits("price=7, quality=3", ["price", "speed"]) is None
    assert parse_weight_edits("price=abc, speed=3", ["price", "speed"]) is None
    assert parse_weight_edits("price=nan, speed=3", ["price", "speed"]) is None
    assert parse_weight_edits("price=7, price=8", ["price", "speed"]) is None
    assert parse_weight_edits("", ["price"]) is None


# ---------------------------------------------------------------------------
# Startup failures
# ---------------------------------------------------------------------------


def test_missing_key_prints_friendly_error_and_returns_1(monkeypatch, logger):
    def boom():
        raise ModelConfigError("no Gemini API key configured; set GEMINI_API_KEY")

    monkeypatch.setattr("backend.cli.create_adapter", boom)
    out = Printer()
    inp = ScriptedInput([])
    code = run_cli_sync(adapter=None, mcp_client=FakeMCP(), logger=logger, input_fn=inp, print_fn=out)
    assert code == 1
    assert "DecisionLab could not start" in out.text
    assert "GEMINI_API_KEY" in out.text
    assert "Traceback" not in out.text
    assert inp.prompts == []


def test_mcp_connection_failure_at_start_returns_1_and_closes(monkeypatch, logger):
    created: list[FakeMCP] = []

    class FailingMCP(FakeMCP):
        async def connect(self):
            raise MCPConnectionError("server failed to start")

    def factory(*args, **kwargs):
        client = FailingMCP()
        created.append(client)
        return client

    monkeypatch.setattr("backend.cli.MCPClient", factory)
    out = Printer()
    code = run_cli_sync(
        adapter=FakeAdapter(),
        mcp_client=None,
        logger=logger,
        input_fn=ScriptedInput([]),
        print_fn=out,
    )
    assert code == 1
    assert "decision tools service" in out.text
    assert "server failed to start" in out.text
    assert len(created) == 1 and created[0].closed is True


# ---------------------------------------------------------------------------
# Input loop basics
# ---------------------------------------------------------------------------


def test_normal_reply_printed_and_exit_returns_0(logger):
    out = Printer()
    inp = ScriptedInput(["Which laptop should I buy?", "/exit"])
    adapter = FakeAdapter([ModelResponse(text="Tell me your options and criteria.")])
    code = run_cli_sync(
        adapter=adapter,
        mcp_client=FakeMCP(),
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "DecisionLab — describe a decision. Type /exit to quit." in out.text
    assert "Tell me your options and criteria." in out.text
    assert "Goodbye." in out.text
    assert "You> " in inp.prompts


def test_quit_command_and_eof_return_0(logger):
    for answers in (["/quit"], [EOFError()]):
        out = Printer()
        code = run_cli_sync(
            adapter=FakeAdapter(),
            mcp_client=FakeMCP(),
            logger=logger,
            input_fn=ScriptedInput(answers),
            print_fn=out,
        )
        assert code == 0
        assert "Goodbye." in out.text


def test_keyboard_interrupt_at_prompt_exits_cleanly(logger):
    out = Printer()
    code = run_cli_sync(
        adapter=FakeAdapter(),
        mcp_client=FakeMCP(),
        logger=logger,
        input_fn=ScriptedInput([KeyboardInterrupt()]),
        print_fn=out,
    )
    assert code == 0
    assert "Goodbye." in out.text


def test_blank_input_is_ignored(logger):
    out = Printer()
    inp = ScriptedInput(["", "  ", "/exit"])
    adapter = FakeAdapter()
    code = run_cli_sync(
        adapter=adapter, mcp_client=FakeMCP(), logger=logger, input_fn=inp, print_fn=out
    )
    assert code == 0
    assert adapter.calls == []


# ---------------------------------------------------------------------------
# Approval flow
# ---------------------------------------------------------------------------


def test_approval_prompt_lists_weights_and_yes_records_and_continues(logger):
    out = Printer()
    inp = ScriptedInput(["Score A and B.", "y", "/exit"])
    mcp = FakeMCP()
    code = run_cli_sync(
        adapter=FakeAdapter(_blocks_for_scoring()),
        mcp_client=mcp,
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "Proposed weights (0-10):" in out.text
    assert "price: 5.0" in out.text
    assert "speed: 5.0" in out.text
    assert any("Approve these weights?" in p for p in inp.prompts)
    assert TIE_FINAL in out.text
    assert [name for name, _ in mcp.calls] == ["check_inputs", "score_options"]
    assert mcp.calls[-1][1]["weights"] == {"price": 5.0, "speed": 5.0}


def test_weight_edit_parses_and_records_new_weights(logger):
    out = Printer()
    inp = ScriptedInput(["Score A and B.", "price=7, speed=3", "/exit"])
    mcp = FakeMCP()
    adapter = FakeAdapter(_blocks_for_scoring({"price": 7.0, "speed": 3.0}))
    code = run_cli_sync(
        adapter=adapter,
        mcp_client=mcp,
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert TIE_FINAL in out.text
    score_calls = [args for name, args in mcp.calls if name == "score_options"]
    assert score_calls and score_calls[-1]["weights"] == {"price": 7.0, "speed": 3.0}
    # The auto-continue message carries the edited weights.
    user_texts = [
        m.content or ""
        for msg in adapter.calls[-1]["messages"]
        for m in [msg]
        if m.role == "user"
    ]
    assert any("price=7.0" in text and "speed=3.0" in text for text in user_texts)


def test_decline_keeps_scoring_blocked(logger):
    out = Printer()
    inp = ScriptedInput(["Score A and B.", "n", "/exit"])
    mcp = FakeMCP()
    adapter = FakeAdapter(_blocks_for_scoring()[:2])
    code = run_cli_sync(
        adapter=adapter,
        mcp_client=mcp,
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "Scoring stays blocked until you approve the weights." in out.text
    assert [name for name, _ in mcp.calls] == ["check_inputs"]


def test_invalid_edit_reprompts_then_valid_edit_succeeds(logger):
    out = Printer()
    inp = ScriptedInput(["Score A and B.", "price=heavy", "price=7 speed=3", "/exit"])
    mcp = FakeMCP()
    code = run_cli_sync(
        adapter=FakeAdapter(_blocks_for_scoring({"price": 7.0, "speed": 3.0})),
        mcp_client=mcp,
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "couldn't read that" in out.text
    score_calls = [args for name, args in mcp.calls if name == "score_options"]
    assert score_calls and score_calls[-1]["weights"] == {"price": 7.0, "speed": 3.0}
    approval_prompts = [p for p in inp.prompts if p.startswith("Approve these weights?")]
    assert len(approval_prompts) == 2


def test_three_invalid_edits_stop_prompting(logger):
    out = Printer()
    inp = ScriptedInput(["Score A and B.", "x", "y z", "huh", "/exit"])
    mcp = FakeMCP()
    code = run_cli_sync(
        adapter=FakeAdapter(_blocks_for_scoring()[:2]),
        mcp_client=mcp,
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "Too many unrecognised entries" in out.text
    assert [name for name, _ in mcp.calls] == ["check_inputs"]
    approval_prompts = [p for p in inp.prompts if p.startswith("Approve these weights?")]
    assert len(approval_prompts) == 3


def test_invalid_weight_range_is_rejected_friendly(logger):
    out = Printer()
    # speed=15 is out of [0, 10]; record_approval raises PolicyError, CLI stays alive.
    inp = ScriptedInput(["Score A and B.", "price=5 speed=15", "/exit"])
    mcp = FakeMCP()
    code = run_cli_sync(
        adapter=FakeAdapter(_blocks_for_scoring()[:2]),
        mcp_client=mcp,
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "could not be approved" in out.text
    assert [name for name, _ in mcp.calls] == ["check_inputs"]


# ---------------------------------------------------------------------------
# Error handling / recovery
# ---------------------------------------------------------------------------


def test_adapter_error_is_reported_and_loop_continues(logger):
    out = Printer()
    inp = ScriptedInput(["First question", "Second question", "/exit"])
    adapter = FakeAdapter(
        [ModelAdapterError("provider rate limited"), ModelResponse(text="Recovered reply.")]
    )
    code = run_cli_sync(
        adapter=adapter,
        mcp_client=FakeMCP(),
        logger=logger,
        input_fn=inp,
        print_fn=out,
    )
    assert code == 0
    assert "Error: provider rate limited" in out.text
    assert "Recovered reply." in out.text
    assert "Traceback" not in out.text


def test_mcp_error_during_turn_is_reported_and_loop_continues(logger):
    out = Printer()
    inp = ScriptedInput(["Hello", "Again", "/exit"])
    mcp = FakeMCP()
    adapter = FakeAdapter(
        [MCPConnectionError("connection dropped"), ModelResponse(text="Back online.")]
    )
    code = run_cli_sync(
        adapter=adapter, mcp_client=mcp, logger=logger, input_fn=inp, print_fn=out
    )
    assert code == 0
    assert "Error: connection dropped" in out.text
    assert "Back online." in out.text


def test_cli_created_mcp_client_is_closed_on_exit(monkeypatch, logger):
    clients: list[FakeMCP] = []

    def factory(*args, **kwargs):
        client = FakeMCP()
        clients.append(client)
        return client

    monkeypatch.setattr("backend.cli.MCPClient", factory)
    out = Printer()
    code = run_cli_sync(
        adapter=FakeAdapter(),
        mcp_client=None,
        logger=logger,
        input_fn=ScriptedInput(["/exit"]),
        print_fn=out,
    )
    assert code == 0
    assert len(clients) == 1 and clients[0].closed is True


def test_module_entry_point_without_key_returns_1_and_friendly_message():
    env = dict(os.environ)
    env["GEMINI_API_KEY"] = ""
    env["GOOGLE_API_KEY"] = ""
    env["DECISIONLAB_PROVIDER"] = "gemini"
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, "-m", "backend.cli"],
        cwd=str(REPO_ROOT),
        env=env,
        input="",
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 1
    assert "DecisionLab could not start" in proc.stdout
    assert "GEMINI_API_KEY" in proc.stdout
