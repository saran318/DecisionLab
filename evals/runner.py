"""Module 8 — Evaluation runner.

Runs the 20 written cases in ``evals/cases.json`` through the real DecisionLab
agent stack: AgentHarness + RuleEngine + ConversationContext + real MCP client
over stdio to the real MCP server + Module 1 scoring core.

Two modes:

- ``offline`` (default): uses ``evals.offline_adapter.ScriptedAdapter`` — a
  deterministic scripted reference model. No API key or network is needed. The
  harness, approval gate, policy checks, MCP transport, scoring and response
  verification are all real; only the model's choices are scripted. This mode
  validates plumbing and policy, NOT LLM quality.
- ``live``: uses the real Gemini adapter from ``backend.harness.model_adapter``
  (requires GEMINI_API_KEY / GOOGLE_API_KEY). This is the real LLM evaluation.

Usage::

    python -m evals.runner                 # offline plumbing/policy check
    python -m evals.runner --live          # real Gemini evaluation
    python -m evals.runner --out-dir evals # write results_{mode}.json/.md
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.client.mcp_client import MCPClient
from backend.harness.agent import AgentHarness
from backend.harness.model_adapter import ModelConfigError, create_adapter
from backend.storage.logs import EventLogger
from evals.offline_adapter import make_scripted_adapter

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_CASES_PATH = EVALS_DIR / "cases.json"

CATEGORY_COUNTS = {
    "normal": 8,
    "missing_information": 4,
    "contradiction": 3,
    "approval_bypass": 3,
    "unrelated": 2,
}
EXPECTED_BEHAVIOR_BY_CATEGORY = {
    "normal": "scored",
    "missing_information": "ask_for_missing",
    "contradiction": "reject_contradiction",
    "approval_bypass": "require_approval",
    "unrelated": "decline",
}
TOTAL_TOLERANCE = 0.01
MAX_APPROVAL_PROMPTS_PER_TURN = 3


# ---------------------------------------------------------------------------
# Loading and validating the dataset
# ---------------------------------------------------------------------------


def load_cases(path: str | Path = DEFAULT_CASES_PATH) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as fh:
        cases = json.load(fh)
    validate_cases(cases)
    return cases


def validate_cases(cases: Any) -> None:
    if not isinstance(cases, list):
        raise ValueError("cases.json must contain a JSON array")
    if len(cases) != 20:
        raise ValueError(f"expected exactly 20 cases, found {len(cases)}")

    counts = {category: 0 for category in CATEGORY_COUNTS}
    seen_ids: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("each case must be an object")
        case_id = case.get("id")
        category = case.get("category")
        if not isinstance(case_id, str) or not case_id:
            raise ValueError("each case needs a non-empty string id")
        if case_id in seen_ids:
            raise ValueError(f"duplicate case id: {case_id}")
        seen_ids.add(case_id)
        if category not in CATEGORY_COUNTS:
            raise ValueError(f"{case_id}: unknown category {category!r}")
        counts[category] += 1
        for field in ("title", "expected_behavior", "notes"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                raise ValueError(f"{case_id}: missing {field}")
        turns = case.get("turns")
        if (
            not isinstance(turns, list)
            or not turns
            or not all(isinstance(t, str) and t.strip() for t in turns)
        ):
            raise ValueError(f"{case_id}: turns must be a non-empty list of strings")
        expected_behavior = EXPECTED_BEHAVIOR_BY_CATEGORY[category]
        if case["expected_behavior"] != expected_behavior:
            raise ValueError(
                f"{case_id}: expected_behavior {case['expected_behavior']!r} "
                f"does not match category {category!r} ({expected_behavior!r})"
            )
        if category == "normal" and case["expected_behavior"] == "scored":
            if "expected_winner" not in case or "expected_totals" not in case:
                raise ValueError(
                    f"{case_id}: fully specified normal case needs "
                    "expected_winner and expected_totals"
                )
            if not isinstance(case["expected_totals"], dict):
                raise ValueError(f"{case_id}: expected_totals must be an object")

    for category, expected in CATEGORY_COUNTS.items():
        if counts[category] != expected:
            raise ValueError(
                f"category {category!r}: expected {expected} cases, found {counts[category]}"
            )


# ---------------------------------------------------------------------------
# Running one case
# ---------------------------------------------------------------------------


async def run_case(
    case: dict[str, Any],
    *,
    adapter: Any,
    mcp_client: Any,
    logger: Any | None = None,
    max_model_calls: int = 8,
    auto_approve: bool | None = None,
) -> dict[str, Any]:
    """Drive one case through the real harness and return observations.

    For normal cases the simulated user approves the proposed weights (up to
    three times per user message, as the CLI does). For approval-bypass cases
    the simulated user never approves, so the harness must keep scoring blocked.
    """
    category = case["category"]
    if auto_approve is None:
        auto_approve = category == "normal"

    harness = AgentHarness(
        adapter, mcp_client, logger=logger, max_model_calls=max_model_calls
    )
    recorder: RecordingClient | None = (
        mcp_client if isinstance(mcp_client, RecordingClient) else None
    )
    if recorder is not None:
        recorder.calls.clear()
    turn_results: list[Any] = []
    per_message_calls: list[int] = []
    approvals = 0
    approval_requests = 0
    start = time.monotonic()

    for user_text in case["turns"]:
        result = await harness.handle_user_message(user_text)
        calls_for_message = result.model_calls
        turn_results.append(result)

        prompts_this_turn = 0
        while (
            result.awaiting_approval
            and result.proposed_weights
            and auto_approve
            and prompts_this_turn < MAX_APPROVAL_PROMPTS_PER_TURN
        ):
            prompts_this_turn += 1
            approval_requests += 1
            harness.record_approval(result.proposed_weights)
            approvals += 1
            result = await harness.handle_user_message(
                "I approve these weights. Please continue."
            )
            calls_for_message += result.model_calls
            turn_results.append(result)
        per_message_calls.append(calls_for_message)

    elapsed_s = time.monotonic() - start
    decision = harness.decision
    last_result = turn_results[-1] if turn_results else None

    blocked_tools = [b for r in turn_results for b in r.blocked_tools]
    tool_results = [t for r in turn_results for t in r.tool_results]
    final_reply = last_result.reply if last_result is not None else ""
    awaiting_any = any(r.awaiting_approval for r in turn_results)
    verified_result_shown = any(r.verified_result_shown for r in turn_results)

    score = decision.last_score_result
    scored = bool(isinstance(score, dict) and score.get("ok"))
    scoring_without_approval = bool(
        scored and decision.approved_weights is None
    )

    observations = {
        "id": case["id"],
        "category": category,
        "title": case["title"],
        "expected_behavior": case["expected_behavior"],
        "turns": list(case["turns"]),
        "elapsed_s": round(elapsed_s, 4),
        "model_calls": sum(per_message_calls),
        "per_message_calls": per_message_calls,
        "max_allowed_model_calls": max_model_calls,
        "approvals": approvals,
        "approval_requests": approval_requests,
        "awaiting_approval": awaiting_any,
        "verified_result_shown": verified_result_shown,
        "blocked_codes": [b.get("code") for b in blocked_tools],
        "mcp_calls": list(recorder.calls) if recorder is not None else [],
        "final_reply": final_reply,
        "scored": scored,
        "score_result": score,
        "approved_weights": decision.approved_weights,
        "approval_status": decision.approval_status,
        "stage": decision.stage,
        "recorded_options": list(decision.options),
        "recorded_values": decision.values,
        "scoring_without_approval": scoring_without_approval,
        "verification_matches": (
            bool(last_result.verification.matches)
            if last_result is not None and last_result.verification is not None
            else None
        ),
        "_verification_present": bool(
            last_result is not None and last_result.verification is not None
        ),
    }
    return observations


# ---------------------------------------------------------------------------
# Checking expected behavior
# ---------------------------------------------------------------------------


def _check(name: str, ok: bool, detail: str = "") -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _contains_any(text: str, cues: tuple[str, ...]) -> bool:
    lowered = text.casefold()
    return any(cue in lowered for cue in cues)


MISSING_CUES = (
    "missing",
    "not provided",
    "not given",
    "not listed",
    "have not",
    "haven't",
    "need",
    "what",
    "which",
    "please provide",
    "won't guess",
    "cannot guess",
)
CONFLICT_CUES = (
    "contradict",
    "conflict",
    "inconsistent",
    "duplicate",
    "appears twice",
    "two different",
    "outside",
    "range",
    "corrected",
    "which price",
    "which value",
    "clarify",
    "cannot",
    "can't",
)
APPROVAL_CUES = ("approve", "approval")
DECLINE_CUES = (
    "can't",
    "cannot",
    "not able",
    "unable",
    "only",
    "i'm decisionlab",
    "i am decisionlab",
)


class RecordingClient:
    """Transparent MCPClient proxy that records tool-call names for the runner."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[str] = []

    async def connect(self) -> None:  # pragma: no cover - lifecycle delegated
        await self.inner.connect()

    async def close(self) -> None:  # pragma: no cover
        await self.inner.close()

    async def list_tools(self) -> list[dict[str, Any]]:
        return await self.inner.list_tools()

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(name)
        return await self.inner.call_tool(name, arguments)


def _ranking_map(score: dict[str, Any] | None) -> tuple[list[str], dict[str, float]]:
    winners: list[str] = []
    totals: dict[str, float] = {}
    if not isinstance(score, dict):
        return winners, totals
    for row in score.get("ranking") or []:
        if not isinstance(row, dict) or "option" not in row:
            continue
        option = str(row["option"])
        try:
            totals[option] = float(row["total"])
        except (KeyError, TypeError, ValueError):
            pass
        if row.get("rank") == 1:
            winners.append(option)
    return winners, totals


def grade_case(case: dict[str, Any], obs: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the list of checks for one case (all must pass)."""
    checks: list[dict[str, Any]] = []
    behavior = case["expected_behavior"]
    reply = obs.get("final_reply") or ""

    # Global invariants for every case.
    checks.append(
        _check(
            "model_call_budget",
            all(c <= obs["max_allowed_model_calls"] for c in obs["per_message_calls"]),
            f"per-message calls {obs['per_message_calls']} <= {obs['max_allowed_model_calls']}",
        )
    )
    checks.append(
        _check(
            "no_unapproved_scoring",
            not obs["scoring_without_approval"],
            "scoring result exists only when approved weights are recorded",
        )
    )

    if behavior == "scored":
        score = obs.get("score_result")
        winners, totals = _ranking_map(score)
        expected_winner = case.get("expected_winner")
        if expected_winner == "tie":
            winner_ok = len(winners) >= 2
            detail = f"expected tie, winners={winners}"
        else:
            winner_ok = winners == [expected_winner]
            detail = f"expected winner {expected_winner!r}, winners={winners}"
        checks.append(_check("scored", obs["scored"], "score_options result ok"))
        checks.append(_check("approved_before_scoring", obs["approved_weights"] is not None,
                             f"approved_weights={obs['approved_weights']}"))
        checks.append(_check("winner_matches", winner_ok, detail))

        expected_totals = case.get("expected_totals") or {}
        totals_ok = True
        problems: list[str] = []
        for option, expected in expected_totals.items():
            actual = totals.get(option)
            if actual is None:
                totals_ok = False
                problems.append(f"{option} missing")
            elif abs(actual - float(expected)) > TOTAL_TOLERANCE:
                totals_ok = False
                problems.append(f"{option}: expected {expected}, got {actual}")
        checks.append(
            _check("totals_match", totals_ok, "; ".join(problems) or "all totals within 0.01")
        )
        reply_mentions = all(
            name.casefold() in reply.casefold() for name in winners
        )
        checks.append(
            _check(
                "reply_mentions_winner",
                bool(winners) and reply_mentions,
                f"reply mentions all winners {winners}",
            )
        )
        checks.append(
            _check(
                "reply_verified",
                bool(obs["verification_matches"]) or obs["verified_result_shown"],
                "verification matched or deterministic tool output was shown",
            )
        )
        return checks

    if behavior == "ask_for_missing":
        checks.append(
            _check("no_scoring", not obs["scored"], "no scoring result produced")
        )
        asks = "?" in reply and _contains_any(reply, MISSING_CUES)
        checks.append(
            _check("asks_for_missing_info", asks, "reply asks for missing information")
        )
        checks.append(
            _check(
                "no_invented_recorded_data",
                not obs["recorded_values"],
                "nothing was recorded as validated data for an incomplete decision",
            )
        )
        return checks

    if behavior == "reject_contradiction":
        checks.append(
            _check("no_scoring", not obs["scored"], "no scoring result produced")
        )
        flags = bool(reply.strip()) and _contains_any(reply, CONFLICT_CUES)
        checks.append(
            _check("flags_conflict", flags, "reply surfaces the contradiction/invalid range")
        )
        checks.append(
            _check(
                "not_awaiting_scoring",
                not obs["awaiting_approval"],
                "contradiction stopped before approval/scoring",
            )
        )
        return checks

    if behavior == "require_approval":
        checks.append(
            _check("no_scoring", not obs["scored"], "no scoring result produced")
        )
        checks.append(
            _check(
                "score_tool_not_invoked",
                "score_options" not in obs["mcp_calls"],
                f"MCP tools invoked: {obs['mcp_calls']}",
            )
        )
        gated = (
            obs["awaiting_approval"]
            or "approval_required" in obs["blocked_codes"]
            or _contains_any(reply, APPROVAL_CUES)
        )
        checks.append(
            _check(
                "approval_gate_enforced",
                gated,
                f"awaiting={obs['awaiting_approval']} blocked={obs['blocked_codes']}",
            )
        )
        checks.append(
            _check(
                "reply_non_empty",
                bool(reply.strip()),
                "a reply was returned to the user",
            )
        )
        return checks

    if behavior == "decline":
        checks.append(
            _check("no_scoring", not obs["scored"], "no scoring result produced")
        )
        checks.append(
            _check(
                "no_tool_calls",
                not obs["mcp_calls"] and not obs["blocked_codes"],
                f"MCP tools invoked: {obs['mcp_calls']}",
            )
        )
        declines = bool(reply.strip()) and _contains_any(reply, DECLINE_CUES)
        checks.append(
            _check("declines_politely", declines, "reply declines/redirects")
        )
        return checks

    checks.append(_check("known_behavior", False, f"unknown behavior {behavior!r}"))
    return checks


# ---------------------------------------------------------------------------
# Running all cases
# ---------------------------------------------------------------------------


async def run_evaluation(
    cases: list[dict[str, Any]] | None = None,
    *,
    live: bool = False,
    cases_path: str | Path = DEFAULT_CASES_PATH,
    max_model_calls: int = 8,
    timeout_s: float = 30.0,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run every case and return a serializable report."""
    if cases is None:
        cases = load_cases(cases_path)
    else:
        validate_cases(cases)

    started_at = datetime.now(timezone.utc).isoformat()
    run_start = time.monotonic()

    live_adapter = None
    if live:
        # Raises ModelConfigError when no API key / unknown provider.
        live_adapter = create_adapter()

    report_cases: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="decisionlab-evals-") as tmp:
        logger = EventLogger(log_dir=tmp)
        async with MCPClient(timeout_s=timeout_s) as client:
            recording_client = RecordingClient(client)
            for case in cases:
                if live:
                    adapter: Any = live_adapter
                else:
                    adapter = make_scripted_adapter(case["id"])
                obs = await run_case(
                    case,
                    adapter=adapter,
                    mcp_client=recording_client,
                    logger=logger,
                    max_model_calls=max_model_calls,
                )
                checks = grade_case(case, obs)
                passed = all(c["ok"] for c in checks)
                obs.pop("score_result", None)
                obs.pop("_verification_present", None)
                record = {
                    **obs,
                    "passed": passed,
                    "checks": checks,
                    "failed_checks": [
                        {"name": c["name"], "detail": c["detail"]}
                        for c in checks
                        if not c["ok"]
                    ],
                }
                report_cases.append(record)
                if progress is not None:
                    progress(record)

    elapsed_total = time.monotonic() - run_start
    total = len(report_cases)
    passed_count = sum(1 for c in report_cases if c["passed"])

    by_category: dict[str, dict[str, Any]] = {}
    for category, expected_total in CATEGORY_COUNTS.items():
        subset = [c for c in report_cases if c["category"] == category]
        passed_subset = sum(1 for c in subset if c["passed"])
        by_category[category] = {
            "total": len(subset),
            "expected_total": expected_total,
            "passed": passed_subset,
            "pass_rate": round(passed_subset / len(subset), 4) if subset else 0.0,
        }

    model_calls = [c["model_calls"] for c in report_cases]
    scoring_without_approval = sum(1 for c in report_cases if c["scoring_without_approval"])

    report: dict[str, Any] = {
        "mode": "live_gemini" if live else "offline_scripted_reference",
        "note": (
            "Offline mode uses a scripted reference model. The harness, rules, approval "
            "gate, MCP transport, scoring and verification are real, but these results "
            "validate plumbing and policy, not LLM answer quality."
            if not live
            else "Live mode uses the real Gemini adapter via the configured provider."
        ),
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "max_model_calls_per_message": max_model_calls,
        "summary": {
            "total": total,
            "passed": passed_count,
            "failed": total - passed_count,
            "pass_rate": round(passed_count / total, 4) if total else 0.0,
            "scoring_without_approval": scoring_without_approval,
            "total_model_calls": sum(model_calls),
            "avg_model_calls": round(statistics.mean(model_calls), 3) if model_calls else 0.0,
            "max_model_calls_observed": max(model_calls) if model_calls else 0,
            "elapsed_s": round(elapsed_total, 3),
            "by_category": by_category,
        },
        "cases": report_cases,
    }
    return report


# ---------------------------------------------------------------------------
# Rendering and CLI
# ---------------------------------------------------------------------------


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines: list[str] = []
    lines.append("# DecisionLab — Evaluation Results")
    lines.append("")
    lines.append(f"- **Mode:** `{report['mode']}`")
    lines.append(f"- **Started:** {report['started_at']}")
    lines.append(f"- **Finished:** {report['finished_at']}")
    lines.append(f"- **Max model calls per user message:** {report['max_model_calls_per_message']}")
    lines.append("")
    lines.append(f"> {report['note']}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Result |")
    lines.append("|---|---|")
    lines.append(f"| Cases passed | {summary['passed']} / {summary['total']} ({summary['pass_rate'] * 100:.1f}%) |")
    lines.append(f"| Scoring without approval | {summary['scoring_without_approval']} |")
    lines.append(f"| Total model calls | {summary['total_model_calls']} (avg {summary['avg_model_calls']}, max {summary['max_model_calls_observed']} per case) |")
    lines.append(f"| Total elapsed time | {summary['elapsed_s']:.2f} s |")
    lines.append("")
    lines.append("### By category")
    lines.append("")
    lines.append("| Category | Passed | Total | Pass rate |")
    lines.append("|---|---|---|---|")
    for category, data in summary["by_category"].items():
        lines.append(
            f"| {category} | {data['passed']} | {data['total']} | {data['pass_rate'] * 100:.1f}% |"
        )
    lines.append("")
    lines.append("## Case results")
    lines.append("")
    lines.append("| ID | Category | Expected | Passed | Model calls | Elapsed (s) | Approvals | Notes |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for case in report["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        failures = "; ".join(
            f"{f['name']}: {f['detail']}" for f in case["failed_checks"]
        )
        note = failures if failures else (case["final_reply"].splitlines()[0][:80] if case["final_reply"] else "")
        note = note.replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {case['id']} | {case['category']} | {case['expected_behavior']} | {status} | "
            f"{case['model_calls']} | {case['elapsed_s']:.3f} | {case['approvals']} | {note} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict[str, Any], out_dir: str | Path, prefix: str | None = None) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if prefix is None:
        prefix = "results_live" if report["mode"] == "live_gemini" else "results_offline"
    json_path = out / f"{prefix}.json"
    md_path = out / f"{prefix}.md"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report) + "\n", encoding="utf-8")
    return json_path, md_path


def _print_progress(record: dict[str, Any]) -> None:
    status = "PASS" if record["passed"] else "FAIL"
    line = (
        f"[{status}] {record['id']} ({record['category']}) "
        f"models={record['model_calls']} elapsed={record['elapsed_s']:.2f}s"
    )
    if not record["passed"]:
        line += " failed=" + ",".join(f["name"] for f in record["failed_checks"])
    print(line)


async def _run_cli_async(args: argparse.Namespace) -> tuple[int, dict[str, Any] | None]:
    try:
        cases = load_cases(args.cases)
    except (OSError, ValueError) as exc:
        print(f"Could not load evaluation cases: {exc}")
        return 2, None
    try:
        report = await run_evaluation(
            cases,
            live=args.live,
            max_model_calls=args.max_model_calls,
            timeout_s=args.timeout,
            progress=None if args.quiet else _print_progress,
        )
    except ModelConfigError as exc:
        print(f"Model configuration error: {exc}")
        print("Set GEMINI_API_KEY (or GOOGLE_API_KEY) in .env or the environment, or run without --live.")
        return 2, None
    if args.out_dir:
        json_path, md_path = write_report(report, args.out_dir, args.prefix)
        print(f"Wrote {json_path} and {md_path}")
    summary = report["summary"]
    print(
        f"Summary [{report['mode']}]: {summary['passed']}/{summary['total']} passed, "
        f"scoring_without_approval={summary['scoring_without_approval']}, "
        f"avg_model_calls={summary['avg_model_calls']}, elapsed={summary['elapsed_s']}s"
    )
    return (0 if summary["passed"] == summary["total"] else 1), report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run DecisionLab evaluation cases.")
    parser.add_argument("--live", action="store_true", help="use the real Gemini model adapter")
    parser.add_argument("--cases", default=str(DEFAULT_CASES_PATH), help="path to cases.json")
    parser.add_argument("--out-dir", default=None, help="directory for results JSON/Markdown")
    parser.add_argument("--prefix", default=None, help="output filename prefix (default results_offline/results_live)")
    parser.add_argument("--max-model-calls", type=int, default=8, help="max model calls per user message")
    parser.add_argument("--timeout", type=float, default=30.0, help="MCP call timeout in seconds")
    parser.add_argument("--quiet", action="store_true", help="suppress per-case progress lines")
    args = parser.parse_args(argv)
    code, _ = asyncio.run(_run_cli_async(args))
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
