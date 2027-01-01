"""MCP server for DecisionLab Module 2 — Scoring Engine tools.

Registers three tools that delegate validation and math to Module 1:
  • check_inputs   — validate options/criteria/values, optionally weights
  • score_options  — rank options and detect ties (uses rank_options from Module 1)
  • find_flip_points — compute weight-change flip points (uses Module 1 find_flip_points)

Entry point: python -m backend.server.mcp_server (stdio transport).
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional, Dict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools import Tool
from mcp.types import TextContent

from backend.models.schemas import (
    Criterion,
    Decision,
    DecisionValidationError,
    find_problems,
    validate,
)
from backend.core.scoring import rank_options, detect_ties
from backend.core.flip_points import find_flip_points as _module_find_flip_points


# ---------------------------------------------------------------------------
# Tool: check_inputs
# Input: options (list[str]), criteria (list[dict[name, direction]]), values (dict[option][criterion->value]),
#        weights (optional dict[criterion->float]).
# Behaviour:
#   • If weights provided → validate full Decision.
#   • If weights omitted → build Decision with placeholder weights 1.0 per criterion;
#     only option/criterion/value problems are reported.
#   • pydantic.ValidationError → one problem string per error.
# Output:
#   Valid:      {"ok": true, "ready": true,  "problems": []}
#   Invalid:    {"ok": true, "ready": false, "problems": ["...", "..."]}
#   Malformed:  {"ok": false, "error": {"code": "invalid_request", "message": "..."}}
# ---------------------------------------------------------------------------


async def _check_inputs(
    options: list[str],
    criteria: list[dict[str, str]],
    values: dict[str, dict[str, float]],
    weights: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Delegate to Module 1 Decision/find_problems."""
    crit_names = [c["name"] for c in criteria]
    crit_dirs: dict[str, str] = {c["name"]: c.get("direction", "higher_is_better") for c in criteria}

    criterion_objs = [Criterion(name=name, direction=crit_dirs[name]) for name in crit_names]

    # Build weights dict
    if weights is not None:
        wdict = dict(weights)  # already dict[str, float]
    else:
        # Placeholder weights that pass the [0.0, 10.0] range check
        wdict = {c.name: 1.0 for c in criterion_objs}

    # Build values dict
    values_dict: dict[str, dict[str, float]] = {}
    for opt, row in values.items():
        values_dict[opt] = {k: float(v) for k, v in row.items()}

    try:
        decision = Decision(
            options=options,
            criteria=criterion_objs,
            values=values_dict,
            weights=wdict,
        )
    except Exception as exc:
        # pydantic.ValidationError → convert each error to a problem string
        problems: list[str] = []
        # exc may be a ValidationError with .errors() list
        if hasattr(exc, "errors"):
            for err in exc.errors():
                msg = err.get("msg", str(err))
                problems.append(msg)
        if not problems:
            problems.append(str(exc))
        return {"ok": True, "ready": False, "problems": problems}

    problems = find_problems(decision)
    if problems:
        return {"ok": True, "ready": False, "problems": problems}
    return {"ok": True, "ready": True, "problems": []}


# ---------------------------------------------------------------------------
# Tool: score_options
# Input: options, criteria, values, weights (all required).
# Behaviour: build Decision, call Module 1 rank_options(decision) and detect_ties.
# Output: {"ok": true, "ranking": [...], "ties": [[...], ...]}
# ---------------------------------------------------------------------------


async def _score_options(
    options: list[str],
    criteria: list[dict[str, str]],
    values: dict[str, dict[str, float]],
    weights: dict[str, float],
) -> dict[str, Any]:
    """Delegate to Module 1 rank_options / detect_ties."""
    crit_names = [c["name"] for c in criteria]
    crit_dirs: dict[str, str] = {c["name"]: c.get("direction", "higher_is_better") for c in criteria}

    criterion_objs = [Criterion(name=name, direction=crit_dirs[name]) for name in crit_names]

    values_dict: dict[str, dict[str, float]] = {opt: {k: float(v) for k, v in row.items()} for opt, row in values.items()}
    weights_dict: dict[str, float] = dict(weights)  # ensure float values

    try:
        decision = Decision(
            options=options,
            criteria=criterion_objs,
            values=values_dict,
            weights=weights_dict,
        )
    except Exception as exc:
        return {"ok": False, "error": {"code": "validation_error", "message": str(exc)}}

    try:
        validate(decision)  # raises DecisionValidationError if invalid
    except DecisionValidationError as e:
        return {"ok": False, "error": {"code": "validation_error", "message": "; ".join(e.args[0].split("; "))}}

    # --- Module 1 ranking (do NOT rebuild from calculate_scores) ---
    ranking = rank_options(decision)  # list[OptionScore], sorted DESC, rank filled
    ties = detect_ties(ranking)  # list[list[str]]

    # ranking is already sorted DESC with 1-based rank; return as-is
    ranking_list: list[dict[str, Any]] = [
        {"option": s.option, "rank": s.rank, "total": round(s.total, 6), "normalized": s.normalized}
        for s in ranking
    ]

    return {"ok": True, "ranking": ranking_list, "ties": [list(g) for g in ties]}


# ---------------------------------------------------------------------------
# Tool: find_flip_points
# Input: options, criteria, values, weights (all required).
# Behaviour: build Decision, call Module 1 find_flip_points(decision).
#   The Module 1 function returns list[FlipPoint] in criteria order.
# Output: {"ok": true, "flip_points": [{criterion, direction, current_weight, new_weight, change, old_winners, new_winners}, ...]}
# ---------------------------------------------------------------------------


async def _find_flip_points(
    options: list[str],
    criteria: list[dict[str, str]],
    values: dict[str, dict[str, float]],
    weights: dict[str, float],
) -> dict[str, Any]:
    """Delegate to Module 1 find_flip_points(decision)."""
    crit_names = [c["name"] for c in criteria]
    crit_dirs: dict[str, str] = {c["name"]: c.get("direction", "higher_is_better") for c in criteria}

    criterion_objs = [Criterion(name=name, direction=crit_dirs[name]) for name in crit_names]

    values_dict: dict[str, dict[str, float]] = {opt: {k: float(v) for k, v in row.items()} for opt, row in values.items()}
    weights_dict: dict[str, float] = dict(weights)

    try:
        decision = Decision(
            options=options,
            criteria=criterion_objs,
            values=values_dict,
            weights=weights_dict,
        )
    except Exception as exc:
        return {"ok": False, "error": {"code": "validation_error", "message": str(exc)}}

    try:
        validate(decision)
    except DecisionValidationError as e:
        return {"ok": False, "error": {"code": "validation_error", "message": "; ".join(e.args[0].split("; "))}}

    # Module 1 returns list[FlipPoint] in criteria order
    flip_points = _module_find_flip_points(decision)

    result_entries: list[dict[str, Any]] = []
    for fp in flip_points:
        result_entries.append({
            "criterion": fp.criterion,
            "direction": fp.direction,
            "current_weight": fp.current_weight,
            "new_weight": fp.new_weight,
            "change": fp.change,
            "old_winners": fp.old_winners,
            "new_winners": fp.new_winners,
        })

    return {"ok": True, "flip_points": result_entries}


# ---------------------------------------------------------------------------
# Tool registration — Tool.from_function infers the JSON Schema from the
# wrapper function's type-annotated signature.  No explicit `parameters` dict.
# ---------------------------------------------------------------------------

def _make_tool_check_inputs() -> Tool:
    return Tool.from_function(
        fn=_check_inputs,
        name="check_inputs",
        title="Check decision inputs",
        description=(
            "Validate decision options, criteria, values and optional weights. "
            "Returns ok/ready status and problem strings if invalid."
        ),
    )


def _make_tool_score_options() -> Tool:
    return Tool.from_function(
        fn=_score_options,
        name="score_options",
        title="Score decision options",
        description=(
            "Calculate scores, ranking and ties for a decision. "
            "Builds a Decision and delegates to Module 1 scoring functions."
        ),
    )


def _make_tool_find_flip_points() -> Tool:
    return Tool.from_function(
        fn=_find_flip_points,
        name="find_flip_points",
        title="Find flip points",
        description=(
            "Compute the smallest weight change per criterion that would alter "
            "the winner. Returns one FlipPoint per criterion."
        ),
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

async def _run_server() -> None:
    """Run the MCP server with stdio transport, registering the three tools."""
    server = MCPServer(
        name="decisionlab",
        version="1.0.0",
        title="DecisionLab Scoring Engine",
        description="Module 2 — Scoring Engine MCP tools",
        tools=[
            _make_tool_check_inputs(),
            _make_tool_score_options(),
            _make_tool_find_flip_points(),
        ],
    )

    await server.run_stdio_async()


def main() -> None:
    """Entry point: python -m backend.server.mcp_server."""
    asyncio.run(_run_server())


if __name__ == "__main__":
    main()