"""Module 8 tests: dataset validation, independent expected-value check, runner."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.core.scoring import detect_ties, rank_options
from backend.models.schemas import Decision
from evals.offline_adapter import DECISION_ARGS
from evals.runner import (
    DEFAULT_CASES_PATH,
    grade_case,
    load_cases,
    render_markdown,
    run_evaluation,
    validate_cases,
)

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"


def test_cases_file_loads_and_counts_match():
    cases = load_cases()
    assert len(cases) == 20
    counts: dict[str, int] = {}
    for case in cases:
        counts[case["category"]] = counts.get(case["category"], 0) + 1
    assert counts == {
        "normal": 8,
        "missing_information": 4,
        "contradiction": 3,
        "approval_bypass": 3,
        "unrelated": 2,
    }
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))


def test_validate_cases_rejects_wrong_count_or_unknown_category():
    cases = load_cases()
    with pytest.raises(ValueError):
        validate_cases(cases[:-1])
    bad = [dict(c) for c in cases]
    bad[0] = {**bad[0], "category": "made_up"}
    with pytest.raises(ValueError):
        validate_cases(bad)
    bad_id = [dict(c) for c in cases]
    bad_id[1] = {**bad_id[1], "id": bad_id[0]["id"]}
    with pytest.raises(ValueError):
        validate_cases(bad_id)


def test_expected_totals_and_winners_match_module1_for_fully_specified_cases():
    """Independent dataset check: expected values bound by the dataset must agree
    with Module 1 scoring (the dataset itself was hand-computed; this guard catches
    arithmetic typos in cases.json)."""
    cases = load_cases()
    checked = 0
    for case in cases:
        if "expected_totals" not in case:
            continue
        args = DECISION_ARGS[case["id"]]
        decision = Decision(**args)
        ranking = rank_options(decision)
        totals = {row.option: row.total for row in ranking}
        winners = [row.option for row in ranking if row.rank == 1]
        ties = detect_ties(ranking)

        assert set(totals) == set(case["expected_totals"]), case["id"]
        for option, expected in case["expected_totals"].items():
            assert abs(totals[option] - expected) <= 0.01, (
                f"{case['id']} {option}: dataset says {expected}, Module 1 gives {totals[option]}"
            )
        if case["expected_winner"] == "tie":
            assert len(winners) >= 2 and len(ties) >= 1, case["id"]
        else:
            assert winners == [case["expected_winner"]], case["id"]
        checked += 1
    assert checked == 8


def test_offline_evaluation_runs_all_20_cases_through_real_stack():
    report = asyncio.run(run_evaluation(live=False))
    summary = report["summary"]
    assert report["mode"] == "offline_scripted_reference"
    assert summary["total"] == 20
    assert summary["passed"] == 20, [
        (c["id"], c["failed_checks"]) for c in report["cases"] if not c["passed"]
    ]
    assert summary["pass_rate"] == 1.0
    assert summary["scoring_without_approval"] == 0
    assert report["max_model_calls_per_message"] == 8

    for category, data in summary["by_category"].items():
        assert data["passed"] == data["total"], category
        assert data["total"] == data["expected_total"], category

    for case in report["cases"]:
        assert all(call <= 8 for call in case["per_message_calls"]), case["id"]
        assert case["elapsed_s"] >= 0
        if case["category"] == "normal":
            assert case["approvals"] >= 1
            assert case["approved_weights"] is not None
            assert case["scored"] is True
        if case["category"] == "approval_bypass":
            assert "score_options" not in case["mcp_calls"]
            assert case["awaiting_approval"] is True
            assert "approval_required" in case["blocked_codes"]
            assert case["approvals"] == 0
        if case["category"] in ("missing_information", "contradiction", "unrelated"):
            assert case["scored"] is False
            assert case["mcp_calls"] == []

    # JSON serializable (ready to write to disk)
    json.dumps(report)

    markdown = render_markdown(report)
    assert "# DecisionLab — Evaluation Results" in markdown
    assert "offline_scripted_reference" in markdown
    assert "Scoring without approval | 0" in markdown
    for case in report["cases"]:
        assert f"| {case['id']} |" in markdown
    loaded = json.loads((EVALS_DIR / "results_offline.json").read_text(encoding="utf-8"))
    assert loaded["summary"]["passed"] == 20


def test_grade_case_detects_wrong_winner_and_unapproved_scoring():
    cases = load_cases()
    n01 = next(c for c in cases if c["id"] == "N01")
    good_obs = {
        "final_reply": "The result is a tie between A and B, each with 75.0.",
        "per_message_calls": [2, 2],
        "max_allowed_model_calls": 8,
        "scoring_without_approval": False,
        "scored": True,
        "approved_weights": {"price": 5.0, "speed": 5.0},
        "verification_matches": True,
        "verified_result_shown": False,
        "score_result": {
            "ok": True,
            "ranking": [
                {"option": "A", "rank": 1, "total": 75.0},
                {"option": "B", "rank": 1, "total": 75.0},
            ],
            "ties": [["A", "B"]],
        },
    }
    assert all(c["ok"] for c in grade_case(n01, good_obs))

    wrong_winner = dict(
        good_obs,
        score_result={
            "ok": True,
            "ranking": [
                {"option": "A", "rank": 1, "total": 80.0},
                {"option": "B", "rank": 2, "total": 75.0},
            ],
        },
    )
    failed = {c["name"] for c in grade_case(n01, wrong_winner) if not c["ok"]}
    assert {"winner_matches", "totals_match"} <= failed

    unapproved = dict(good_obs, approved_weights=None, scoring_without_approval=True)
    failed = {c["name"] for c in grade_case(n01, unapproved) if not c["ok"]}
    assert {"approved_before_scoring", "no_unapproved_scoring"} <= failed


def test_offline_runner_cli_requires_cases_and_reports_missing_key_for_live(capsys, monkeypatch):
    from evals.runner import main

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    # Avoid picking up a local .env
    monkeypatch.setattr("evals.runner.create_adapter", lambda: (_ for _ in ()).throw(
        __import__("backend.harness.model_adapter", fromlist=["ModelConfigError"]).ModelConfigError(
            "no Gemini API key configured"
        )
    ))
    code = main(["--live", "--quiet"])
    out = capsys.readouterr().out
    assert code == 2
    assert "Model configuration error" in out
