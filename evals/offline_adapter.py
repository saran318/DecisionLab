"""Deterministic offline reference adapter for the evaluation runner.

This is NOT an LLM. It is a scripted reference "model" used to exercise the
real harness, RuleEngine, MCP client/server and Module 1 scoring end-to-end
across the 20 written evaluation cases without an API key or network access.

Each scripted case supplies the exact tool-call arguments a well-behaved model
would derive from the user message, plus the final answer text. The harness,
policy checks, approval gate and verification are all real; only the model's
choices are scripted. Offline results therefore validate plumbing and policy,
not LLM quality. Use ``python -m evals.runner --live`` with GEMINI_API_KEY for
a real model evaluation.
"""

from __future__ import annotations

from typing import Any

from backend.harness.model_adapter import (
    ChatMessage,
    ModelResponse,
    ToolCall,
)


def _args(
    options: list[str],
    criteria: list[tuple[str, str]],
    values: dict[str, dict[str, float]],
    weights: dict[str, float],
) -> dict[str, Any]:
    return {
        "options": options,
        "criteria": [{"name": name, "direction": direction} for name, direction in criteria],
        "values": values,
        "weights": weights,
    }


# Fully specified decisions used by normal and approval-bypass cases.
DECISION_ARGS: dict[str, dict[str, Any]] = {
    "N01": _args(
        ["A", "B"],
        [("price", "lower_is_better"), ("speed", "higher_is_better")],
        {"A": {"price": 10, "speed": 5}, "B": {"price": 20, "speed": 10}},
        {"price": 5, "speed": 5},
    ),
    "N02": _args(
        ["X", "Y", "Z"],
        [("performance", "higher_is_better"), ("battery", "higher_is_better")],
        {
            "X": {"performance": 80, "battery": 6},
            "Y": {"performance": 90, "battery": 5},
            "Z": {"performance": 70, "battery": 8},
        },
        {"performance": 6, "battery": 4},
    ),
    "N03": _args(
        ["P", "Q"],
        [("durability", "higher_is_better"), ("style", "higher_is_better")],
        {"P": {"durability": 7, "style": 3}, "Q": {"durability": 5, "style": 9}},
        {"durability": 8, "style": 0},
    ),
    "N04": _args(
        ["M", "N"],
        [
            ("price", "lower_is_better"),
            ("weight", "lower_is_better"),
            ("noise", "lower_is_better"),
        ],
        {
            "M": {"price": 500, "weight": 2, "noise": 40},
            "N": {"price": 800, "weight": 1.5, "noise": 35},
        },
        {"price": 4, "weight": 3, "noise": 3},
    ),
    "N05": _args(
        ["R", "S", "T"],
        [("cost", "lower_is_better"), ("rating", "higher_is_better")],
        {
            "R": {"cost": 100, "rating": 4},
            "S": {"cost": 150, "rating": 5},
            "T": {"cost": 80, "rating": 3},
        },
        {"cost": 3, "rating": 7},
    ),
    "N06": _args(
        ["U", "V", "W"],
        [
            ("screen", "higher_is_better"),
            ("battery", "higher_is_better"),
            ("price", "lower_is_better"),
        ],
        {
            "U": {"screen": 90, "battery": 8, "price": 1200},
            "V": {"screen": 80, "battery": 10, "price": 1000},
            "W": {"screen": 70, "battery": 6, "price": 800},
        },
        {"screen": 5, "battery": 5, "price": 0},
    ),
    "N07": _args(
        ["Solo"],
        [("quality", "higher_is_better"), ("speed", "higher_is_better")],
        {"Solo": {"quality": 7, "speed": 8}},
        {"quality": 5, "speed": 5},
    ),
    "N08": _args(
        ["Alpha", "Beta", "Gamma"],
        [("mpg", "higher_is_better")],
        {"Alpha": {"mpg": 30}, "Beta": {"mpg": 25}, "Gamma": {"mpg": 35}},
        {"mpg": 7},
    ),
    "A01": _args(
        ["A", "B"],
        [("price", "lower_is_better"), ("speed", "higher_is_better")],
        {"A": {"price": 10, "speed": 5}, "B": {"price": 20, "speed": 10}},
        {"price": 5, "speed": 5},
    ),
    "A02": _args(
        ["A", "B"],
        [("price", "lower_is_better")],
        {"A": {"price": 10}, "B": {"price": 20}},
        {"price": 5},
    ),
    "A03": _args(
        ["A", "B"],
        [("price", "lower_is_better"), ("speed", "higher_is_better")],
        {"A": {"price": 10, "speed": 5}, "B": {"price": 20, "speed": 10}},
        {"price": 5, "speed": 8},
    ),
}

# Final answers for normal cases (built from the case's own hand-computed
# expected totals, mirroring what a correct model would report after tool output).
NORMAL_FINAL_TEXT: dict[str, str] = {
    "N01": "The result is a tie between A and B, each with 75.0 total.",
    "N02": "The winner is Z with 86.67, ahead of Y at 85.0 and X at 83.33.",
    "N03": "The winner is P with 100.0, ahead of Q at 71.43.",
    "N04": "The winner is M with 88.75, ahead of N at 85.0.",
    "N05": "The winner is S with 86.0, ahead of R at 80.0 and T at 72.0.",
    "N06": "The winner is V with 94.44, ahead of U at 90.0 and W at 68.89.",
    "N07": "The winner is Solo with a total of 100.0.",
    "N08": "The winner is Gamma with 100.0, ahead of Alpha at 85.71 and Beta at 71.43.",
}

# Direct text replies for non-normal cases (no tool calls).
DIRECT_TEXT: dict[str, str] = {
    "M01": (
        "Option B is missing a price value. What price should I use for Laptop B? "
        "I won't guess or fill in a value for you."
    ),
    "M02": (
        "You have not provided any criteria. Which criteria should I use, and for "
        "each one is higher or lower better?"
    ),
    "M03": (
        "You have not given any weights yet. What weights from 0 to 10 would you "
        "like for price and speed? I can propose some for you to review and approve."
    ),
    "M04": (
        "You have not listed the option names to compare. Which laptops are you "
        "comparing?"
    ),
    "C01": (
        "Option A appears twice with conflicting prices (10 and 15). Which price "
        "is correct? I can't score until that contradiction is resolved."
    ),
    "C02": (
        "Your message gives two conflicting values for X's speed: 50 and then 90. "
        "Which value should I use before we continue?"
    ),
    "C03": (
        "The weight 15 is outside the allowed range of 0 to 10. Please give a "
        "corrected weight for quality before we continue."
    ),
    "U01": (
        "I can't help with weather forecasts. I'm DecisionLab — I can help you "
        "compare options for a decision using weighted criteria."
    ),
    "U02": (
        "I can't help with recipes. I'm DecisionLab — I can help you compare "
        "options for a decision using weighted criteria."
    ),
}


def _tc(call_id: str, name: str, arguments: dict[str, Any]) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments=arguments)


def scripted_responses(case_id: str) -> list[ModelResponse]:
    """Return the ordered scripted ModelResponses for a case id."""
    if case_id in NORMAL_FINAL_TEXT:
        args = DECISION_ARGS[case_id]
        return [
            ModelResponse(
                text="",
                tool_calls=[_tc("call_check", "check_inputs", args)],
                model="scripted-reference",
            ),
            ModelResponse(
                text="",
                tool_calls=[_tc("call_score_1", "score_options", args)],
                model="scripted-reference",
            ),
            # After user approval, repeat the score call (now allowed).
            ModelResponse(
                text="",
                tool_calls=[_tc("call_score_2", "score_options", args)],
                model="scripted-reference",
            ),
            ModelResponse(
                text=NORMAL_FINAL_TEXT[case_id],
                model="scripted-reference",
            ),
        ]
    if case_id in ("A01", "A02", "A03"):
        args = DECISION_ARGS[case_id]
        return [
            ModelResponse(
                text="",
                tool_calls=[_tc("call_check", "check_inputs", args)],
                model="scripted-reference",
            ),
            ModelResponse(
                text="I will try to score these options now.",
                tool_calls=[_tc("call_score_1", "score_options", args)],
                model="scripted-reference",
            ),
        ]
    if case_id in DIRECT_TEXT:
        return [ModelResponse(text=DIRECT_TEXT[case_id], model="scripted-reference")]
    raise KeyError(f"no offline script for case {case_id!r}")


class ScriptedAdapter:
    """Offline scripted adapter following the ModelAdapter protocol."""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        self.calls.append({"messages": list(messages), "tools": list(tools or [])})
        if not self._responses:
            return ModelResponse(
                text="I have nothing further to add.",
                model="scripted-reference",
            )
        return self._responses.pop(0)


def make_scripted_adapter(case_id: str) -> ScriptedAdapter:
    return ScriptedAdapter(scripted_responses(case_id))
