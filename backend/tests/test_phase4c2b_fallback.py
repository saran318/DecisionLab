"""Phase 4C.2B — Offline automated tests for OpenRouter automatic fallback."""

from __future__ import annotations

import pytest

from backend.harness.model_adapter import (
    ChatMessage,
    ModelAdapterError,
    ModelConfigError,
    ModelRateLimitError,
    ModelResponse,
    ModelResponseError,
    ModelTimeoutError,
    ToolCall,
    create_adapter,
)
from backend.harness.openrouter_fallback import (
    FallbackModelAdapter,
    OpenRouterChatAdapter,
    OpenRouterDecisionAdapter,
    is_free_openrouter_model,
    validate_openrouter_model,
)
from backend.storage.usage import UsageConfig, UsageLimitError, UsageTracker


class _FakeAdapter:
    def __init__(self, outcomes: list[object], model: str = "fake-model") -> None:
        self._outcomes = list(outcomes)
        self._model = model
        self.calls = 0
        self._before_attempt = None
        self._after_attempt = None

    def generate(self, messages, tools=None):
        self.calls += 1
        if self._before_attempt is not None:
            self._before_attempt(is_retry=False)
        outcome = self._outcomes.pop(0) if self._outcomes else ModelResponse(text="ok", model=self._model)
        if isinstance(outcome, Exception):
            if self._after_attempt is not None:
                self._after_attempt(succeeded=False, model=self._model, usage={}, reason=type(outcome).__name__)
            raise outcome
        if self._after_attempt is not None:
            self._after_attempt(succeeded=True, model=outcome.model or self._model, usage=outcome.usage, reason=None)
        return outcome


class _FakeHttpResp:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


class _FakeHttpClient:
    def __init__(self, responses: list[_FakeHttpResp]):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        return self._responses.pop(0)


def _msgs():
    return [ChatMessage(role="user", content="Compare A and B")]


def test_nvidia_success_without_fallback():
    primary = _FakeAdapter([ModelResponse(text="nvidia answer", model="nvidia-m")])
    secondary = _FakeAdapter([ModelResponse(text="openrouter answer", model="openrouter/free")])
    fb = FallbackModelAdapter(primary, secondary, primary_name="nvidia_chat", secondary_name="openrouter_chat")
    resp = fb.generate(_msgs())
    assert resp.text == "nvidia answer"
    assert primary.calls == 1
    assert secondary.calls == 0
    assert fb.fallback_count == 0
    assert fb.last_provider_used == "nvidia_chat"


def test_nvidia_timeout_triggers_fallback():
    primary = _FakeAdapter([ModelTimeoutError("model request timed out")])
    secondary = _FakeAdapter([ModelResponse(text="fallback ok", model="openrouter/free")])
    events = []
    fb = FallbackModelAdapter(primary, secondary, primary_name="nvidia_chat", secondary_name="openrouter_chat")
    fb._on_fallback = lambda p, s, r: events.append((p, s, r))
    resp = fb.generate(_msgs())
    assert resp.text == "fallback ok"
    assert primary.calls == 1
    assert secondary.calls == 1
    assert fb.fallback_count == 1
    assert events == [("nvidia_chat", "openrouter_chat", "ModelTimeoutError")]


def test_nvidia_rate_limit_triggers_fallback():
    primary = _FakeAdapter([ModelRateLimitError("model provider rate limit exceeded (HTTP 429)")])
    secondary = _FakeAdapter([ModelResponse(text="fallback 429 ok", model="openrouter/free")])
    fb = FallbackModelAdapter(primary, secondary)
    resp = fb.generate(_msgs())
    assert resp.text == "fallback 429 ok"
    assert fb.fallback_count == 1


def test_both_providers_unavailable_friendly_error():
    primary = _FakeAdapter([ModelAdapterError("model provider server error (HTTP 503)")])
    secondary = _FakeAdapter([ModelTimeoutError("model request timed out")])
    fb = FallbackModelAdapter(primary, secondary)
    with pytest.raises(ModelAdapterError, match="manual Workspace"):
        fb.generate(_msgs())


def test_cooldown_and_automatic_primary_recovery():
    now = [100.0]
    primary = _FakeAdapter([
        ModelTimeoutError("timed out"),
        ModelResponse(text="recovered nvidia", model="nvidia-m"),
    ])
    secondary = _FakeAdapter([
        ModelResponse(text="fb 1", model="openrouter/free"),
        ModelResponse(text="fb 2 during cooldown", model="openrouter/free"),
    ])
    fb = FallbackModelAdapter(primary, secondary, cooldown_s=60.0, clock=lambda: now[0])
    assert fb.generate(_msgs()).text == "fb 1"
    # Within cooldown window: goes straight to secondary without probing primary.
    now[0] = 130.0
    assert fb.generate(_msgs()).text == "fb 2 during cooldown"
    assert primary.calls == 1
    # After cooldown expires: automatically recovers to primary.
    now[0] = 165.0
    assert fb.generate(_msgs()).text == "recovered nvidia"
    assert primary.calls == 2
    assert fb.last_fallback_reason is None


def test_non_transient_errors_do_not_fallback():
    primary = _FakeAdapter([ModelConfigError("bad key")])
    secondary = _FakeAdapter([ModelResponse(text="should not run")])
    fb = FallbackModelAdapter(primary, secondary)
    with pytest.raises(ModelConfigError):
        fb.generate(_msgs())
    assert secondary.calls == 0

    primary2 = _FakeAdapter([ModelResponseError("malformed JSON")])
    fb2 = FallbackModelAdapter(primary2, secondary)
    with pytest.raises(ModelResponseError):
        fb2.generate(_msgs())
    assert secondary.calls == 0


def test_missing_openrouter_key_fails_closed(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("DECISIONLAB_FALLBACK_ENABLED", "true")
    monkeypatch.setenv("DECISIONLAB_FALLBACK_PROVIDER", "openrouter")
    monkeypatch.setenv("NVIDIA_API_KEY", "dummy-nvidia")
    with pytest.raises(ModelConfigError, match="OPENROUTER_API_KEY"):
        create_adapter("nvidia_chat")


def test_paid_model_rejected_when_free_only():
    assert is_free_openrouter_model("openrouter/free", kind="chat") is True
    assert is_free_openrouter_model("perplexity/pplx-decider-v1.3:free", kind="decision") is True
    assert is_free_openrouter_model("openai/gpt-4o", kind="chat") is False
    assert is_free_openrouter_model("openrouter/free", kind="decision") is False

    with pytest.raises(ModelConfigError, match="OPENROUTER_FREE_ONLY"):
        validate_openrouter_model("openai/gpt-4o", kind="chat", free_only=True)
    with pytest.raises(ModelConfigError, match="substitut"):
        validate_openrouter_model("", kind="decision", free_only=True)
    with pytest.raises(ModelConfigError, match="conversational router"):
        OpenRouterDecisionAdapter(api_key="k", model="openrouter/free", free_only=True)


def test_openrouter_chat_tool_call_compatibility():
    client = _FakeHttpClient([
        _FakeHttpResp(200, {
            "model": "some-free-model:free",
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "check_inputs", "arguments": '{"decision": {}}'},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })
    ])
    adapter = OpenRouterChatAdapter(api_key="test-or-key", model="openrouter/free", http_client=client)
    resp = adapter.generate(_msgs(), tools=[{"name": "check_inputs", "description": "check", "parameters": {"type": "object"}}])
    assert resp.model == "some-free-model:free"
    assert len(resp.tool_calls) == 1
    assert isinstance(resp.tool_calls[0], ToolCall)
    assert resp.tool_calls[0].name == "check_inputs"
    assert resp.usage["input_tokens"] == 10 and resp.usage["output_tokens"] == 5


def test_openrouter_decision_response_compatibility():
    client = _FakeHttpClient([
        _FakeHttpResp(200, {
            "model": "perplexity/pplx-decider-v1.3:free",
            "answers": {
                "intent": {"choice": "request_scoring"},
                "inputs_complete": {"noul": 0.92},
            },
            "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
        })
    ])
    adapter = OpenRouterDecisionAdapter(
        api_key="test-or-key",
        model="perplexity/pplx-decider-v1.3:free",
        http_client=client,
    )
    resp = adapter.generate(_msgs())
    assert "request_scoring" in resp.text
    assert "92%" in resp.text
    assert resp.tool_calls == []


def test_fallback_counts_every_provider_attempt_against_global_limits(tmp_path):
    tracker = UsageTracker(
        tmp_path / "usage.sqlite3",
        config=UsageConfig(
            messages_per_day=30,
            requests_per_minute=5,
            max_concurrent=1,
            global_calls_per_day=2,
            global_calls_per_month=100,
        ),
    )
    primary = _FakeAdapter([ModelTimeoutError("timed out")])
    secondary = _FakeAdapter([ModelResponse(text="fb ok", model="openrouter/free", usage={"input_tokens": 5, "output_tokens": 3})])
    fb = FallbackModelAdapter(primary, secondary, primary_name="nvidia_chat", secondary_name="openrouter_chat")

    def make_hooks(prov, model):
        return (
            lambda is_retry=False: tracker.reserve_provider_call("u1", provider=prov, model=model, is_retry=is_retry),
            lambda succeeded, model=None, usage=None, reason=None: tracker.record_provider_outcome(
                "u1", succeeded=succeeded, provider=prov, model=model,
                input_tokens=(usage or {}).get("input_tokens"),
                output_tokens=(usage or {}).get("output_tokens"),
                reason=reason,
            ),
        )

    fb.set_attempt_hooks(make_hooks)
    # 1 user message triggers 2 provider calls (primary failed + fallback succeeded).
    tracker.reserve_turn("u1", count_message=True)
    try:
        assert fb.generate(_msgs()).text == "fb ok"
    finally:
        tracker.release_turn("u1")

    u = tracker.get_session_usage("u1")
    assert u["messages_used"] == 1  # Not double-charged!
    # Global daily cap of 2 is now exhausted by the 2 actual provider attempts.
    with pytest.raises(UsageLimitError) as exc_info:
        tracker.reserve_provider_call("u1", provider="nvidia_chat")
    assert exc_info.value.code == "AI_GLOBAL_DAILY_LIMIT"
