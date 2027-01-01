"""DecisionLab model adapter — provider-specific LLM communication (Module 4).

All provider-specific code lives here. The harness talks to the model only
through the neutral ``ChatMessage`` / ``ToolCall`` / ``ModelResponse`` types and
the ``generate(messages, tools=None)`` method, so the provider can be changed
without touching the rest of DecisionLab.

Provider: NVIDIA Decision API (``/v1/systemone``) or Gemini API (``google-genai``).
Configuration comes from the environment (optionally loaded from ``.env``):

- ``DECISIONLAB_PROVIDER`` — default ``"nvidia"`` (``"nvidia"`` or ``"gemini"``;
  unknown -> ``ModelConfigError``)
- ``DECISIONLAB_MODEL``    — optional model name override
- ``NVIDIA_API_KEY``       — API key for NVIDIA provider (never logged or shown)
- ``NVIDIA_API_BASE_URL``  — optional override for ``https://integrate.api.nvidia.com/v1/systemone``
- ``GEMINI_API_KEY`` or ``GOOGLE_API_KEY`` — API key for Gemini provider (never logged or shown)

Timeouts and bounded retries: timeout failures, rate limits and server errors
are retried with capped exponential backoff up to ``max_attempts``; config,
auth and malformed-response errors are never retried.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

try:  # httpx powers google-genai; imported only for timeout classification
    import httpx as _httpx
except Exception:  # pragma: no cover - httpx is a google-genai dependency
    _httpx = None  # type: ignore[assignment]

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover - python-dotenv is a declared dependency
    def load_dotenv(*args: Any, **kwargs: Any) -> bool:  # type: ignore[misc]
        return False


DEFAULT_PROVIDER = "nvidia"
DEFAULT_MODEL = "nvidia/nemotron-3.5-decision-8b"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_NVIDIA_URL = "https://integrate.api.nvidia.com/v1/systemone"

Role = Literal["system", "user", "assistant", "tool"]


class ModelAdapterError(Exception):
    """Base error for model adapter failures."""


class ModelConfigError(ModelAdapterError):
    """Missing/invalid configuration (missing API key, unsupported provider)."""


class ModelTimeoutError(ModelAdapterError):
    """The provider request timed out after retries."""


class ModelRateLimitError(ModelAdapterError):
    """The provider rate-limited the request after retries."""


class ModelResponseError(ModelAdapterError):
    """The provider response was malformed or an unsupported tool-call shape."""


@dataclass
class ToolCall:
    """A neutral tool-call request produced by the model."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatMessage:
    """A neutral chat message exchanged between harness and adapter."""

    role: Role
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


@dataclass
class ModelResponse:
    """A normalized model response (text and/or tool requests)."""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    finish_reason: str | None = None


class ModelAdapter(Protocol):
    """Stable interface the harness uses to talk to any model provider."""

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse: ...


def _classify_error(exc: Exception) -> tuple[str, ModelAdapterError]:
    """Return (kind, mapped_error) for a provider exception without secrets.

    kind is one of: "timeout", "rate_limit", "config", "server", "adapter".
    """
    # Timeouts: builtin TimeoutError or httpx timeout types.
    if isinstance(exc, TimeoutError) or (
        _httpx is not None and isinstance(exc, _httpx.TimeoutException)
    ):
        return "timeout", ModelTimeoutError("model request timed out")

    # Connection failures / temporary unavailability.
    if isinstance(exc, ConnectionError) or (
        _httpx is not None
        and isinstance(exc, (_httpx.ConnectError, _httpx.RemoteProtocolError))
    ):
        return "connection", ModelAdapterError(
            f"model provider connection failed ({type(exc).__name__})"
        )

    # google-genai API errors carry an HTTP code and sanitized message.
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        message = str(getattr(exc, "message", "") or "")
        lowered = message.lower()
        if code == 429 or "resource_exhausted" in lowered or "rate limit" in lowered or "quota" in lowered:
            return "rate_limit", ModelRateLimitError(
                f"model provider rate limit exceeded (HTTP {code})"
            )
        if code in (401, 403):
            return "config", ModelConfigError(
                f"model provider rejected the credentials (HTTP {code})"
            )
        if isinstance(code, int) and code >= 500:
            return "server", ModelAdapterError(
                f"model provider server error (HTTP {code})"
            )
        return "adapter", ModelAdapterError(
            f"model provider request failed (HTTP {code})"
        )

    # Some SDK transports raise dedicated timeout-ish errors.
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return "timeout", ModelTimeoutError("model request timed out")

    return "adapter", ModelAdapterError(
        f"model request failed ({type(exc).__name__})"
    )


def _tool_content_to_response(content: str | None) -> dict[str, Any]:
    """Convert a tool-result string to a Gemini function-response dict."""
    if content is None:
        return {"result": None}
    import json

    try:
        parsed = json.loads(content)
    except (TypeError, ValueError):
        return {"result": content}
    if isinstance(parsed, dict):
        return parsed
    return {"result": parsed}


def _messages_to_contents(
    messages: list[ChatMessage],
) -> tuple[str | None, list[genai_types.Content]]:
    """Convert neutral messages to Gemini system instruction + contents."""
    system_parts: list[str] = []
    contents: list[genai_types.Content] = []
    tool_names_by_id: dict[str, str] = {}

    for msg in messages:
        if msg.role == "system":
            if msg.content:
                system_parts.append(msg.content)
        elif msg.role == "user":
            contents.append(
                genai_types.Content(
                    role="user",
                    parts=[genai_types.Part.from_text(text=msg.content or "")],
                )
            )
        elif msg.role == "assistant":
            parts: list[genai_types.Part] = []
            if msg.content:
                parts.append(genai_types.Part.from_text(text=msg.content))
            for tc in msg.tool_calls or []:
                tool_names_by_id[tc.id] = tc.name
                parts.append(
                    genai_types.Part.from_function_call(
                        name=tc.name,
                        args=dict(tc.arguments or {}),
                    )
                )
            if not parts:
                parts.append(genai_types.Part.from_text(text=""))
            contents.append(genai_types.Content(role="model", parts=parts))
        elif msg.role == "tool":
            name = msg.name or tool_names_by_id.get(msg.tool_call_id or "", "tool")
            contents.append(
                genai_types.Content(
                    role="user",
                    parts=[
                        genai_types.Part.from_function_response(
                            name=name,
                            response=_tool_content_to_response(msg.content),
                        )
                    ],
                )
            )
        else:  # pragma: no cover - Literal guards normal callers
            raise ModelResponseError(f"unsupported message role: {msg.role!r}")

    system_instruction = "\n\n".join(system_parts) if system_parts else None
    return system_instruction, contents


def _tools_to_gemini(
    tools: list[dict[str, Any]] | None,
) -> list[genai_types.Tool] | None:
    """Convert neutral tool specs to Gemini function declarations."""
    if not tools:
        return None
    declarations: list[genai_types.FunctionDeclaration] = []
    for spec in tools:
        try:
            name = spec["name"]
            description = spec.get("description", "")
            parameters = spec.get("parameters") or {"type": "object", "properties": {}}
        except (KeyError, TypeError) as exc:
            raise ModelResponseError("malformed tool definition passed to adapter") from exc
        declarations.append(
            genai_types.FunctionDeclaration(
                name=str(name),
                description=str(description),
                parameters_json_schema=dict(parameters),
            )
        )
    return [genai_types.Tool(function_declarations=declarations)]


def _parse_response(response: Any, model_name: str) -> ModelResponse:
    """Parse a Gemini GenerateContentResponse into a neutral ModelResponse."""
    candidates = getattr(response, "candidates", None) or []
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    finish_reason: str | None = None

    if candidates:
        candidate = candidates[0]
        fr = getattr(candidate, "finish_reason", None)
        if fr is not None:
            finish_reason = getattr(fr, "value", None) or str(fr)
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            fc = getattr(part, "function_call", None)
            if fc is not None:
                name = getattr(fc, "name", None)
                args = getattr(fc, "args", None)
                if args is None:
                    args = {}
                if not isinstance(name, str) or not name:
                    raise ModelResponseError("tool call is missing a function name")
                if not isinstance(args, dict):
                    raise ModelResponseError(
                        f"tool call {name!r} arguments are not a JSON object"
                    )
                call_id = getattr(fc, "id", None) or f"call_{len(tool_calls)}"
                tool_calls.append(
                    ToolCall(id=str(call_id), name=name, arguments=dict(args))
                )
                continue
            part_text = getattr(part, "text", None)
            if isinstance(part_text, str) and part_text and not getattr(part, "thought", False):
                text_parts.append(part_text)
    else:
        # Some SDK responses expose text directly; otherwise malformed/empty.
        direct_text = getattr(response, "text", None)
        if isinstance(direct_text, str) and direct_text:
            text_parts.append(direct_text)
        else:
            raise ModelResponseError("model response contained no candidates")

    usage: dict[str, int] = {}
    usage_meta = getattr(response, "usage_metadata", None)
    if usage_meta is not None:
        prompt_tokens = getattr(usage_meta, "prompt_token_count", None)
        response_tokens = getattr(usage_meta, "response_token_count", None)
        if prompt_tokens is not None:
            usage["input_tokens"] = int(prompt_tokens)
        if response_tokens is not None:
            usage["output_tokens"] = int(response_tokens)

    return ModelResponse(
        text="".join(text_parts),
        tool_calls=tool_calls,
        model=model_name,
        usage=usage,
        finish_reason=finish_reason,
    )


class GeminiAdapter:
    """ModelAdapter implementation for the Gemini API (google-genai SDK)."""

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        *,
        timeout_s: float = 30.0,
        max_attempts: int = 3,
        client: Any | None = None,
    ) -> None:
        self._model = model or os.getenv("DECISIONLAB_MODEL") or DEFAULT_GEMINI_MODEL
        self._timeout_s = float(timeout_s)
        self._max_attempts = max(1, int(max_attempts))
        if client is not None:
            self._api_key = api_key
            self._client = client
            return
        self._api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not self._api_key:
            raise ModelConfigError(
                "no Gemini API key configured; set GEMINI_API_KEY (or GOOGLE_API_KEY)"
            )
        if True:
            http_options = genai_types.HttpOptions(
                timeout=int(self._timeout_s * 1000)
            )
            self._client = genai.Client(api_key=self._api_key, http_options=http_options)

    def __repr__(self) -> str:  # never expose the API key
        return (
            f"GeminiAdapter(model={self._model!r}, timeout_s={self._timeout_s!r}, "
            f"max_attempts={self._max_attempts!r})"
        )

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        system_instruction, contents = _messages_to_contents(messages)
        gemini_tools = _tools_to_gemini(tools)
        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=gemini_tools,
        )

        last_error: ModelAdapterError | None = None
        before_attempt = getattr(self, "_before_attempt", None)
        after_attempt = getattr(self, "_after_attempt", None)
        for attempt in range(self._max_attempts):
            if before_attempt is not None:
                before_attempt(is_retry=(attempt > 0))
            try:
                response = self._client.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                )
                parsed = _parse_response(response, self._model)
                if after_attempt is not None:
                    after_attempt(succeeded=True, model=parsed.model, usage=parsed.usage, reason=None)
                return parsed
            except ModelAdapterError as exc:
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason=type(exc).__name__)
                raise
            except Exception as exc:  # map + retry only safe kinds
                kind, mapped = _classify_error(exc)
                last_error = mapped
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason=kind)
                retryable = kind in ("timeout", "rate_limit", "server", "connection")
                if not retryable or attempt >= self._max_attempts - 1:
                    raise mapped from None
                # capped exponential backoff: 1s, 2s, 4s, ... capped at 10s
                time.sleep(min(1.0 * (2 ** attempt), 10.0))

        # Unreachable: loop either returns or raises.
        raise last_error or ModelAdapterError("model request failed")


def _classify_http_status(code: int) -> tuple[str, ModelAdapterError]:
    """Classify an HTTP status code without exposing secrets or raw payloads."""
    if code == 429:
        return "rate_limit", ModelRateLimitError(
            f"model provider rate limit exceeded (HTTP {code})"
        )
    if code in (401, 403):
        return "config", ModelConfigError(
            f"model provider rejected the credentials (HTTP {code})"
        )
    if code >= 500:
        return "server", ModelAdapterError(
            f"model provider server error (HTTP {code})"
        )
    return "adapter", ModelAdapterError(
        f"model provider request failed (HTTP {code})"
    )


def _messages_to_state(messages: list[ChatMessage]) -> str:
    """Serialize neutral chat messages into a compact state string for SystemOne."""
    lines: list[str] = []
    for msg in messages:
        if msg.role == "system":
            continue
        if msg.content:
            lines.append(f"{msg.role}: {msg.content}")
    return "\n".join(lines).strip() or "empty conversation"


class NvidiaDecisionAdapter:
    """ModelAdapter for NVIDIA's structured decision endpoint (/v1/systemone).

    Targets ``nvidia/nemotron-3.5-decision-8b`` by default. This model answers
    typed classification/routing/rubric questions in JSON rather than generating
    free-form prose or OpenAI-style tool calls. All numeric scoring and
    flip-point math remains in ``backend/core/``.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        *,
        endpoint: str | None = None,
        timeout_s: float = 30.0,
        max_attempts: int = 3,
        http_client: Any | None = None,
    ) -> None:
        self._model = (
            model or os.getenv("DECISIONLAB_MODEL") or DEFAULT_MODEL
        ).strip()
        self._endpoint = (
            endpoint or os.getenv("NVIDIA_API_BASE_URL") or DEFAULT_NVIDIA_URL
        ).strip()
        self._timeout_s = float(timeout_s)
        self._max_attempts = max(1, int(max_attempts))
        self._http_client = http_client

        raw_key = api_key if api_key is not None else os.getenv("NVIDIA_API_KEY")
        self._api_key = raw_key.strip() if isinstance(raw_key, str) else None
        if not self._api_key:
            raise ModelConfigError(
                "no NVIDIA API key configured; set NVIDIA_API_KEY"
            )

    def __repr__(self) -> str:  # never expose the API key
        return (
            f"NvidiaDecisionAdapter(model={self._model!r}, endpoint={self._endpoint!r}, "
            f"timeout_s={self._timeout_s!r}, max_attempts={self._max_attempts!r})"
        )

    def decide(
        self,
        state: str,
        questions: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Call NVIDIA's /v1/systemone endpoint with structured questions."""
        if _httpx is None and self._http_client is None:
            raise ModelConfigError("httpx is required for NvidiaDecisionAdapter")

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._model,
            "state": state,
            "questions": questions,
        }

        last_error: ModelAdapterError | None = None
        before_attempt = getattr(self, "_before_attempt", None)
        after_attempt = getattr(self, "_after_attempt", None)
        for attempt in range(self._max_attempts):
            if before_attempt is not None:
                before_attempt(is_retry=(attempt > 0))
            try:
                if self._http_client is not None:
                    response = self._http_client.post(
                        self._endpoint,
                        headers=headers,
                        json=payload,
                        timeout=self._timeout_s,
                    )
                else:
                    response = _httpx.post(
                        self._endpoint,
                        headers=headers,
                        json=payload,
                        timeout=self._timeout_s,
                    )
            except Exception as exc:
                kind, mapped = _classify_error(exc)
                last_error = mapped
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason=kind)
                retryable = kind in ("timeout", "rate_limit", "server", "connection")
                if not retryable or attempt >= self._max_attempts - 1:
                    raise mapped from None
                time.sleep(min(1.0 * (2 ** attempt), 10.0))
                continue

            status_code = getattr(response, "status_code", 0)
            if status_code >= 400:
                kind, mapped = _classify_http_status(int(status_code))
                last_error = mapped
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason=f"http_{status_code}")
                retryable = kind in ("rate_limit", "server")
                if not retryable or attempt >= self._max_attempts - 1:
                    raise mapped from None
                time.sleep(min(1.0 * (2 ** attempt), 10.0))
                continue

            try:
                data = response.json()
            except Exception:
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_json")
                raise ModelResponseError(
                    "NVIDIA decision endpoint returned non-JSON content"
                ) from None

            if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_response")
                raise ModelResponseError(
                    "NVIDIA decision endpoint response missing 'answers' object"
                )
            if after_attempt is not None:
                after_attempt(succeeded=True, model=self._model, usage=data.get("usage") or {}, reason=None)
            return data

        raise last_error or ModelAdapterError("model request failed")

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        """Classify conversation state via /v1/systemone and return a neutral summary.

        Never calculates scores, invents values, or records weight approval.
        """
        state = _messages_to_state(messages)
        questions: dict[str, dict[str, Any]] = {
            "intent": {
                "type": "choice",
                "instructions": "What is the user trying to do in this decision worksheet?",
                "criteria": {
                    "define_decision": "Adding or describing options, criteria, or values",
                    "adjust_weights": "Discussing or changing criterion importance weights",
                    "request_scoring": "Asking to score options, rank choices, or see flip points",
                    "other": "General question or unrelated message",
                },
            },
            "inputs_complete": {
                "type": "noul",
                "instructions": "Does the conversation include concrete options, criteria, and numeric values?",
                "criteria": {
                    "true": "At least two options, one criterion, and numeric values are stated",
                    "false": "Options, criteria, or numeric values are missing or unclear",
                },
            },
        }
        data = self.decide(state, questions)
        answers = data.get("answers", {})
        intent = (answers.get("intent") or {}).get("choice") or "other"
        raw_complete = (answers.get("inputs_complete") or {}).get("noul")
        complete_pct = (
            f"{round(float(raw_complete) * 100)}%"
            if isinstance(raw_complete, (int, float))
            else "unknown"
        )
        raw_usage = data.get("usage") or {}
        usage: dict[str, int] = {}
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "input_tokens",
            "output_tokens",
        ):
            val = raw_usage.get(key)
            if isinstance(val, int):
                usage[key] = val

        summary = (
            f"Decision classifier ({self._model}) detected intent '{intent}' "
            f"(inputs complete confidence: {complete_pct}). "
            f"{self._model} returns structured decisions rather than free-form "
            "chat or tool calls; review your options and weights on the decision sheet and "
            "use check, approve, score, and flip-point actions for exact backend math."
        )
        return ModelResponse(
            text=summary,
            tool_calls=[],
            model=data.get("model") or self._model,
            usage=usage,
            finish_reason="stop",
        )


DEFAULT_NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
DEFAULT_NVIDIA_CHAT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"


class NvidiaChatAdapter:
    """Conversational & tool-calling adapter for NVIDIA /v1/chat/completions."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        endpoint: str | None = None,
        timeout_s: float = 45.0,
        max_attempts: int = 3,
        http_client: Any | None = None,
    ) -> None:
        self._model = (
            model or os.getenv("DECISIONLAB_MODEL") or DEFAULT_NVIDIA_CHAT_MODEL
        ).strip()
        self._endpoint = (
            endpoint or os.getenv("NVIDIA_CHAT_URL") or DEFAULT_NVIDIA_CHAT_URL
        ).strip()
        self._timeout_s = float(timeout_s)
        self._max_attempts = max(1, int(max_attempts))
        self._http_client = http_client

        raw_key = api_key if api_key is not None else os.getenv("NVIDIA_API_KEY")
        self._api_key = raw_key.strip() if isinstance(raw_key, str) else None
        if not self._api_key:
            raise ModelConfigError(
                "no NVIDIA API key configured; set NVIDIA_API_KEY"
            )

    def __repr__(self) -> str:  # never expose the API key
        return (
            f"NvidiaChatAdapter(model={self._model!r}, endpoint={self._endpoint!r}, "
            f"timeout_s={self._timeout_s!r}, max_attempts={self._max_attempts!r})"
        )

    @staticmethod
    def _to_openai_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
        import json as _json

        out: list[dict[str, Any]] = []
        for msg in messages:
            if msg.role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.tool_call_id or "call_0",
                        "content": msg.content or "",
                    }
                )
            elif msg.role == "assistant" and msg.tool_calls:
                out.append(
                    {
                        "role": "assistant",
                        "content": msg.content or None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": _json.dumps(tc.arguments),
                                },
                            }
                            for tc in msg.tool_calls
                        ],
                    }
                )
            else:
                out.append({"role": msg.role, "content": msg.content or ""})
        return out

    @staticmethod
    def _to_openai_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        formatted: list[dict[str, Any]] = []
        for tool in tools:
            schema = tool.get("inputSchema") or tool.get("parameters") or {"type": "object", "properties": {}}
            formatted.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool.get("description", ""),
                        "parameters": schema,
                    },
                }
            )
        return formatted

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        import json as _json

        if _httpx is None and self._http_client is None:
            raise ModelConfigError("httpx is required for NvidiaChatAdapter")

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": self._to_openai_messages(messages),
        }
        formatted_tools = self._to_openai_tools(tools)
        if formatted_tools:
            payload["tools"] = formatted_tools

        last_error: ModelAdapterError | None = None
        before_attempt = getattr(self, "_before_attempt", None)
        after_attempt = getattr(self, "_after_attempt", None)
        for attempt in range(self._max_attempts):
            if before_attempt is not None:
                before_attempt(is_retry=(attempt > 0))
            try:
                if self._http_client is not None:
                    response = self._http_client.post(
                        self._endpoint,
                        headers=headers,
                        json=payload,
                        timeout=self._timeout_s,
                    )
                else:
                    response = _httpx.post(
                        self._endpoint,
                        headers=headers,
                        json=payload,
                        timeout=self._timeout_s,
                    )
            except Exception as exc:
                kind, mapped = _classify_error(exc)
                last_error = mapped
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason=kind)
                retryable = kind in ("timeout", "rate_limit", "server", "connection")
                if not retryable or attempt >= self._max_attempts - 1:
                    raise mapped from None
                time.sleep(min(1.0 * (2 ** attempt), 10.0))
                continue

            status_code = getattr(response, "status_code", 0)
            if status_code >= 400:
                kind, mapped = _classify_http_status(int(status_code))
                last_error = mapped
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason=f"http_{status_code}")
                retryable = kind in ("rate_limit", "server")
                if not retryable or attempt >= self._max_attempts - 1:
                    raise mapped from None
                time.sleep(min(1.0 * (2 ** attempt), 10.0))
                continue

            try:
                data = response.json()
                choice = data["choices"][0]
                message = choice["message"]
                if not isinstance(message, dict):
                    raise TypeError("message must be an object")
            except Exception:
                if after_attempt is not None:
                    after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_json")
                raise ModelResponseError("NVIDIA chat endpoint returned malformed JSON") from None

            tool_calls: list[ToolCall] = []
            for idx, raw_tc in enumerate(message.get("tool_calls") or []):
                if not isinstance(raw_tc, dict):
                    if after_attempt is not None:
                        after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_tool_call")
                    raise ModelResponseError("NVIDIA chat endpoint returned invalid tool call")
                fn = raw_tc.get("function") or {}
                if not isinstance(fn, dict) or not fn.get("name"):
                    if after_attempt is not None:
                        after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_tool_function")
                    raise ModelResponseError("NVIDIA chat endpoint returned invalid tool function")
                raw_args = fn.get("arguments") or "{}"
                try:
                    parsed_args = _json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    if after_attempt is not None:
                        after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_tool_args")
                    raise ModelResponseError("NVIDIA chat endpoint returned invalid tool arguments") from None
                if not isinstance(parsed_args, dict):
                    if after_attempt is not None:
                        after_attempt(succeeded=False, model=self._model, usage={}, reason="invalid_tool_args")
                    raise ModelResponseError("NVIDIA chat endpoint tool arguments must be a JSON object")
                tool_calls.append(
                    ToolCall(
                        id=str(raw_tc.get("id") or f"call_{idx}"),
                        name=str(fn.get("name") or ""),
                        arguments=parsed_args,
                    )
                )

            raw_usage = data.get("usage") or {}
            usage = {
                k: int(v)
                for k, v in raw_usage.items()
                if k in ("prompt_tokens", "completion_tokens", "total_tokens")
                and isinstance(v, int)
                and not isinstance(v, bool)
            }
            if "prompt_tokens" in usage:
                usage["input_tokens"] = usage["prompt_tokens"]
            if "completion_tokens" in usage:
                usage["output_tokens"] = usage["completion_tokens"]
            model_name = data.get("model") or self._model
            if after_attempt is not None:
                after_attempt(succeeded=True, model=model_name, usage=usage, reason=None)
            content = message.get("content")
            return ModelResponse(
                text=content if isinstance(content, str) else "",
                tool_calls=tool_calls,
                model=model_name,
                usage=usage,
                finish_reason=choice.get("finish_reason"),
            )

        raise last_error or ModelAdapterError("model request failed")


def _maybe_wrap_fallback(
    primary: ModelAdapter,
    *,
    resolved_provider: str,
) -> ModelAdapter:
    """Wrap primary NVIDIA adapter with OpenRouter fallback when explicitly enabled."""
    enabled = (os.getenv("DECISIONLAB_FALLBACK_ENABLED") or "").strip().lower() in (
        "1", "true", "yes", "on"
    )
    if not enabled:
        return primary
    fb_provider = (os.getenv("DECISIONLAB_FALLBACK_PROVIDER") or "openrouter").strip().lower()
    if fb_provider != "openrouter":
        raise ModelConfigError(f"unsupported fallback provider: {fb_provider!r}")

    from backend.harness.openrouter_fallback import (
        FallbackModelAdapter,
        OpenRouterChatAdapter,
        OpenRouterDecisionAdapter,
    )

    try:
        cooldown_s = max(0.0, float(os.getenv("DECISIONLAB_FALLBACK_COOLDOWN_S") or "60"))
    except ValueError:
        cooldown_s = 60.0

    if resolved_provider == "nvidia_chat":
        secondary: ModelAdapter = OpenRouterChatAdapter()
        return FallbackModelAdapter(
            primary,
            secondary,
            primary_name="nvidia_chat",
            secondary_name="openrouter_chat",
            cooldown_s=cooldown_s,
        )
    if resolved_provider == "nvidia":
        # Strictly requires OPENROUTER_DECISION_MODEL (free-only); never substitutes chat.
        secondary = OpenRouterDecisionAdapter()
        return FallbackModelAdapter(
            primary,
            secondary,
            primary_name="nvidia",
            secondary_name="openrouter_decision",
            cooldown_s=cooldown_s,
        )
    return primary


def create_adapter(
    provider: str | None = None,
    model: str | None = None,
) -> ModelAdapter:
    """Create a configured adapter from the environment (default: NVIDIA)."""
    load_dotenv()
    resolved = (provider or os.getenv("DECISIONLAB_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
    if resolved == "nvidia_chat":
        primary: ModelAdapter = NvidiaChatAdapter(model=model or os.getenv("DECISIONLAB_MODEL") or None)
        return _maybe_wrap_fallback(primary, resolved_provider=resolved)
    if resolved == "nvidia":
        primary = NvidiaDecisionAdapter(model=model or os.getenv("DECISIONLAB_MODEL") or None)
        return _maybe_wrap_fallback(primary, resolved_provider=resolved)
    if resolved in ("gemini", "google"):
        return GeminiAdapter(model=model or os.getenv("DECISIONLAB_MODEL") or None)
    raise ModelConfigError(f"unsupported model provider: {resolved!r}")
