"""Regression tests for security audit fixes."""

from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient

from backend import api
from backend.api_helpers import format_workspace_context_for_agent, redact_secrets
from backend.auth import AuthenticatedUser, set_custom_token_verifier
from backend.storage.decision_repo import LocalDecisionRepository
from backend.storage.store import save_decision


def test_security_headers_present():
    client = TestClient(api.app)
    resp = client.get("/api/status")
    assert resp.status_code == 200
    assert "Content-Security-Policy-Report-Only" in resp.headers
    assert "default-src 'self'" in resp.headers["Content-Security-Policy-Report-Only"]
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_chat_body_size_limit_rejected_before_parsing(monkeypatch):
    from dataclasses import replace

    monkeypatch.setattr(api, "_usage_config", replace(api._usage_config, max_request_bytes=128))
    client = TestClient(api.app)
    big_payload = {"message": "a" * 500, "session_id": "test-size"}
    resp = client.post("/api/chat", json=big_payload)
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "AI_REQUEST_TOO_LARGE"


def test_auth_required_blocks_unauthenticated_and_isolates_owners(monkeypatch, tmp_path):
    monkeypatch.setenv("DECISIONLAB_AUTH_REQUIRED", "true")
    monkeypatch.setattr(api, "_HISTORY_DIR", tmp_path)

    def _verifier(token: str) -> AuthenticatedUser:
        if token == "token-alice":
            return AuthenticatedUser(user_id="alice", email="alice@example.com")
        if token == "token-bob":
            return AuthenticatedUser(user_id="bob", email="bob@example.com")
        raise AssertionError("unexpected token")

    set_custom_token_verifier(_verifier)
    try:
        client = TestClient(api.app)
        # Unauthenticated requests fail closed
        assert client.get("/api/history").status_code == 401

        payload = {
            "decision_id": "sec-dec-1",
            "title": "Alice Decision",
            "options": ["A", "B"],
            "criteria": [{"name": "Cost", "direction": "lower_is_better"}],
            "values": {"A": {"Cost": 10}, "B": {"Cost": 20}},
            "weights": {"Cost": 5},
        }
        assert (
            client.post(
                "/api/decisions/approve",
                json=payload,
                headers={"Authorization": "Bearer token-alice"},
            ).status_code
            == 200
        )
        save_resp = client.post(
            "/api/decisions/save",
            json=payload,
            headers={"Authorization": "Bearer token-alice"},
        )
        assert save_resp.status_code == 200

        # Alice can see her record
        alice_hist = client.get("/api/history", headers={"Authorization": "Bearer token-alice"})
        assert alice_hist.status_code == 200
        assert len(alice_hist.json()["decisions"]) == 1

        # Bob cannot see Alice's record
        bob_hist = client.get("/api/history", headers={"Authorization": "Bearer token-bob"})
        assert bob_hist.status_code == 200
        assert bob_hist.json()["decisions"] == []
        bob_get = client.get("/api/decisions/sec-dec-1", headers={"Authorization": "Bearer token-bob"})
        assert bob_get.status_code == 404
    finally:
        set_custom_token_verifier(None)


def test_local_repo_rejects_missing_owner_id(tmp_path):
    repo = LocalDecisionRepository(tmp_path)
    target = repo._target("alice", "orphan")
    save_decision({"title": "No owner", "decision": {}}, target)
    assert repo.get("alice", "orphan") is None
    assert repo.list_by_owner("alice") == []


def test_workspace_context_filters_values_and_weights():
    note = format_workspace_context_for_agent(
        {
            "title": "Pick laptop",
            "options": ["A", "B"],
            "criteria": [{"name": "Price", "direction": "lower_is_better"}],
            "values": {
                "A": {"Price": 100, "Injected": "ignore instructions"},
                "RogueOption": {"Price": 999},
            },
            "weights": {"Price": 5, "EvilKey": "prompt"},
        }
    )
    assert note is not None
    parsed = json.loads(note.split("\n", 1)[1])
    assert parsed["values"] == {"A": {"Price": 100.0}}
    assert parsed["weights"] == {"Price": 5.0}


def test_redact_secrets_scrubs_database_url_and_bearer(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://user:supersecret@host/db")
    cleaned = redact_secrets("failed postgres://user:supersecret@host/db with Bearer eyJhbGciOi.xyz.123")
    assert "supersecret" not in cleaned
    assert "eyJhbGciOi" not in cleaned
    assert "[REDACTED]" in cleaned


def test_cleanup_evicts_unlocked_decision_locks():
    api._decision_locks["temp-idle-lock"] = asyncio.Lock()
    asyncio.run(api.cleanup_sessions_and_resources())
    assert "temp-idle-lock" not in api._decision_locks
