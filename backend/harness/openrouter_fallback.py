"""Phase 4C.2B — OpenRouter zero-cost automatic fallback adapters.

Strict guarantees:
- NVIDIA remains the primary provider for both chat and decision models.
- OpenRouter is used ONLY when DECISIONLAB_FALLBACK_ENABLED=true and the
  primary fails with a transient/availability error (HTTP 429, timeout,
  connection failure, temporary unavailability, HTTP 5xx).
- Zero-cost enforcement: when OPENROUTER_FREE_ONLY=true (default), only
  ``openrouter/free`` (chat) or ``:free``-suffixed models are permitted.
  Conversational models are NEVER substituted for decision models.
- Fallback wraps a single model generation call inside AgentHarness, so
  completed tool calls are never duplicated or replayed.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable

from backend.harness.model_adapter import (
    ChatMessage,
    ModelAdapter,
    ModelAdapterError,
    ModelConfigError,
    ModelRateLimitError,
    ModelResponse,
    ModelResponseError,
    ModelTimeoutError,
    NvidiaChatAdapter,
    NvidiaDecisionAdapter,
)

DEFAULT_OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_DECISION_URL = "https://openrouter.ai/api/v1/decisions"
DEFAULT_OPENROUTER_CHAT_MODEL = "openrouter/free"
DEFAULT_OPENROUTER_FREE_DECISION_MODEL = "perplexity/pplx-decider-v1.3:free"


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def is_free_openrouter_model(model_id: str, *, kind: str) -> bool:
    """Return True strictly for verified zero-cost OpenRouter model identifiers."""
    clean = (model_id or "").strip().lower()
    if not clean:
        return False
    if kind == "chat" and clean == "openrouter/free":
        return True
    return clean.endswith(":free")


def validate_openrouter_model(
    model_id: str,
    *,
    kind: str,
    free_only: bool = True,
) -> str:
    """Validate OpenRouter model ID and fail closed if paid when free_only=True."""
    clean = (model_id or "").strip()
    if not clean:
        raise ModelConfigError(
            f"No OpenRouter {kind} model configured; refusing to substitute another model type."
        )
    if kind == "decision" and clean.lower() == "openrouter/free":
        raise ModelConfigError(
            "Cannot use conversational router 'openrouter/free' as a decision model."
        )
    if free_only and not is_free_openrouter_model(clean, kind=kind):
        raise ModelConfigError(
            f"Rejected non-free OpenRouter {kind} model {clean!r} because OPENROUTER_FREE_ONLY=true."
        )
    return clean


class OpenRouterChatAdapter(NvidiaChatAdapter):
    """OpenAI-compatible conversational/tool-calling adapter for OpenRouter."""

    provider_name = "openrouter_chat"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        endpoint: str | None = None,
        timeout_s: float = 45.0,
        max_attempts: int = 2,
        free_only: bool | None = None,
        http_client: Any | None = None,
    ) -> None:
        resolved_free_only = (
            _env_bool("OPENROUTER_FREE_ONLY", True) if free_only is None else bool(free_only)
        )
        chosen_model = (
            model if model is not None else os.getenv("OPENROUTER_CHAT_MODEL") or DEFAULT_OPENROUTER_CHAT_MODEL
        ).strip()
        validated_model = validate_openrouter_model(
            chosen_model, kind="chat", free_only=resolved_free_only
        )
        raw_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY")
        clean_key = raw_key.strip() if isinstance(raw_key, str) else ""
        if not clean_key:
            raise ModelConfigError("no OpenRouter API key configured; set OPENROUTER_API_KEY")
        self._free_only = resolved_free_only
        super().__init__(
            api_key=clean_key,
            model=validated_model,
            endpoint=(endpoint or os.getenv("OPENROUTER_CHAT_URL") or DEFAULT_OPENROUTER_CHAT_URL).strip(),
            timeout_s=timeout_s,
            max_attempts=max_attempts,
            http_client=http_client,
        )

    def __repr__(self) -> str:
        return (
            f"OpenRouterChatAdapter(model={self._model!r}, endpoint={self._endpoint!r}, "
            f"free_only={self._free_only!r}, max_attempts={self._max_attempts!r})"
        )


class OpenRouterDecisionAdapter(NvidiaDecisionAdapter):
    """Structured Decisions API adapter for OpenRouter (/api/v1/decisions)."""

    provider_name = "openrouter_decision"

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        endpoint: str | None = None,
        timeout_s: float = 30.0,
        max_attempts: int = 2,
        free_only: bool | None = None,
        http_client: Any | None = None,
    ) -> None:
        resolved_free_only = (
            _env_bool("OPENROUTER_FREE_ONLY", True) if free_only is None else bool(free_only)
        )
        chosen_model = (
            model if model is not None else os.getenv("OPENROUTER_DECISION_MODEL") or ""
        ).strip()
        validated_model = validate_openrouter_model(
            chosen_model, kind="decision", free_only=resolved_free_only
        )
        raw_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY")
        clean_key = raw_key.strip() if isinstance(raw_key, str) else ""
        if not clean_key:
            raise ModelConfigError("no OpenRouter API key configured; set OPENROUTER_API_KEY")
        self._free_only = resolved_free_only
        super().__init__(
            model=validated_model,
            api_key=clean_key,
            endpoint=(endpoint or os.getenv("OPENROUTER_DECISION_URL") or DEFAULT_OPENROUTER_DECISION_URL).strip(),
            timeout_s=timeout_s,
            max_attempts=max_attempts,
            http_client=http_client,
        )

    def __repr__(self) -> str:
        return (
            f"OpenRouterDecisionAdapter(model={self._model!r}, endpoint={self._endpoint!r}, "
            f"free_only={self._free_only!r}, max_attempts={self._max_attempts!r})"
        )


def _is_fallback_eligible(exc: Exception) -> bool:
    """Trigger fallback ONLY on transient availability failures."""
    if isinstance(exc, (ModelConfigError, ModelResponseError)):
        return False
    if isinstance(exc, (ModelTimeoutError, ModelRateLimitError)):
        return True
    if isinstance(exc, ModelAdapterError):
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "http 429",
                "http 5",
                "server error",
                "timed out",
                "timeout",
                "connect",
                "unavailable",
                "temporary",
                "remoteprotocol",
            )
        )
    return False


class FallbackModelAdapter:
    """Wraps a primary adapter (NVIDIA) with an optional secondary (OpenRouter).

    - Tracks primary cooldown window for automatic recovery back to NVIDIA.
    - Tracks fallback events and per-provider latency via optional hooks.
    - Never catches UsageLimitError or quota exhaustion.
    - Never substitutes chat models for decision models.
    """

    def __init__(
        self,
        primary: ModelAdapter,
        secondary: ModelAdapter | None = None,
        *,
        primary_name: str = "nvidia",
        secondary_name: str = "openrouter",
        cooldown_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.primary = primary
        self.secondary = secondary
        self.primary_name = primary_name
        self.secondary_name = secondary_name
        self.cooldown_s = max(0.0, float(cooldown_s))
        self._clock = clock
        self._primary_cooldown_until = 0.0
        self.fallback_count = 0
        self.last_provider_used: str = primary_name
        self.last_fallback_reason: str | None = None
        self.last_latency_ms: int | None = None
        self._on_fallback: Callable[[str, str, str], None] | None = None

    def set_attempt_hooks(
        self,
        make_hooks: Callable[[str, str | None], tuple[Callable[..., None], Callable[..., None]]],
    ) -> None:
        """Attach provider-specific usage/outcome hooks to primary and secondary."""
        p_model = getattr(self.primary, "_model", None)
        p_before, p_after = make_hooks(self.primary_name, p_model)
        self.primary._before_attempt = p_before  # type: ignore[attr-defined]
        self.primary._after_attempt = p_after  # type: ignore[attr-defined]
        if self.secondary is not None:
            s_model = getattr(self.secondary, "_model", None)
            s_before, s_after = make_hooks(self.secondary_name, s_model)
            self.secondary._before_attempt = s_before  # type: ignore[attr-defined]
            self.secondary._after_attempt = s_after  # type: ignore[attr-defined]

    def _in_cooldown(self) -> bool:
        return self._clock() < self._primary_cooldown_until

    def _start_cooldown(self) -> None:
        if self.cooldown_s > 0:
            self._primary_cooldown_until = self._clock() + self.cooldown_s

    def _clear_cooldown(self) -> None:
        self._primary_cooldown_until = 0.0

    def _invoke(
        self,
        adapter: ModelAdapter,
        provider_name: str,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None,
    ) -> ModelResponse:
        t0 = self._clock()
        resp = adapter.generate(messages, tools=tools)
        self.last_latency_ms = max(0, int((self._clock() - t0) * 1000))
        self.last_provider_used = provider_name
        return resp

    def generate(
        self,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        # Try secondary directly only while primary is cooling down.
        if self.secondary is not None and self._in_cooldown():
            try:
                resp = self._invoke(self.secondary, self.secondary_name, messages, tools)
                return resp
            except ModelAdapterError:
                # Secondary failed during cooldown; fall through to probe primary below.
                pass

        primary_error: ModelAdapterError | None = None
        try:
            resp = self._invoke(self.primary, self.primary_name, messages, tools)
            self._clear_cooldown()
            self.last_fallback_reason = None
            return resp
        except ModelAdapterError as exc:
            primary_error = exc
            if self.secondary is None or not _is_fallback_eligible(exc):
                raise
            self._start_cooldown()
            reason = type(exc).__name__
            self.fallback_count += 1
            self.last_fallback_reason = reason
            if self._on_fallback is not None:
                self._on_fallback(self.primary_name, self.secondary_name, reason)

        try:
            return self._invoke(self.secondary, self.secondary_name, messages, tools)
        except ModelAdapterError:
            raise ModelAdapterError(
                "Both primary and fallback AI providers are temporarily unavailable. "
                "You can continue using manual Workspace and scoring tools."
            ) from primary_error
