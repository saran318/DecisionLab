"""Phase 4A tests: daily limits, rate limits, size limits, tracking, and global cost controls."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.api as api_module
from backend.storage.usage import UsageConfig, UsageLimitError, UsageTracker


def make_tracker(tmp_path: Path, **overrides) -> UsageTracker:
    cfg = UsageConfig(**overrides)
    return UsageTracker(tmp_path / "usage.sqlite3", config=cfg)


def test_config_rejects_invalid_negative_env(monkeypatch):
    monkeypatch.setenv("DECISIONLAB_AI_MESSAGES_PER_DAY", "-5")
    with pytest.raises(ValueError, match=">="):
        UsageConfig.from_env()
    monkeypatch.setenv("DECISIONLAB_AI_ENABLED", "maybe")
    monkeypatch.delenv("DECISIONLAB_AI_MESSAGES_PER_DAY", raising=False)
    with pytest.raises(ValueError, match="Invalid boolean"):
        UsageConfig.from_env()


def test_daily_quota_enforced_isolated_and_persists_across_restart(tmp_path):
    now = 1_767_000_000.0
    t1 = make_tracker(tmp_path, messages_per_day=2, requests_per_minute=10)
    t1.reserve_turn("sess-a", now=now)
    t1.release_turn("sess-a")
    t1.reserve_turn("sess-a", now=now + 1)
    t1.release_turn("sess-a")

    with pytest.raises(UsageLimitError) as exc:
        t1.reserve_turn("sess-a", now=now + 2)
    assert exc.value.code == "AI_DAILY_LIMIT_REACHED"
    assert exc.value.status_code == 429
    assert exc.value.reset_at is not None

    # Independent session still has full allowance
    t1.reserve_turn("sess-b", now=now + 2)
    t1.release_turn("sess-b")

    # Restart simulation: fresh tracker reading same SQLite file
    t2 = make_tracker(tmp_path, messages_per_day=2, requests_per_minute=10)
    assert t2.get_session_usage("sess-a", now=now + 3)["messages_remaining"] == 0
    assert t2.get_session_usage("sess-b", now=now + 3)["messages_remaining"] == 1

    # Next UTC day resets cleanly
    t2.reserve_turn("sess-a", now=now + 86400)
    t2.release_turn("sess-a")


def test_rate_limit_and_concurrency_release(tmp_path):
    now = 1_767_000_000.0
    tracker = make_tracker(tmp_path, requests_per_minute=2, max_concurrent=1)

    tracker.reserve_turn("s1", now=now)
    with pytest.raises(UsageLimitError) as exc_conc:
        tracker.reserve_turn("s1", now=now + 0.1)
    assert exc_conc.value.code == "AI_CONCURRENT_LIMIT"
    tracker.release_turn("s1")

    tracker.reserve_turn("s1", now=now + 1)
    tracker.release_turn("s1")
    with pytest.raises(UsageLimitError) as exc_rate:
        tracker.reserve_turn("s1", now=now + 2)
    assert exc_rate.value.code == "AI_RATE_LIMITED"
    assert exc_rate.value.retry_after is not None

    # After 60s window expires, requests allowed again
    tracker.reserve_turn("s1", now=now + 61)
    tracker.release_turn("s1")


def test_global_daily_monthly_disabled_and_free_tier_fail_closed(tmp_path):
    now = 1_767_000_000.0
    t_day = make_tracker(tmp_path, global_calls_per_day=1, global_calls_per_month=10)
    t_day.reserve_provider_call("s1", provider="nvidia_chat", model="m1", now=now)
    with pytest.raises(UsageLimitError) as exc:
        t_day.reserve_provider_call("s2", provider="gemini", model="m2", now=now)
    assert exc.value.code == "AI_GLOBAL_DAILY_LIMIT"

    t_month = UsageTracker(
        tmp_path / "month.sqlite3",
        config=UsageConfig(global_calls_per_day=10, global_calls_per_month=1),
    )
    t_month.reserve_provider_call("s1", provider="nvidia_chat", model="m1", now=now)
    with pytest.raises(UsageLimitError) as exc2:
        t_month.reserve_provider_call("s2", provider="nvidia_chat", model="m1", now=now + 86400)
    assert exc2.value.code == "AI_GLOBAL_MONTHLY_LIMIT"

    t_off = make_tracker(tmp_path, ai_enabled=False)
    with pytest.raises(UsageLimitError) as exc3:
        t_off.reserve_turn("s1", now=now)
    assert exc3.value.code == "AI_DISABLED"

    t_unverified = make_tracker(tmp_path, paid_usage_enabled=False, free_tier_verified=False)
    with pytest.raises(UsageLimitError) as exc4:
        t_unverified.reserve_turn("s1", now=now)
    assert exc4.value.code == "AI_FREE_TIER_UNVERIFIED"


def test_token_accounting_and_no_sensitive_content_stored(tmp_path):
    db_file = tmp_path / "usage.sqlite3"
    tracker = UsageTracker(db_file, config=UsageConfig())
    tracker.reserve_provider_call("s-tok", provider="nvidia_chat", model="test-model")
    tracker.record_provider_outcome(
        "s-tok", succeeded=True, provider="nvidia_chat", model="test-model", input_tokens=12, output_tokens=8
    )
    tracker.reserve_provider_call("s-tok", provider="nvidia_chat", model="test-model")
    tracker.record_provider_outcome(
        "s-tok", succeeded=False, provider="nvidia_chat", model="test-model", reason="TimeoutError"
    )
    raw = db_file.read_bytes()
    assert b"Authorization" not in raw
    assert b"NVIDIA_API_KEY" not in raw

    conn = sqlite3.connect(str(db_file))
    row = conn.execute("SELECT provider_calls, succeeded, failed, total_tokens FROM global_daily_usage").fetchone()
    conn.close()
    assert row == (2, 1, 1, 20)


def test_api_message_size_and_body_byte_limits_and_usage_endpoint(monkeypatch, tmp_path):
    cfg = UsageConfig(max_message_chars=20, max_request_bytes=256)
    tracker = UsageTracker(tmp_path / "api_usage.sqlite3", config=cfg)
    monkeypatch.setattr(api_module, "_usage_config", cfg)
    monkeypatch.setattr(api_module, "_usage_tracker", tracker)
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-key")
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "nvidia_chat")

    client = TestClient(api_module.app)

    # Usage endpoint returns safe summary
    u = client.get("/api/chat/usage?session_id=size-test")
    assert u.status_code == 200
    assert u.json()["daily_limit"] == 30
    assert u.json()["messages_used"] == 0

    # Oversized message (>20 chars) -> 422 without consuming quota
    r_msg = client.post("/api/chat", json={"session_id": "size-test", "message": "x" * 25})
    assert r_msg.status_code == 422
    assert r_msg.json()["detail"]["code"] == "AI_MESSAGE_TOO_LONG"
    assert tracker.get_session_usage("size-test")["messages_used"] == 0

    # Oversized request body (>256 bytes) -> 413 without consuming quota
    r_body = client.post("/api/chat", json={"session_id": "size-test", "message": "hi", "decision_context": {"pad": "a" * 400}})
    assert r_body.status_code == 413
    assert r_body.json()["detail"]["code"] == "AI_REQUEST_TOO_LARGE"
    assert tracker.get_session_usage("size-test")["messages_used"] == 0


def test_manual_scoring_works_when_ai_disabled(monkeypatch, tmp_path):
    cfg = UsageConfig(ai_enabled=False)
    tracker = UsageTracker(tmp_path / "disabled.sqlite3", config=cfg)
    monkeypatch.setattr(api_module, "_usage_config", cfg)
    monkeypatch.setattr(api_module, "_usage_tracker", tracker)

    client = TestClient(api_module.app)
    payload = {
        "decision_id": "manual-when-ai-off",
        "options": ["A", "B"],
        "criteria": [{"name": "Price", "direction": "lower_is_better"}],
        "values": {"A": {"Price": 10}, "B": {"Price": 20}},
        "weights": {"Price": 5},
    }
    assert client.post("/api/decisions/approve", json=payload).status_code == 200
    scored = client.post("/api/decisions/score", json=payload)
    assert scored.status_code == 200
    assert scored.json()["ranking"][0]["option"] == "A"
    # AI chat is blocked
    assert client.post("/api/chat", json={"session_id": "s-off", "message": "hi"}).status_code == 503


def test_nvidia_adapter_retries_and_token_normalization_in_sqlite(monkeypatch, tmp_path):
    """Verify per-attempt retry accounting, no double counting, and NVIDIA token mapping in SQLite."""
    import asyncio
    from unittest.mock import AsyncMock
    from backend.harness.agent import AgentHarness
    from backend.harness.model_adapter import NvidiaChatAdapter

    db_file = tmp_path / "retry_usage.sqlite3"
    cfg = UsageConfig(global_calls_per_day=10, global_calls_per_month=10)
    tracker = UsageTracker(db_file, config=cfg)
    monkeypatch.setattr(api_module, "_usage_config", cfg)
    monkeypatch.setattr(api_module, "_usage_tracker", tracker)
    monkeypatch.setattr("backend.harness.model_adapter.time.sleep", lambda *_: None)

    class FakeResponse:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    class FlakyHttpClient:
        def __init__(self, responses):
            self._responses = list(responses)
            self.calls = 0

        def post(self, *args, **kwargs):
            self.calls += 1
            return self._responses.pop(0)

    # 1. Two 500 failures followed by success -> 3 provider calls, 2 retries, 2 failed, 1 succeeded, exact NVIDIA tokens
    http = FlakyHttpClient(
        [
            FakeResponse(500, {}),
            FakeResponse(503, {}),
            FakeResponse(
                200,
                {
                    "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                    "choices": [{"message": {"content": "Final verified reply."}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 110, "completion_tokens": 45, "total_tokens": 155},
                },
            ),
        ]
    )
    adapter = NvidiaChatAdapter(api_key="dummy-key", http_client=http, max_attempts=3)
    mcp = AsyncMock()
    mcp.list_tools = AsyncMock(return_value=[])
    harness = AgentHarness(adapter, mcp)
    api_module._attach_usage_hooks(harness, "sess-retry")

    result = asyncio.run(harness.handle_user_message("Hello"))
    assert result.reply == "Final verified reply."
    assert http.calls == 3

    conn = sqlite3.connect(str(db_file))
    row = conn.execute(
        "SELECT provider_calls, succeeded, failed, retries, input_tokens, output_tokens, total_tokens FROM global_daily_usage"
    ).fetchone()
    conn.close()
    assert row == (3, 1, 2, 2, 110, 45, 155)


def test_remaining_allowance_of_one_stops_adapter_retries(monkeypatch, tmp_path):
    """Verify retries stop immediately when global allowance is exhausted."""
    import asyncio
    from unittest.mock import AsyncMock
    from backend.harness.agent import AgentHarness
    from backend.harness.model_adapter import NvidiaChatAdapter

    db_file = tmp_path / "cap_one.sqlite3"
    cfg = UsageConfig(global_calls_per_day=1, global_calls_per_month=10)
    tracker = UsageTracker(db_file, config=cfg)
    monkeypatch.setattr(api_module, "_usage_config", cfg)
    monkeypatch.setattr(api_module, "_usage_tracker", tracker)
    monkeypatch.setattr("backend.harness.model_adapter.time.sleep", lambda *_: None)

    class Always500:
        def __init__(self):
            self.calls = 0

        def post(self, *args, **kwargs):
            self.calls += 1
            return type("Resp", (), {"status_code": 500, "json": lambda self: {}})()

    http = Always500()
    adapter = NvidiaChatAdapter(api_key="dummy-key", http_client=http, max_attempts=3)
    mcp = AsyncMock()
    mcp.list_tools = AsyncMock(return_value=[])
    harness = AgentHarness(adapter, mcp)
    api_module._attach_usage_hooks(harness, "sess-cap1")

    with pytest.raises(UsageLimitError) as exc:
        asyncio.run(harness.handle_user_message("Try"))
    assert exc.value.code == "AI_GLOBAL_DAILY_LIMIT"
    assert http.calls == 1

    conn = sqlite3.connect(str(db_file))
    row = conn.execute(
        "SELECT provider_calls, succeeded, failed, retries FROM global_daily_usage"
    ).fetchone()
    conn.close()
    assert row == (1, 0, 1, 0)

