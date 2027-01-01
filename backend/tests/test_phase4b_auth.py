"""Phase 4B offline tests: JWT auth verification, owner-isolated storage & AI usage."""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.auth import (
    AuthConfig,
    AuthenticatedUser,
    AuthVerificationError,
    get_current_user,
    set_custom_token_verifier,
    verify_bearer_token,
)
from backend.storage.decision_repo import LocalDecisionRepository
from backend.storage.store import StorageError
from backend.storage.usage import UsageConfig, UsageLimitError, UsageTracker


def test_auth_required_rejects_missing_and_empty_bearer():
    cfg = AuthConfig(auth_required=True, aws_region="us-east-1", user_pool_id="us-east-1_abc", app_client_id="cid")
    with pytest.raises(AuthVerificationError) as exc:
        verify_bearer_token(None, config=cfg)
    assert exc.value.status_code == 401
    assert exc.value.code == "AUTH_REQUIRED"

    with pytest.raises(AuthVerificationError) as exc2:
        verify_bearer_token("Bearer   ", config=cfg)
    assert exc2.value.status_code == 401


def test_auth_fails_closed_when_required_and_unconfigured():
    cfg = AuthConfig(auth_required=True)
    with pytest.raises(AuthVerificationError) as exc:
        verify_bearer_token("Bearer some.jwt.token", config=cfg)
    assert exc.value.status_code == 503
    assert exc.value.code == "AUTH_NOT_CONFIGURED"


def test_auth_dependency_with_injected_verifier():
    def fake_verifier(token: str) -> AuthenticatedUser:
        if token == "valid-a":
            return AuthenticatedUser(user_id="user-a", email="a@example.com")
        if token == "expired":
            raise AuthVerificationError(401, "TOKEN_EXPIRED", "Expired")
        raise AuthVerificationError(401, "INVALID_TOKEN", "Invalid")

    set_custom_token_verifier(fake_verifier)
    try:
        mini = FastAPI()

        @mini.get("/me")
        def me(user: AuthenticatedUser = Depends(get_current_user)):
            return {"user_id": user.user_id, "email": user.email}

        c = TestClient(mini)
        assert c.get("/me", headers={"Authorization": "Bearer valid-a"}).json()["user_id"] == "user-a"
        assert c.get("/me", headers={"Authorization": "Bearer expired"}).status_code == 401
        assert c.get("/me", headers={"Authorization": "Bearer bad"}).status_code == 401
    finally:
        set_custom_token_verifier(None)


def test_local_owner_repo_isolates_users_and_handles_conflicts(tmp_path):
    repo = LocalDecisionRepository(tmp_path)
    rec_a = {
        "title": "User A Laptop",
        "revision": "rev-1",
        "created_at": "2026-12-29T00:00:00Z",
        "updated_at": "2026-12-29T00:00:00Z",
        "decision": {"options": ["X", "Y"]},
    }
    saved = repo.save("user-a", "same-id", rec_a)
    assert saved["owner_id"] == "user-a"

    # User A can retrieve and list
    assert repo.get("user-a", "same-id")["title"] == "User A Laptop"
    assert len(repo.list_by_owner("user-a")) == 1

    # User B cannot read or see User A's record, and same decision_id stays isolated
    assert repo.get("user-b", "same-id") is None
    assert repo.list_by_owner("user-b") == []
    repo.save("user-b", "same-id", {**rec_a, "title": "User B College"})
    assert repo.get("user-a", "same-id")["title"] == "User A Laptop"
    assert repo.get("user-b", "same-id")["title"] == "User B College"

    # Revision conflict rejected
    with pytest.raises(StorageError, match="revision_conflict"):
        repo.save("user-a", "same-id", {**rec_a, "title": "Stale"}, expected_revision="old-rev")


def test_authenticated_ai_usage_shared_across_sessions_and_isolated_by_user(tmp_path):
    now = 1_767_000_000.0
    tracker = UsageTracker(
        tmp_path / "auth_usage.sqlite3",
        config=UsageConfig(messages_per_day=2, requests_per_minute=10),
    )
    # Two browser sessions for the SAME authenticated user share the account quota key
    user_a_key = "user:user-a"
    user_b_key = "user:user-b"

    tracker.reserve_turn(user_a_key, now=now)
    tracker.release_turn(user_a_key)
    tracker.reserve_turn(user_a_key, now=now + 1)
    tracker.release_turn(user_a_key)

    with pytest.raises(UsageLimitError) as exc:
        tracker.reserve_turn(user_a_key, now=now + 2)
    assert exc.value.code == "AI_DAILY_LIMIT_REACHED"

    # Separate account still has full allowance
    tracker.reserve_turn(user_b_key, now=now + 2)
    tracker.release_turn(user_b_key)
    assert tracker.get_session_usage(user_b_key, now=now + 3)["messages_remaining"] == 1


def test_end_to_end_api_user_isolation_approvals_and_usage(monkeypatch, tmp_path):
    from backend import api
    from backend.storage.usage import UsageConfig, UsageTracker

    monkeypatch.setenv("DECISIONLAB_AUTH_REQUIRED", "true")
    monkeypatch.setattr(api, "_HISTORY_DIR", tmp_path / "hist")
    monkeypatch.setattr(
        api,
        "_usage_tracker",
        UsageTracker(
            tmp_path / "api_usage.sqlite3",
            config=UsageConfig(messages_per_day=5, requests_per_minute=20),
        ),
    )

    def fake_verifier(token: str) -> AuthenticatedUser:
        if token == "tok-a":
            return AuthenticatedUser(user_id="sub-alice", email="alice@example.com")
        if token == "tok-b":
            return AuthenticatedUser(user_id="sub-bob", email="bob@example.com")
        raise AuthVerificationError(401, "INVALID_TOKEN", "Bad token")

    set_custom_token_verifier(fake_verifier)
    try:
        client = TestClient(api.app)
        payload = {
            "decision_id": "shared-id",
            "title": "Laptop Choice",
            "options": ["A", "B"],
            "criteria": [{"name": "Cost", "direction": "lower_is_better"}],
            "values": {"A": {"Cost": 100}, "B": {"Cost": 200}},
            "weights": {"Cost": 5},
        }
        # All private endpoints reject unauthenticated calls when auth is required
        assert client.post("/api/decisions/check", json=payload).status_code == 401
        assert client.post("/api/decisions/approve", json=payload).status_code == 401
        assert client.post("/api/decisions/score", json=payload).status_code == 401
        assert client.post("/api/decisions/flip-points", json=payload).status_code == 401
        assert client.get("/api/chat/usage?session_id=s1").status_code == 401
        assert client.get("/api/history").status_code == 401

        # Alice approves and scores decision "shared-id"
        ha = {"Authorization": "Bearer tok-a"}
        hb = {"Authorization": "Bearer tok-b"}
        assert client.post("/api/decisions/approve", json=payload, headers=ha).status_code == 200
        assert client.post("/api/decisions/score", json=payload, headers=ha).status_code == 200

        # Bob's approval state is isolated even for the exact same decision_id
        assert client.post("/api/decisions/score", json=payload, headers=hb).status_code == 409

        # Chat session keys are namespaced per verified user
        ka = api._scoped_session_key(AuthenticatedUser(user_id="sub-alice"), "same-session")
        kb = api._scoped_session_key(AuthenticatedUser(user_id="sub-bob"), "same-session")
        assert ka != kb

        # AI usage quota keys are shared across sessions for the same user
        ua1 = api._usage_owner_key(AuthenticatedUser(user_id="sub-alice"), "sess-1")
        ua2 = api._usage_owner_key(AuthenticatedUser(user_id="sub-alice"), "sess-2")
        ub = api._usage_owner_key(AuthenticatedUser(user_id="sub-bob"), "sess-1")
        assert ua1 == ua2 == "user:sub-alice"
        assert ub == "user:sub-bob"
    finally:
        set_custom_token_verifier(None)
