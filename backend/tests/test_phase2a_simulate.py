"""Phase 2A tests: verified, read-only POST /api/decisions/simulate endpoint."""

from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

import backend.api as api_module

client = TestClient(api_module.app)


def approve_base(decision_id: str = "sim-test-1", options=None, criteria=None, values=None, weights=None) -> dict:
    payload = {
        "decision_id": decision_id,
        "options": options or ["Laptop A", "Laptop B"],
        "criteria": criteria or [
            {"name": "Price", "direction": "lower_is_better"},
            {"name": "Battery", "direction": "higher_is_better"},
        ],
        "values": values or {
            "Laptop A": {"Price": 1000.0, "Battery": 8.0},
            "Laptop B": {"Price": 1500.0, "Battery": 16.0},
        },
        "weights": weights or {"Price": 5.0, "Battery": 5.0},
    }
    resp = client.post("/api/decisions/approve", json=payload)
    assert resp.status_code == 200
    payload["original_revision"] = resp.json()["revision"]
    return payload


def test_simulate_unchanged_inputs_matches_independent_math():
    payload = approve_base("sim-unchanged")
    resp = client.post("/api/decisions/simulate", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["simulated"] is True
    assert body["authoritative"] is False
    assert body["effective_shares"] == {"Price": 50.0, "Battery": 50.0}
    assert body["ranking"][0]["option"] == "Laptop B"
    assert math.isclose(body["ranking"][0]["total"], 83.333333, abs_tol=1e-4)
    assert math.isclose(body["ranking"][1]["total"], 75.0, abs_tol=1e-4)


def test_simulate_weight_adjustment_changes_winner():
    payload = approve_base("sim-weight")
    payload["weights"] = {"Price": 9.0, "Battery": 1.0}
    resp = client.post("/api/decisions/simulate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["ranking"][0]["option"] == "Laptop A"
    assert resp.json()["effective_shares"] == {"Price": 90.0, "Battery": 10.0}


def test_simulate_proportional_scaling_preserves_scores():
    p1 = approve_base("sim-scale")
    p1["weights"] = {"Price": 2.0, "Battery": 3.0}
    p2 = dict(p1)
    p2["weights"] = {"Price": 4.0, "Battery": 6.0}
    r1 = client.post("/api/decisions/simulate", json=p1).json()["ranking"]
    r2 = client.post("/api/decisions/simulate", json=p2).json()["ranking"]
    assert [(x["option"], x["total"]) for x in r1] == [(x["option"], x["total"]) for x in r2]


def test_simulate_decimal_and_max_and_zero_weight_criterion():
    payload = approve_base("sim-dec-max")
    payload["weights"] = {"Price": 10.0, "Battery": 0.0}
    resp = client.post("/api/decisions/simulate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["ranking"][0]["total"] == 100.0

    payload["weights"] = {"Price": 2.5, "Battery": 7.5}
    dresp = client.post("/api/decisions/simulate", json=payload)
    assert dresp.status_code == 200
    assert dresp.json()["effective_shares"] == {"Price": 25.0, "Battery": 75.0}


def test_simulate_tie_creation_and_resolution():
    tied = approve_base("sim-tie")
    tied["weights"] = {"Price": 6.0, "Battery": 4.0}
    r = client.post("/api/decisions/simulate", json=tied)
    assert r.status_code == 200
    assert r.json()["ties"] == [["Laptop A", "Laptop B"]]

    tied["weights"] = {"Price": 5.5, "Battery": 4.5}
    r2 = client.post("/api/decisions/simulate", json=tied)
    assert r2.status_code == 200
    assert r2.json()["ties"] == []
    assert r2.json()["ranking"][0]["option"] == "Laptop B"


def test_simulate_value_and_combined_adjustments():
    payload = approve_base("sim-val")
    payload["values"]["Laptop A"]["Battery"] = 16.0
    payload["weights"] = {"Price": 4.0, "Battery": 6.0}
    resp = client.post("/api/decisions/simulate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["ranking"][0]["option"] == "Laptop A"
    assert resp.json()["ranking"][0]["total"] == 100.0


def test_simulate_single_criterion_supported():
    payload = approve_base(
        "sim-single",
        options=["X", "Y"],
        criteria=[{"name": "Speed", "direction": "higher_is_better"}],
        values={"X": {"Speed": 10}, "Y": {"Speed": 20}},
        weights={"Speed": 5.0},
    )
    resp = client.post("/api/decisions/simulate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["ranking"][0]["option"] == "Y"


def test_simulate_rejects_missing_unknown_and_stale_original_reference():
    payload = approve_base("sim-ref-check")

    # Missing/empty original_revision -> 422
    missing = dict(payload)
    missing["original_revision"] = ""
    assert client.post("/api/decisions/simulate", json=missing).status_code == 422

    # Unknown / unapproved decision_id -> 409
    unknown = dict(payload)
    unknown["decision_id"] = "never-approved-id"
    assert client.post("/api/decisions/simulate", json=unknown).status_code == 409

    # Stale original_revision -> 409
    stale = dict(payload)
    stale["original_revision"] = "deadbeef00000000"
    assert client.post("/api/decisions/simulate", json=stale).status_code == 409


def test_simulate_rejects_modified_options_criteria_or_directions():
    payload = approve_base("sim-shape-lock")

    bad_opts = dict(payload)
    bad_opts["options"] = ["Laptop A", "Laptop C"]
    assert client.post("/api/decisions/simulate", json=bad_opts).status_code == 422

    bad_dir = dict(payload)
    bad_dir["criteria"] = [
        {"name": "Price", "direction": "higher_is_better"},
        {"name": "Battery", "direction": "higher_is_better"},
    ]
    assert client.post("/api/decisions/simulate", json=bad_dir).status_code == 422

    bad_crit = dict(payload)
    bad_crit["criteria"] = [{"name": "Price", "direction": "lower_is_better"}]
    assert client.post("/api/decisions/simulate", json=bad_crit).status_code == 422


@pytest.mark.parametrize(
    "mutator",
    [
        lambda p: p.__setitem__("weights", {"Price": 0.0, "Battery": 0.0}),
        lambda p: p.__setitem__("weights", {"Price": -1.0, "Battery": 5.0}),
        lambda p: p["values"]["Laptop A"].__setitem__("Price", 0.0),
        lambda p: p["values"]["Laptop A"].__setitem__("Price", -5.0),
        lambda p: p["values"]["Laptop A"].pop("Battery"),
        lambda p: p.__setitem__("decision_id", "../escape"),
    ],
)
def test_simulate_rejects_invalid_inputs(mutator):
    payload = approve_base("sim-invalid")
    mutator(payload)
    resp = client.post("/api/decisions/simulate", json=payload)
    assert resp.status_code == 422


def test_simulate_is_read_only_and_preserves_original_approval(monkeypatch, tmp_path):
    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    monkeypatch.setattr(
        api_module,
        "create_adapter",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("AI adapter must never be called during simulate")),
    )

    payload = approve_base("sim-ro-preserve")
    orig_rev = payload["original_revision"]
    sim_payload = dict(payload)
    sim_payload["weights"] = {"Price": 9.0, "Battery": 1.0}

    resp = client.post("/api/decisions/simulate", json=sim_payload)
    assert resp.status_code == 200
    assert api_module._approved_weights["sim-ro-preserve"] == {"Price": 5.0, "Battery": 5.0}
    assert api_module._approved_revisions["sim-ro-preserve"] == orig_rev
    assert list(tmp_path.glob("*.json")) == []

    # Authoritative score with simulated weights must still be rejected (409)
    assert client.post("/api/decisions/score", json=sim_payload).status_code == 409
