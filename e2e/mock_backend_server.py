"""Deterministic local FastAPI launcher for Playwright E2E and restart tests.

Runs the real FastAPI app, AgentHarness, RuleEngine, stdio MCP server, and
SessionStore against isolated temporary directories with a scripted mock
model adapter (zero external API calls).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# Ensure repo root is importable
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import uvicorn
from backend.harness.model_adapter import ChatMessage, ModelResponse, ToolCall

os.environ.setdefault("DECISIONLAB_PROVIDER", "nvidia_chat")
os.environ.setdefault("NVIDIA_API_KEY", "e2e-dummy-key-not-real")

import backend.api as api_module


class ScriptedE2EAdapter:
    """Deterministic adapter that exercises real check_inputs -> approval -> score_options."""

    def __init__(self) -> None:
        self.call_count = 0

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
        *,
        system: str | None = None,
    ) -> ModelResponse:
        self.call_count += 1
        last = messages[-1] if messages else ChatMessage(role="user", content="")
        all_user_text = " ".join(m.content or "" for m in messages if m.role == "user").lower()

        # After score_options returns, summarize exact backend numbers
        if last.role == "tool" and last.name == "score_options":
            try:
                data = json.loads(last.content or "{}")
            except ValueError:
                data = {}
            ranking = data.get("ranking") or []
            if ranking:
                winner = ranking[0]
                return ModelResponse(
                    text=(
                        f"Verified backend result: {winner['option']} wins with "
                        f"{winner['total']:.2f} points."
                    )
                )
            return ModelResponse(text="Scoring returned no ranking.")

        # After check_inputs returns, propose weights (triggers approval gate)
        if last.role == "tool" and last.name == "check_inputs":
            return ModelResponse(
                text=(
                    "Inputs validated. Please review and approve these proposed weights: "
                    "Price 6/10, Performance 4/10."
                ),
                tool_calls=[
                    ToolCall(
                        id=f"tc-score-{self.call_count}",
                        name="score_options",
                        arguments={
                            "options": ["Atlas", "Meridian"],
                            "criteria": [
                                {"name": "Price", "direction": "lower_is_better"},
                                {"name": "Performance", "direction": "higher_is_better"},
                            ],
                            "values": {
                                "Atlas": {"Price": 1000, "Performance": 80},
                                "Meridian": {"Price": 1500, "Performance": 90},
                            },
                            "weights": {"Price": 6, "Performance": 4},
                        },
                    )
                ],
            )

        # User explicitly approved weights -> call score_options via real MCP
        if last.role == "user" and "approve these weights" in (last.content or "").lower():
            return ModelResponse(
                text=None,
                tool_calls=[
                    ToolCall(
                        id=f"tc-score-ok-{self.call_count}",
                        name="score_options",
                        arguments={
                            "options": ["Atlas", "Meridian"],
                            "criteria": [
                                {"name": "Price", "direction": "lower_is_better"},
                                {"name": "Performance", "direction": "higher_is_better"},
                            ],
                            "values": {
                                "Atlas": {"Price": 1000, "Performance": 80},
                                "Meridian": {"Price": 1500, "Performance": 90},
                            },
                            "weights": {"Price": 6, "Performance": 4},
                        },
                    )
                ]
            )

        # Workspace sync check
        if any("WORKSPACE_STATE_DATA" in (m.content or "") for m in messages if m.role == "system"):
            if "sync" in (last.content or "").lower() or "criterion" in (last.content or "").lower():
                for m in reversed(messages):
                    if m.role == "system" and "WORKSPACE_STATE_DATA" in (m.content or ""):
                        raw = (m.content or "").split("\n", 1)[-1]
                        try:
                            ctx = json.loads(raw)
                            opts = ", ".join(ctx.get("options") or [])
                            crits = ", ".join(c.get("name", "") for c in (ctx.get("criteria") or []))
                            return ModelResponse(
                                text=f"Workspace synced: options [{opts}], criteria [{crits}], approval={ctx.get('approval_status')}."
                            )
                        except ValueError:
                            pass

        # Default: call check_inputs for Atlas vs Meridian
        if "compare" in all_user_text or "continue" in all_user_text or "laptop" in all_user_text:
            return ModelResponse(
                text=None,
                tool_calls=[
                    ToolCall(
                        id=f"tc-check-{self.call_count}",
                        name="check_inputs",
                        arguments={
                            "options": ["Atlas", "Meridian"],
                            "criteria": [
                                {"name": "Price", "direction": "lower_is_better"},
                                {"name": "Performance", "direction": "higher_is_better"},
                            ],
                            "values": {
                                "Atlas": {"Price": 1000, "Performance": 80},
                                "Meridian": {"Price": 1500, "Performance": 90},
                            },
                        },
                    )
                ]
            )

        return ModelResponse(text="Scripted E2E assistant ready.")


api_module.create_adapter = lambda *a, **kw: ScriptedE2EAdapter()


if __name__ == "__main__":
    port = int(os.getenv("E2E_PORT", "8011"))
    uvicorn.run(api_module.app, host="127.0.0.1", port=port, log_level="warning")
