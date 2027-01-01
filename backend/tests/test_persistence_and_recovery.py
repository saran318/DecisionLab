"""Phase 0C.1 tests: persistent sessions, storage integrity, backup & resource cleanup."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import backend.api as api_module
from backend.harness.agent import AgentHarness, AgentTurnResult
from backend.harness.context import ConversationContext, DecisionState
from backend.harness.model_adapter import ChatMessage, ToolCall
from backend.storage.sessions import (
    SessionConfig,
    SessionStore,
    generate_session_id,
    restore_into_context,
    serialize_messages,
    validate_session_id,
)
from backend.storage.store import (
    StorageError,
    backup_path_for,
    cleanup_abandoned_temp_files,
    load_decision,
    save_decision,
)


# ---------------------------------------------------------------------------
# Storage integrity, backup & temp cleanup
# ---------------------------------------------------------------------------


def test_save_decision_creates_single_hidden_backup_on_overwrite(tmp_path):
    target = tmp_path / "my-decision.json"
    v1 = {"options": ["A", "B"], "note": "version-1"}
    v2 = {"options": ["A", "B"], "note": "version-2"}

    save_decision(v1, target)
    assert not backup_path_for(target).exists()

    save_decision(v2, target)
    bak = backup_path_for(target)
    assert bak.exists()
    assert bak.name.startswith(".")
    assert load_decision(target)["note"] == "version-2"
    assert load_decision(bak)["note"] == "version-1"


def test_save_decision_does_not_replace_good_backup_with_corrupt_original(tmp_path):
    target = tmp_path / "doc.json"
    save_decision({"note": "good-v1"}, target)
    save_decision({"note": "good-v2"}, target)
    bak = backup_path_for(target)
    assert load_decision(bak)["note"] == "good-v1"

    # Corrupt destination manually, then overwrite with v3.
    target.write_text("{corrupt", encoding="utf-8")
    save_decision({"note": "good-v3"}, target)
    assert load_decision(target)["note"] == "good-v3"
    # Previous valid backup is preserved.
    assert load_decision(bak)["note"] == "good-v1"


def test_cleanup_abandoned_temp_files_preserves_records_and_backups(tmp_path):
    now = 10_000.0
    record = tmp_path / "saved.json"
    bak = tmp_path / ".saved.json.bak"
    old_tmp = tmp_path / ".saved.json.abc.tmp"
    fresh_tmp = tmp_path / ".saved.json.def.tmp"

    for p in (record, bak, old_tmp, fresh_tmp):
        p.write_text("{}", encoding="utf-8")
    os.utime(old_tmp, (now - 7200, now - 7200))
    os.utime(fresh_tmp, (now - 10, now - 10))

    removed = cleanup_abandoned_temp_files(tmp_path, max_age_seconds=3600, now=now)
    assert removed == 1
    assert not old_tmp.exists()
    assert fresh_tmp.exists()
    assert record.exists()
    assert bak.exists()


def test_history_excludes_backups_and_reports_corrupt_files(monkeypatch, tmp_path):
    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    save_decision(
        {
            "title": "Valid",
            "options": ["A", "B"],
            "criteria": [{"name": "c", "direction": "higher_is_better"}],
            "values": {"A": {"c": 1}, "B": {"c": 2}},
            "weights": {"c": 5},
        },
        tmp_path / "valid.json",
    )
    save_decision(
        {
            "title": "Valid Updated",
            "options": ["A", "B"],
            "criteria": [{"name": "c", "direction": "higher_is_better"}],
            "values": {"A": {"c": 1}, "B": {"c": 2}},
            "weights": {"c": 5},
        },
        tmp_path / "valid.json",
    )
    corrupt = tmp_path / "broken.json"
    corrupt.write_text("{not-json", encoding="utf-8")

    client = TestClient(api_module.app)
    resp = client.get("/api/history")
    assert resp.status_code == 200
    body = resp.json()
    assert [d["decision_id"] for d in body["decisions"]] == ["valid"]
    assert body["corrupt_count"] == 1
    assert body["corrupt_files"] == ["broken.json"]
    # Corrupt original is never deleted.
    assert corrupt.exists()


# ---------------------------------------------------------------------------
# Persistent session store
# ---------------------------------------------------------------------------


def test_generate_and_validate_session_id():
    sid = generate_session_id()
    assert sid.startswith("sess-")
    assert validate_session_id(sid) == sid
    with pytest.raises(StorageError):
        validate_session_id("../escape")
    with pytest.raises(StorageError):
        validate_session_id("   ")


def test_session_store_round_trip_never_restores_approval_or_secrets(tmp_path):
    store = SessionStore(tmp_path, config=SessionConfig(persisted_retention_s=3600))
    ctx = ConversationContext(
        messages=[
            ChatMessage(role="system", content="sys"),
            ChatMessage(role="user", content="Compare A and B"),
            ChatMessage(
                role="assistant",
                content=None,
                tool_calls=[ToolCall(id="call-1", name="check_inputs", arguments={"api_key": "secret-val"})],
            ),
            ChatMessage(role="tool", content='{"ok": true}', tool_call_id="call-1", name="check_inputs"),
        ],
        decision=DecisionState(
            options=["A", "B"],
            criteria=[{"name": "price", "direction": "lower_is_better"}],
            values={"A": {"price": 10}, "B": {"price": 20}},
            proposed_weights={"price": 5},
            approved_weights={"price": 5},
            approval_status="approved",
            stage="approved",
        ),
    )

    store.save_session("sess-1", ctx, decision_id="dec-1", decision_revision="rev-1", now=1000.0)
    raw_text = (tmp_path / "sess-1.json").read_text(encoding="utf-8")
    assert "secret-val" not in raw_text
    assert "approved_weights" not in raw_text

    loaded = store.load_session("sess-1", now=1100.0)
    assert loaded is not None
    assert loaded["decision_id"] == "dec-1"
    assert loaded["decision_revision"] == "rev-1"

    restored_ctx = ConversationContext()
    restore_into_context(loaded, restored_ctx)
    assert len(restored_ctx.messages) == 4
    assert restored_ctx.decision.options == ["A", "B"]
    assert restored_ctx.decision.approved_weights is None
    assert restored_ctx.decision.approval_status == "none"
    assert restored_ctx.decision.stage == "collecting"


def test_session_store_handles_missing_corrupt_unsupported_and_expired(tmp_path):
    store = SessionStore(tmp_path, config=SessionConfig(persisted_retention_s=100))
    assert store.load_session("missing-sess") is None

    (tmp_path / "corrupt.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(StorageError, match="corrupt JSON"):
        store.load_session("corrupt")

    (tmp_path / "future.json").write_text(
        json.dumps({"schema_version": 99, "session_id": "future"}),
        encoding="utf-8",
    )
    with pytest.raises(StorageError, match="unsupported"):
        store.load_session("future")

    ctx = ConversationContext(messages=[ChatMessage(role="user", content="hi")])
    store.save_session("old-sess", ctx, now=100.0)
    assert store.load_session("old-sess", now=500.0) is None
    purged = store.purge_expired(now=500.0)
    assert purged == 1
    assert not (tmp_path / "old-sess.json").exists()
    # Corrupt file is kept for inspection.
    assert (tmp_path / "corrupt.json").exists()


def test_serialize_messages_drops_orphan_tool_results():
    msgs = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="assistant", content="old", tool_calls=[ToolCall(id="c1", name="t", arguments={})]),
        ChatMessage(role="tool", content="res1", tool_call_id="c1", name="t"),
        ChatMessage(role="user", content="u2"),
        ChatMessage(role="assistant", content="a2"),
    ]
    trimmed = serialize_messages(msgs, max_messages=3)
    roles = [m["role"] for m in trimmed]
    # System preserved, orphan tool result dropped, u2 & a2 kept.
    assert roles == ["system", "user", "assistant"]


# ---------------------------------------------------------------------------
# Backend restart recovery & resource cleanup
# ---------------------------------------------------------------------------


def test_backend_restart_restores_conversation_and_rejects_stale_approval(monkeypatch, tmp_path):
    store = SessionStore(tmp_path, config=SessionConfig(persisted_retention_s=3600))
    monkeypatch.setattr(api_module, "_session_store", store)
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-key")
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "nvidia_chat")

    saved_ctx = ConversationContext(
        messages=[
            ChatMessage(role="user", content="Remember my laptop choices"),
            ChatMessage(role="assistant", content="Got it: Atlas and Meridian."),
        ],
        decision=DecisionState(options=["Atlas", "Meridian"]),
    )
    store.save_session("restart-sess", saved_ctx)

    # Simulate clean restart (empty in-memory dicts).
    monkeypatch.setattr(api_module, "_chat_harnesses", {})
    monkeypatch.setattr(api_module, "_chat_clients", {})
    monkeypatch.setattr(api_module, "_session_meta", {})
    monkeypatch.setattr(api_module, "_pending_chat_approvals", {})

    fake_client = AsyncMock()
    fake_client.connect = AsyncMock()
    fake_client.close = AsyncMock()
    fake_adapter = object()

    async def fake_handle(self, msg):
        assert any("Atlas" in (m.content or "") for m in self.context.messages)
        self.context.add_user(msg)
        self.context.add_assistant("Restored context seen.")
        return AgentTurnResult(reply="Restored context seen.")

    monkeypatch.setattr(api_module, "create_adapter", lambda: fake_adapter)
    monkeypatch.setattr(api_module, "MCPClient", lambda: fake_client)
    monkeypatch.setattr(AgentHarness, "handle_user_message", fake_handle)

    client = TestClient(api_module.app)
    chat_resp = client.post("/api/chat", json={"session_id": "restart-sess", "message": "Continue"})
    assert chat_resp.status_code == 200
    assert chat_resp.json()["ok"] is True
    assert chat_resp.json()["session_restored"] is True

    # Old approval ID after restart must fail clearly.
    approve_resp = client.post(
        "/api/chat/approve",
        json={"session_id": "restart-sess", "approval_id": "gone-after-restart", "action": "approve"},
    )
    assert approve_resp.status_code == 404
    assert "restarted" in approve_resp.json()["detail"]["message"].lower()


def test_cleanup_expires_approvals_evicts_idle_and_protects_active(monkeypatch, tmp_path):
    store = SessionStore(tmp_path, config=SessionConfig(persisted_retention_s=86400))
    cfg = SessionConfig(
        idle_timeout_s=100.0,
        pending_approval_timeout_s=50.0,
        max_active_sessions=10,
    )
    monkeypatch.setattr(api_module, "_session_store", store)
    monkeypatch.setattr(api_module, "_session_config", cfg)

    idle_client = AsyncMock()
    active_client = AsyncMock()
    monkeypatch.setattr(api_module, "_chat_clients", {"idle": idle_client, "active": active_client})
    monkeypatch.setattr(api_module, "_chat_harnesses", {"idle": object(), "active": object()})
    monkeypatch.setattr(
        api_module,
        "_session_meta",
        {
            "idle": api_module.SessionMeta("idle", "2026-01-01T00:00:00Z", last_activity=100.0, active_requests=0),
            "active": api_module.SessionMeta("active", "2026-01-01T00:00:00Z", last_activity=100.0, active_requests=1),
        },
    )
    monkeypatch.setattr(
        api_module,
        "_pending_chat_approvals",
        {
            "old-app": api_module.PendingChatApproval(
                approval_id="old-app",
                session_id="active",
                decision={},
                criteria=[],
                weights={},
                shares={},
                created_at_epoch=100.0,
                status="pending",
            )
        },
    )

    stats = asyncio.run(api_module.cleanup_sessions_and_resources(now=500.0))
    assert stats["evicted_sessions"] == 1
    assert stats["expired_approvals"] == 1
    assert "idle" not in api_module._chat_harnesses
    assert "active" in api_module._chat_harnesses
    assert api_module._pending_chat_approvals["old-app"].status == "expired"
    idle_client.close.assert_awaited_once()
    active_client.close.assert_not_called()


def test_cleanup_enforces_max_active_sessions_capacity(monkeypatch, tmp_path):
    store = SessionStore(tmp_path)
    cfg = SessionConfig(idle_timeout_s=9999.0, max_active_sessions=1)
    monkeypatch.setattr(api_module, "_session_store", store)
    monkeypatch.setattr(api_module, "_session_config", cfg)

    c1, c2 = AsyncMock(), AsyncMock()
    monkeypatch.setattr(api_module, "_chat_clients", {"s1": c1, "s2": c2})
    monkeypatch.setattr(api_module, "_chat_harnesses", {"s1": object(), "s2": object()})
    monkeypatch.setattr(
        api_module,
        "_session_meta",
        {
            "s1": api_module.SessionMeta("s1", "2026-01-01T00:00:00Z", last_activity=10.0),
            "s2": api_module.SessionMeta("s2", "2026-01-01T00:00:00Z", last_activity=20.0),
        },
    )
    monkeypatch.setattr(api_module, "_pending_chat_approvals", {})

    stats = asyncio.run(api_module.cleanup_sessions_and_resources(now=30.0))
    assert stats["evicted_sessions"] == 1
    assert "s1" not in api_module._chat_harnesses
    assert "s2" in api_module._chat_harnesses
    c1.close.assert_awaited_once()
    c2.close.assert_not_called()


def test_lifespan_repeated_start_stop_is_safe(monkeypatch, tmp_path):
    store = SessionStore(tmp_path)
    monkeypatch.setattr(api_module, "_session_store", store)
    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)

    async def cycle():
        async with api_module.lifespan(api_module.app):
            assert api_module._cleanup_task is not None
        assert api_module._cleanup_task is None
        async with api_module.lifespan(api_module.app):
            assert api_module._cleanup_task is not None
        assert api_module._cleanup_task is None

    asyncio.run(cycle())
