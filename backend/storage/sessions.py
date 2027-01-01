"""Atomic, local file-based persistence for serializable chat sessions.

Only non-secret, serializable session state is stored:
- session_id, decision_id, decision_revision, timestamps, schema_version
- conversation messages (trimmed safely without orphan tool results)
- decision context (options, criteria, values, stage, last results)

Never persisted:
- API keys, authorization headers, environment secrets
- live MCP connections, HTTP clients, async locks, running tasks
- active weight approvals (always reset to unapproved on restore)
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.harness.context import ConversationContext, DecisionState
from backend.harness.model_adapter import ChatMessage, ToolCall
from backend.storage.logs import redact
from backend.storage.store import (
    StorageError,
    atomic_write_json,
    cleanup_abandoned_temp_files,
)

SESSION_SCHEMA_VERSION = 1
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_ALLOWED_ROLES = {"system", "user", "assistant", "tool"}


def _utc_timestamp(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc) if ts is not None else datetime.now(timezone.utc)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


@dataclass
class SessionConfig:
    """Configurable session expiration, retention, and resource limits."""

    idle_timeout_s: float = 3600.0
    pending_approval_timeout_s: float = 900.0
    max_active_sessions: int = 100
    max_messages_per_session: int = 100
    persisted_retention_s: float = 7 * 86400.0
    cleanup_interval_s: float = 300.0

    @classmethod
    def from_env(cls) -> "SessionConfig":
        return cls(
            idle_timeout_s=_env_float("DECISIONLAB_SESSION_IDLE_TIMEOUT_S", 3600.0),
            pending_approval_timeout_s=_env_float("DECISIONLAB_APPROVAL_TIMEOUT_S", 900.0),
            max_active_sessions=_env_int("DECISIONLAB_MAX_ACTIVE_SESSIONS", 100),
            max_messages_per_session=_env_int("DECISIONLAB_MAX_MESSAGES_PER_SESSION", 100),
            persisted_retention_s=_env_float("DECISIONLAB_SESSION_RETENTION_S", 7 * 86400.0),
            cleanup_interval_s=_env_float("DECISIONLAB_CLEANUP_INTERVAL_S", 300.0),
        )


def generate_session_id() -> str:
    """Generate a cryptographically random URL-safe session identifier."""
    return f"sess-{secrets.token_urlsafe(18)}"


def validate_session_id(session_id: str) -> str:
    key = (session_id or "").strip()
    if not _SESSION_ID_RE.match(key):
        raise StorageError("session_id must be 1-128 characters of letters, numbers, '-' or '_'")
    return key


def serialize_messages(
    messages: list[ChatMessage],
    *,
    max_messages: int = 100,
) -> list[dict[str, Any]]:
    """Serialize messages safely, trimming non-system history without orphan tool results."""
    system_msgs: list[ChatMessage] = []
    non_system: list[ChatMessage] = []
    for msg in messages:
        if msg.role == "system":
            system_msgs.append(msg)
        else:
            non_system.append(msg)

    kept_non_system = non_system[-max_messages:] if len(non_system) > max_messages else list(non_system)

    # Drop orphan tool messages whose preceding assistant message was trimmed away.
    filtered: list[ChatMessage] = []
    for msg in kept_non_system:
        if msg.role == "tool":
            has_assistant = any(prev.role == "assistant" for prev in filtered)
            if not has_assistant:
                continue
        filtered.append(msg)

    serialized: list[dict[str, Any]] = []
    for msg in system_msgs + filtered:
        if msg.role not in _ALLOWED_ROLES:
            continue
        item: dict[str, Any] = {
            "role": msg.role,
            "content": msg.content,
        }
        if msg.tool_calls:
            item["tool_calls"] = [
                {"id": tc.id, "name": tc.name, "arguments": dict(tc.arguments)}
                for tc in msg.tool_calls
            ]
        if msg.tool_call_id is not None:
            item["tool_call_id"] = msg.tool_call_id
        if msg.name is not None:
            item["name"] = msg.name
        serialized.append(item)
    return redact(serialized)


def serialize_decision_state(state: DecisionState) -> dict[str, Any]:
    """Serialize non-authoritative decision context. Active approvals are never persisted."""
    return redact(
        {
            "options": list(state.options),
            "criteria": [dict(c) for c in state.criteria],
            "values": {opt: dict(row) for opt, row in state.values.items()},
            "proposed_weights": dict(state.proposed_weights) if state.proposed_weights is not None else None,
            "stage": "collecting" if state.stage in ("approved", "awaiting_approval") else state.stage,
            "last_score_result": state.last_score_result,
            "last_flip_result": state.last_flip_result,
        }
    )


def restore_into_context(record: dict[str, Any], context: ConversationContext) -> None:
    """Restore validated session data into a live ConversationContext without active approval."""
    raw_messages = record.get("messages")
    if isinstance(raw_messages, list):
        restored: list[ChatMessage] = []
        for entry in raw_messages:
            if not isinstance(entry, dict):
                continue
            role = entry.get("role")
            if role not in _ALLOWED_ROLES:
                continue
            raw_calls = entry.get("tool_calls") or []
            calls: list[ToolCall] = []
            if isinstance(raw_calls, list):
                for tc in raw_calls:
                    if isinstance(tc, dict) and tc.get("name"):
                        calls.append(
                            ToolCall(
                                id=str(tc.get("id", "")),
                                name=str(tc["name"]),
                                arguments=dict(tc.get("arguments") or {}),
                            )
                        )
            restored.append(
                ChatMessage(
                    role=role,
                    content=entry.get("content") if entry.get("content") is None or isinstance(entry.get("content"), str) else str(entry.get("content")),
                    tool_calls=calls,
                    tool_call_id=entry.get("tool_call_id") if isinstance(entry.get("tool_call_id"), str) else None,
                    name=entry.get("name") if isinstance(entry.get("name"), str) else None,
                )
            )
        context.messages = restored

    raw_dec = record.get("decision")
    if isinstance(raw_dec, dict):
        options = [str(o) for o in (raw_dec.get("options") or []) if isinstance(o, str)]
        criteria = [
            dict(c) for c in (raw_dec.get("criteria") or []) if isinstance(c, dict) and c.get("name")
        ]
        values = raw_dec.get("values") if isinstance(raw_dec.get("values"), dict) else {}
        context.decision = DecisionState(
            options=options,
            criteria=criteria,
            values={str(k): dict(v) for k, v in values.items() if isinstance(v, dict)},
            proposed_weights=dict(raw_dec["proposed_weights"])
            if isinstance(raw_dec.get("proposed_weights"), dict)
            else None,
            # Never restore active approval from persisted sessions.
            approved_weights=None,
            approval_status="none",
            stage="collecting",
            last_score_result=raw_dec.get("last_score_result")
            if isinstance(raw_dec.get("last_score_result"), dict)
            else None,
            last_flip_result=raw_dec.get("last_flip_result")
            if isinstance(raw_dec.get("last_flip_result"), dict)
            else None,
        )


class SessionStore:
    """File-backed session store using atomic same-directory writes."""

    def __init__(self, session_dir: str | os.PathLike | None = None, *, config: SessionConfig | None = None) -> None:
        self.session_dir = Path(session_dir or os.getenv("DECISIONLAB_SESSION_DIR", "data/sessions"))
        self.config = config or SessionConfig.from_env()

    def _safe_path(self, session_id: str) -> Path:
        key = validate_session_id(session_id)
        root = self.session_dir.resolve()
        target = (root / f"{key}.json").resolve()
        if not target.is_relative_to(root):
            raise StorageError("invalid session_id path")
        return target

    def save_session(
        self,
        session_id: str,
        context: ConversationContext,
        *,
        created_at: str | None = None,
        decision_id: str | None = None,
        decision_revision: str | None = None,
        now: float | None = None,
    ) -> Path:
        ts = time.time() if now is None else now
        path = self._safe_path(session_id)
        payload = {
            "schema_version": SESSION_SCHEMA_VERSION,
            "session_id": validate_session_id(session_id),
            "decision_id": decision_id,
            "decision_revision": decision_revision,
            "created_at": created_at or _utc_timestamp(ts),
            "last_activity_at": _utc_timestamp(ts),
            "last_activity_epoch": ts,
            "messages": serialize_messages(
                context.messages,
                max_messages=self.config.max_messages_per_session,
            ),
            "decision": serialize_decision_state(context.decision),
        }
        return atomic_write_json(payload, path, create_backup=False)

    def load_session(self, session_id: str, *, now: float | None = None) -> dict[str, Any] | None:
        """Load and validate a persisted session. Returns None if missing or expired."""
        path = self._safe_path(session_id)
        if not path.is_file():
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                data: Any = json.load(handle)
        except json.JSONDecodeError as exc:
            raise StorageError(f"corrupt JSON in session file '{path.name}': {exc.msg}") from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise StorageError(f"could not read session file '{path.name}': {exc}") from exc

        if not isinstance(data, dict):
            raise StorageError("invalid session envelope: expected object")
        version = data.get("schema_version")
        if not isinstance(version, int) or isinstance(version, bool) or version != SESSION_SCHEMA_VERSION:
            raise StorageError(f"unsupported session schema_version: {version}")
        if data.get("session_id") != validate_session_id(session_id):
            raise StorageError("session_id mismatch in session file")

        ts = time.time() if now is None else now
        last_epoch = data.get("last_activity_epoch")
        if isinstance(last_epoch, (int, float)) and not isinstance(last_epoch, bool):
            if (ts - float(last_epoch)) > self.config.persisted_retention_s:
                return None

        return data

    def delete_session(self, session_id: str) -> None:
        path = self._safe_path(session_id)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def purge_expired(self, *, now: float | None = None) -> int:
        """Delete persisted session files older than ``persisted_retention_s`` and stale temp files."""
        if not self.session_dir.is_dir():
            return 0
        ts = time.time() if now is None else now
        removed = cleanup_abandoned_temp_files(self.session_dir, max_age_seconds=3600.0, now=ts)
        for entry in list(self.session_dir.glob("*.json")):
            try:
                with entry.open("r", encoding="utf-8") as handle:
                    data = json.load(handle)
                last_epoch = data.get("last_activity_epoch") if isinstance(data, dict) else None
                if isinstance(last_epoch, (int, float)) and not isinstance(last_epoch, bool):
                    age = ts - float(last_epoch)
                else:
                    age = ts - entry.stat().st_mtime
                if age > self.config.persisted_retention_s:
                    entry.unlink(missing_ok=True)
                    removed += 1
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                # Never delete corrupt files automatically; leave for inspection.
                continue
        return removed
