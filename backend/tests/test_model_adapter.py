"""M4 tests for the Gemini model adapter.

All provider calls are mocked: no network, no real API keys. A fake client
object supplies ``models.generate_content``; the adapter's retry loop is
exercised with ``time.sleep`` patched out.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from backend.harness import model_adapter as ma
from backend.harness.model_adapter import (
    ChatMessage,
    GeminiAdapter,
    ModelAdapterError,
    ModelConfigError,
    ModelRateLimitError,
    ModelResponse,
    ModelResponseError,
    ModelTimeoutError,
    NvidiaChatAdapter,
    NvidiaDecisionAdapter,
    ToolCall,
    _messages_to_contents,
    _parse_response,
    _tools_to_gemini,
    create_adapter,
)

SECRET = "AIza-THIS-IS-A-FAKE-SECRET-KEY-12345"


def _text_response(text: str, *, prompt_tokens: int = 11, output_tokens: int = 7):
    part = SimpleNamespace(text=text, thought=False, function_call=None)
    candidate = SimpleNamespace(
        finish_reason=SimpleNamespace(value="STOP"),
        content=SimpleNamespace(parts=[part]),
    )
    usage = SimpleNamespace(
        prompt_token_count=prompt_tokens, response_token_count=output_tokens
    )
    return SimpleNamespace(candidates=[candidate], usage_metadata=usage)


def _tool_response(name: str, args, *, call_id: str | None = "call_1", text: str | None = None):
    fc = SimpleNamespace(name=name, args=args, id=call_id)
    parts = [SimpleNamespace(text=None, thought=False, function_call=fc)]
    if text is not None:
        parts.insert(0, SimpleNamespace(text=text, thought=False, function_call=None))
    candidate = SimpleNamespace(
        finish_reason=SimpleNamespace(value="STOP"),
        content=SimpleNamespace(parts=parts),
    )
    return SimpleNamespace(
        candidates=[candidate],
        usage_metadata=SimpleNamespace(prompt_token_count=5, response_token_count=3),
    )


class FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        item = self._responses.pop(0) if len(self._responses) > 1 else self._responses[0]
        if isinstance(item, BaseException):
            raise item
        return item


class FakeClient:
    def __init__(self, responses):
        self.models = FakeModels(responses)


# ---------------------------------------------------------------------------
# Message formatting
# ---------------------------------------------------------------------------


def test_message_formatting_preserves_roles_and_tool_turns():
    messages = [
        ChatMessage(role="system", content="You are DecisionLab."),
        ChatMessage(role="system", content="Never invent values."),
        ChatMessage(role="user", content="Compare A and B"),
        ChatMessage(
            role="assistant",
            content="Checking inputs.",
            tool_calls=[ToolCall(id="call_1", name="check_inputs", arguments={"options": ["A"]})],
        ),
        ChatMessage(
            role="tool",
            content='{"ok": true, "ready": true, "problems": []}',
            tool_call_id="call_1",
            name="check_inputs",
        ),
    ]
    system_instruction, contents = _messages_to_contents(messages)

    assert system_instruction == "You are DecisionLab.\n\nNever invent values."
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[0].parts[0].text == "Compare A and B"
    model_parts = contents[1].parts
    assert model_parts[0].text == "Checking inputs."
    assert model_parts[1].function_call.name == "check_inputs"
    assert model_parts[1].function_call.args == {"options": ["A"]}
    tool_part = contents[2].parts[0]
    assert tool_part.function_response.name == "check_inputs"
    assert tool_part.function_response.response == {
        "ok": True,
        "ready": True,
        "problems": [],
    }


def test_tool_result_name_falls_back_to_assistant_tool_call_name():
    messages = [
        ChatMessage(
            role="assistant",
            tool_calls=[ToolCall(id="abc", name="score_options", arguments={})],
        ),
        ChatMessage(role="tool", content='{"ok": false}', tool_call_id="abc"),
    ]
    _, contents = _messages_to_contents(messages)
    assert contents[1].parts[0].function_response.name == "score_options"


def test_non_json_tool_result_wrapped_as_result():
    _, contents = _messages_to_contents(
        [
            ChatMessage(
                role="assistant",
                tool_calls=[ToolCall(id="t1", name="find_flip_points", arguments={})],
            ),
            ChatMessage(role="tool", content="plain text", tool_call_id="t1"),
        ]
    )
    assert contents[1].parts[0].function_response.response == {"result": "plain text"}


def test_tool_spec_conversion_to_gemini_declarations():
    specs = [
        {
            "name": "check_inputs",
            "description": "Validate decision inputs.",
            "parameters": {
                "type": "object",
                "properties": {"options": {"type": "array"}},
                "required": ["options"],
            },
        }
    ]
    tools = _tools_to_gemini(specs)
    assert tools is not None and len(tools) == 1
    declarations = tools[0].function_declarations
    assert len(declarations) == 1
    decl = declarations[0]
    assert decl.name == "check_inputs"
    assert decl.description == "Validate decision inputs."
    assert decl.parameters_json_schema == specs[0]["parameters"]
    assert _tools_to_gemini(None) is None


def test_malformed_tool_spec_raises_response_error():
    with pytest.raises(ModelResponseError):
        _tools_to_gemini([{"description": "missing name"}])


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------


def test_text_only_response_is_parsed():
    resp = _parse_response(_text_response("Hello there"), "gemini-2.5-flash")
    assert isinstance(resp, ModelResponse)
    assert resp.text == "Hello there"
    assert resp.tool_calls == []
    assert resp.model == "gemini-2.5-flash"
    assert resp.usage == {"input_tokens": 11, "output_tokens": 7}
    assert resp.finish_reason == "STOP"


def test_tool_call_response_is_parsed():
    resp = _parse_response(
        _tool_response("score_options", {"options": ["A"], "weights": {"p": 5}}),
        "gemini-2.5-flash",
    )
    assert resp.text == ""
    assert len(resp.tool_calls) == 1
    tc = resp.tool_calls[0]
    assert tc == ToolCall(
        id="call_1", name="score_options", arguments={"options": ["A"], "weights": {"p": 5}}
    )


def test_tool_call_without_id_gets_synthetic_id():
    resp = _parse_response(_tool_response("check_inputs", {}, call_id=None), "m")
    assert resp.tool_calls[0].id


@pytest.mark.parametrize(
    "bad_args",
    ["not-a-dict", ["a", "b"], 3],
)
def test_tool_call_non_object_args_raises_response_error(bad_args):
    with pytest.raises(ModelResponseError):
        _parse_response(_tool_response("check_inputs", bad_args), "m")


def test_tool_call_missing_name_raises_response_error():
    with pytest.raises(ModelResponseError):
        _parse_response(_tool_response("", {}), "m")


def test_empty_candidates_raises_response_error():
    with pytest.raises(ModelResponseError):
        _parse_response(SimpleNamespace(candidates=[], usage_metadata=None), "m")


# ---------------------------------------------------------------------------
# Retries, timeouts, rate limits
# ---------------------------------------------------------------------------


def test_generate_happy_path_passes_model_contents_and_config(monkeypatch):
    client = FakeClient([_text_response("ok")])
    adapter = GeminiAdapter(model="gemini-2.5-flash", api_key=SECRET, client=client)
    msgs = [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="hi"),
    ]
    resp = adapter.generate(msgs, tools=[{"name": "t", "description": "d", "parameters": {}}])
    assert resp.text == "ok"
    call = client.models.calls[0]
    assert call["model"] == "gemini-2.5-flash"
    assert len(call["contents"]) == 1
    assert call["config"].system_instruction == "sys"
    assert call["config"].tools is not None


def test_timeout_is_retried_then_raises_timeout(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ma.time, "sleep", lambda s: sleeps.append(s))
    client = FakeClient([TimeoutError("slow"), TimeoutError("slow"), TimeoutError("slow")])
    adapter = GeminiAdapter(model="m", api_key=SECRET, timeout_s=1.0, max_attempts=3, client=client)

    with pytest.raises(ModelTimeoutError):
        adapter.generate([ChatMessage(role="user", content="hi")])

    assert len(client.models.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_rate_limit_is_retried_then_raises_rate_limit(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ma.time, "sleep", lambda s: sleeps.append(s))
    err = genai_errors.APIError(429, {"error": {"message": "quota exceeded"}})
    client = FakeClient([err, err, err])
    adapter = GeminiAdapter(model="m", api_key=SECRET, max_attempts=3, client=client)

    with pytest.raises(ModelRateLimitError):
        adapter.generate([ChatMessage(role="user", content="hi")])

    assert len(client.models.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_retry_succeeds_after_transient_timeout(monkeypatch):
    monkeypatch.setattr(ma.time, "sleep", lambda s: None)
    client = FakeClient([TimeoutError("slow"), _text_response("recovered")])
    adapter = GeminiAdapter(model="m", api_key=SECRET, max_attempts=3, client=client)
    resp = adapter.generate([ChatMessage(role="user", content="hi")])
    assert resp.text == "recovered"
    assert len(client.models.calls) == 2


def test_config_auth_error_is_not_retried(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ma.time, "sleep", lambda s: sleeps.append(s))
    err = genai_errors.APIError(401, {"error": {"message": f"bad key {SECRET}"}})
    client = FakeClient([err])
    adapter = GeminiAdapter(model="m", api_key=SECRET, max_attempts=3, client=client)

    with pytest.raises(ModelConfigError) as excinfo:
        adapter.generate([ChatMessage(role="user", content="hi")])

    assert len(client.models.calls) == 1
    assert sleeps == []
    assert SECRET not in str(excinfo.value)


def test_server_error_retried_bounded(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ma.time, "sleep", lambda s: sleeps.append(s))
    err = genai_errors.APIError(503, {"error": {"message": "unavailable"}})
    client = FakeClient([err, err, err, _text_response("never reached")])
    adapter = GeminiAdapter(model="m", api_key=SECRET, max_attempts=3, client=client)

    with pytest.raises(ModelAdapterError) as excinfo:
        adapter.generate([ChatMessage(role="user", content="hi")])

    assert len(client.models.calls) == 3
    assert len(sleeps) == 2
    assert type(excinfo.value).__name__ != "ModelRateLimitError"


def test_malformed_response_is_not_retried(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ma.time, "sleep", lambda s: sleeps.append(s))
    client = FakeClient([SimpleNamespace(candidates=[], usage_metadata=None)])
    adapter = GeminiAdapter(model="m", api_key=SECRET, max_attempts=3, client=client)

    with pytest.raises(ModelResponseError):
        adapter.generate([ChatMessage(role="user", content="hi")])

    assert len(client.models.calls) == 1
    assert sleeps == []


# ---------------------------------------------------------------------------
# Configuration & secrets
# ---------------------------------------------------------------------------


def test_missing_api_key_raises_config_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(ModelConfigError):
        GeminiAdapter(model="gemini-2.5-flash")


def test_env_api_key_is_read(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", SECRET)
    adapter = GeminiAdapter(model="m")
    assert adapter._api_key == SECRET
    assert SECRET not in repr(adapter)


def test_google_api_key_alias_and_create_adapter(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", SECRET)
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "gemini")
    monkeypatch.setenv("DECISIONLAB_MODEL", "gemini-2.5-flash")
    adapter = create_adapter()
    assert isinstance(adapter, GeminiAdapter)
    assert adapter._model == "gemini-2.5-flash"
    assert SECRET not in repr(adapter)


def test_unknown_provider_raises_config_error(monkeypatch):
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "not-a-provider")
    with pytest.raises(ModelConfigError):
        create_adapter()


def test_api_key_never_in_repr_or_error():
    client = FakeClient([genai_errors.APIError(429, {"error": {"message": f"leak {SECRET}"}})])
    adapter = GeminiAdapter(model="m", api_key=SECRET, max_attempts=1, client=client)
    assert SECRET not in repr(adapter)
    with pytest.raises(ModelRateLimitError) as excinfo:
        adapter.generate([ChatMessage(role="user", content="hi")])
    assert SECRET not in str(excinfo.value)


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeHttpClient:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def post(self, url, *, headers, json, timeout):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_nvidia_create_adapter_and_missing_key(monkeypatch):
    monkeypatch.setattr(ma, "load_dotenv", lambda *a, **kw: False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "nvidia")
    monkeypatch.setenv("DECISIONLAB_MODEL", "nvidia/nemotron-3.5-decision-8b")
    with pytest.raises(ModelConfigError):
        create_adapter()

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-fake-test-secret")
    adapter = create_adapter()
    assert isinstance(adapter, NvidiaDecisionAdapter)
    assert adapter._model == "nvidia/nemotron-3.5-decision-8b"
    assert "nvapi-fake-test-secret" not in repr(adapter)


def test_nvidia_generate_maps_systemone_response(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_BASE_URL", raising=False)
    monkeypatch.delenv("DECISIONLAB_MODEL", raising=False)
    fake = _FakeHttpClient(
        [
            _FakeHttpResponse(
                200,
                {
                    "model": "nvidia/nemotron-3.5-decision-8b",
                    "answers": {
                        "intent": {"type": "choice", "choice": "define_decision"},
                        "inputs_complete": {"type": "noul", "noul": 0.92},
                    },
                    "usage": {"prompt_tokens": 40, "completion_tokens": 0, "total_tokens": 40},
                },
            )
        ]
    )
    adapter = NvidiaDecisionAdapter(api_key="nvapi-fake", http_client=fake)
    resp = adapter.generate(
        [ChatMessage(role="user", content="Compare Laptop A 60000 and Laptop B 75000")]
    )
    assert resp.model == "nvidia/nemotron-3.5-decision-8b"
    assert resp.tool_calls == []
    assert "define_decision" in resp.text
    assert "92%" in resp.text
    assert resp.usage["total_tokens"] == 40
    assert fake.calls[0]["url"] == "https://integrate.api.nvidia.com/v1/systemone"
    assert fake.calls[0]["json"]["model"] == "nvidia/nemotron-3.5-decision-8b"


def test_nvidia_retries_429_and_never_leaks_key(monkeypatch):
    monkeypatch.setattr(ma.time, "sleep", lambda _: None)
    secret = "nvapi-SUPER-SECRET-TOKEN"
    fake = _FakeHttpClient(
        [
            _FakeHttpResponse(429, {"error": f"rate limit {secret}"}),
            _FakeHttpResponse(429, {"error": f"rate limit {secret}"}),
        ]
    )
    adapter = NvidiaDecisionAdapter(api_key=secret, max_attempts=2, http_client=fake)
    with pytest.raises(ModelRateLimitError) as excinfo:
        adapter.decide("state", {"q": {"type": "noul", "instructions": "ok?"}})
    assert len(fake.calls) == 2
    assert secret not in str(excinfo.value)


def test_nvidia_auth_error_not_retried():
    fake = _FakeHttpClient([_FakeHttpResponse(401, {"error": "bad key"})])
    adapter = NvidiaDecisionAdapter(api_key="nvapi-bad", max_attempts=3, http_client=fake)
    with pytest.raises(ModelConfigError):
        adapter.decide("state", {"q": {"type": "noul", "instructions": "ok?"}})
    assert len(fake.calls) == 1


def test_nvidia_malformed_response_raises_response_error():
    fake = _FakeHttpClient([_FakeHttpResponse(200, {"unexpected": True})])
    adapter = NvidiaDecisionAdapter(api_key="nvapi-ok", max_attempts=1, http_client=fake)
    with pytest.raises(ModelResponseError):
        adapter.decide("state", {"q": {"type": "noul", "instructions": "ok?"}})


# ---------------------------------------------------------------------------
# NvidiaChatAdapter tests (A: config, B: request, C: response, D: errors, E: harness, F: secrets)
# ---------------------------------------------------------------------------


def _chat_ok(
    content: str | None = "Hello.",
    *,
    tool_calls: list[dict] | None = None,
    model: str = "nvidia/nemotron-3.5-lightning-30b-a3b",
    finish_reason: str = "stop",
):
    msg: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return _FakeHttpResponse(
        200,
        {
            "model": model,
            "choices": [{"index": 0, "message": msg, "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
        },
    )


def test_nvidia_chat_config_defaults_custom_env_and_missing_key(monkeypatch):
    monkeypatch.setattr(ma, "load_dotenv", lambda *a, **kw: False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("DECISIONLAB_MODEL", raising=False)
    monkeypatch.delenv("NVIDIA_CHAT_URL", raising=False)
    monkeypatch.setenv("DECISIONLAB_PROVIDER", "nvidia_chat")

    with pytest.raises(ModelConfigError):
        create_adapter()

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-dummy-key-123")
    adapter = create_adapter()
    assert isinstance(adapter, NvidiaChatAdapter)
    assert adapter._model == ma.DEFAULT_NVIDIA_CHAT_MODEL
    assert adapter._endpoint == ma.DEFAULT_NVIDIA_CHAT_URL
    assert "nvapi-dummy-key-123" not in repr(adapter)

    monkeypatch.setenv("DECISIONLAB_MODEL", "custom/chat-model")
    monkeypatch.setenv("NVIDIA_CHAT_URL", "https://example.invalid/v1/chat/completions")
    custom = NvidiaChatAdapter(timeout_s=12.5)
    assert custom._model == "custom/chat-model"
    assert custom._endpoint == "https://example.invalid/v1/chat/completions"
    assert custom._timeout_s == 12.5


def test_nvidia_chat_request_construction_and_history():
    fake = _FakeHttpClient([_chat_ok("Ready.")])
    adapter = NvidiaChatAdapter(
        api_key="nvapi-dummy-req",
        model="nvidia/nemotron-3.5-lightning-30b-a3b",
        endpoint="https://integrate.api.nvidia.com/v1/chat/completions",
        timeout_s=15.0,
        http_client=fake,
    )
    messages = [
        ChatMessage(role="system", content="You are DecisionLab."),
        ChatMessage(role="user", content="Compare A and B"),
        ChatMessage(
            role="assistant",
            content=None,
            tool_calls=[ToolCall(id="tc_1", name="check_inputs", arguments={"options": ["A", "B"]})],
        ),
        ChatMessage(role="tool", tool_call_id="tc_1", name="check_inputs", content='{"ok": true}'),
    ]
    tools = [
        {
            "name": "check_inputs",
            "description": "Validate decision",
            "parameters": {"type": "object", "properties": {"options": {"type": "array"}}},
        }
    ]

    resp = adapter.generate(messages, tools=tools)
    assert resp.text == "Ready."
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert call["timeout"] == 15.0
    assert call["headers"]["Authorization"] == "Bearer nvapi-dummy-req"
    assert call["headers"]["Content-Type"] == "application/json"

    sent = call["json"]
    assert sent["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert sent["messages"][0] == {"role": "system", "content": "You are DecisionLab."}
    assert sent["messages"][1] == {"role": "user", "content": "Compare A and B"}
    assert sent["messages"][2]["role"] == "assistant"
    assert sent["messages"][2]["tool_calls"][0]["id"] == "tc_1"
    assert sent["messages"][2]["tool_calls"][0]["function"]["name"] == "check_inputs"
    assert sent["messages"][3] == {
        "role": "tool",
        "tool_call_id": "tc_1",
        "content": '{"ok": true}',
    }
    assert sent["tools"][0]["type"] == "function"
    assert sent["tools"][0]["function"]["name"] == "check_inputs"


def test_nvidia_chat_response_parsing_single_multi_empty_and_missing_fields():
    # Single & multiple tool calls without text
    fake = _FakeHttpClient(
        [
            _chat_ok(
                None,
                tool_calls=[
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "check_inputs", "arguments": '{"options": ["A", "B"]}'},
                    },
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "score_options", "arguments": {"options": ["A", "B"]}},
                    },
                ],
                finish_reason="tool_calls",
            ),
            _chat_ok("", finish_reason="stop"),
        ]
    )
    adapter = NvidiaChatAdapter(api_key="nvapi-dummy", http_client=fake)
    first = adapter.generate([ChatMessage(role="user", content="go")])
    assert first.text == ""
    assert first.finish_reason == "tool_calls"
    assert len(first.tool_calls) == 2
    assert first.tool_calls[0] == ToolCall(id="call_1", name="check_inputs", arguments={"options": ["A", "B"]})
    assert first.tool_calls[1] == ToolCall(id="call_2", name="score_options", arguments={"options": ["A", "B"]})
    assert first.usage == {
        "prompt_tokens": 12,
        "completion_tokens": 5,
        "total_tokens": 17,
        "input_tokens": 12,
        "output_tokens": 5,
    }

    second = adapter.generate([ChatMessage(role="user", content="empty")])
    assert second.text == ""
    assert second.tool_calls == []


@pytest.mark.parametrize(
    "status,expected_exc,expected_calls",
    [
        (400, ModelAdapterError, 1),
        (401, ModelConfigError, 1),
        (403, ModelConfigError, 1),
        (429, ModelRateLimitError, 2),
        (500, ModelAdapterError, 2),
        (503, ModelAdapterError, 2),
    ],
)
def test_nvidia_chat_http_error_handling_and_secret_safety(monkeypatch, status, expected_exc, expected_calls):
    monkeypatch.setattr(ma.time, "sleep", lambda _: None)
    secret = "nvapi-DO-NOT-LEAK-999"
    fake = _FakeHttpClient([_FakeHttpResponse(status, {"error": secret}) for _ in range(3)])
    adapter = NvidiaChatAdapter(api_key=secret, max_attempts=2, http_client=fake)
    with pytest.raises(expected_exc) as excinfo:
        adapter.generate([ChatMessage(role="user", content="hi")])
    assert len(fake.calls) == expected_calls
    assert secret not in str(excinfo.value)


def test_nvidia_chat_transport_and_malformed_response_errors(monkeypatch):
    monkeypatch.setattr(ma.time, "sleep", lambda _: None)
    secret = "nvapi-TRANSPORT-SECRET"

    # Connection failure
    conn_fake = _FakeHttpClient([RuntimeError(f"conn failed {secret}"), RuntimeError("conn failed")])
    adapter = NvidiaChatAdapter(api_key=secret, max_attempts=2, http_client=conn_fake)
    with pytest.raises(ModelAdapterError) as excinfo:
        adapter.generate([ChatMessage(role="user", content="hi")])
    assert secret not in str(excinfo.value)

    # Timeout
    to_fake = _FakeHttpClient([TimeoutError("timed out"), TimeoutError("timed out")])
    adapter_to = NvidiaChatAdapter(api_key=secret, max_attempts=2, http_client=to_fake)
    with pytest.raises(ModelTimeoutError):
        adapter_to.generate([ChatMessage(role="user", content="hi")])
    assert len(to_fake.calls) == 2

    # Invalid JSON / empty choices / bad tool args / non-dict message
    class _BadJsonResp:
        status_code = 200
        def json(self):
            raise ValueError("bad json")

    for bad in [
        _BadJsonResp(),
        _FakeHttpResponse(200, {"choices": []}),
        _FakeHttpResponse(200, {"choices": [{"message": "not-a-dict"}]}),
        _FakeHttpResponse(200, {"choices": [{"message": {"content": "x", "tool_calls": [{"function": {"name": "check_inputs", "arguments": "{bad"}}] }}]}),
        _FakeHttpResponse(200, {"choices": [{"message": {"content": "x", "tool_calls": [{"function": {"name": "check_inputs", "arguments": "[1,2]"}}] }}]}),
    ]:
        bad_fake = _FakeHttpClient([bad])
        bad_adapter = NvidiaChatAdapter(api_key=secret, max_attempts=1, http_client=bad_fake)
        with pytest.raises(ModelResponseError):
            bad_adapter.generate([ChatMessage(role="user", content="hi")])


async def test_nvidia_chat_integrates_with_agent_harness_and_approval():
    from backend.harness.agent import AgentHarness

    class _FakeMCP:
        async def list_tools(self):
            return [
                {"name": "check_inputs", "description": "check", "parameters": {"type": "object", "properties": {}}},
                {"name": "score_options", "description": "score", "parameters": {"type": "object", "properties": {}}},
                {"name": "find_flip_points", "description": "flip", "parameters": {"type": "object", "properties": {}}},
            ]

        async def call_tool(self, name, arguments):
            if name == "check_inputs":
                return {"ok": True, "ready": True, "problems": []}
            if name == "score_options":
                return {
                    "ok": True,
                    "ranking": [
                        {"option": "A", "rank": 1, "total": 100.0, "normalized": {"x": 1.0}},
                        {"option": "B", "rank": 2, "total": 50.0, "normalized": {"x": 0.5}},
                    ],
                    "ties": [],
                }
            return {"ok": True, "flip_points": []}

    args = {
        "options": ["A", "B"],
        "criteria": [{"name": "x", "direction": "higher_is_better"}],
        "values": {"A": {"x": 10.0}, "B": {"x": 5.0}},
    }
    scored_args = {**args, "weights": {"x": 5.0}}

    fake = _FakeHttpClient(
        [
            _chat_ok(None, tool_calls=[{"id": "c1", "type": "function", "function": {"name": "check_inputs", "arguments": args}}]),
            _chat_ok(None, tool_calls=[{"id": "c2", "type": "function", "function": {"name": "score_options", "arguments": scored_args}}]),
            _chat_ok(None, tool_calls=[{"id": "c3", "type": "function", "function": {"name": "score_options", "arguments": scored_args}}]),
            _chat_ok("A wins with 100.00 over B (50.00)."),
        ]
    )
    adapter = NvidiaChatAdapter(api_key="nvapi-dummy-harness", http_client=fake)
    harness = AgentHarness(adapter, _FakeMCP())

    turn1 = await harness.handle_user_message("Compare A and B")
    assert turn1.awaiting_approval is True
    assert turn1.proposed_weights == {"x": 5.0}

    harness.record_approval({"x": 5.0})
    turn2 = await harness.handle_user_message("Approved, score now.")
    assert turn2.awaiting_approval is False
    assert "A" in turn2.reply
    assert turn2.verification is not None and turn2.verification.matches is True
