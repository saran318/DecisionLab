"""Append-only JSONL event logging with recursive secret redaction."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _is_secret_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    name = key.lower()
    if name in {
        "tool_call_id",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "token_count",
    }:
        return False

    return (
        "api_key" in name
        or "apikey" in name
        or "authorization" in name
        or "token" in name
        or "secret" in name
        or "password" in name
        or name == "key"
        or name.endswith("_key")
        or name.startswith("key_")
    )


def redact(value: Any) -> Any:
    """Recursively replace secret-like mapping values with ``[REDACTED]``.

    Key names are matched case-insensitively. This function is intentionally
    defensive and never raises for the value types it receives.
    """
    try:
        if isinstance(value, dict):
            return {
                key: "[REDACTED]" if _is_secret_key(key) else redact(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [redact(item) for item in value]
        if isinstance(value, tuple):
            return tuple(redact(item) for item in value)
        if isinstance(value, set):
            return [redact(item) for item in value]
        return value
    except Exception:
        return "[REDACTED]"


class EventLogger:
    """Write redacted structured events to an append-only JSONL file."""

    def __init__(self, log_dir: str | os.PathLike = "logs") -> None:
        self.log_dir = Path(log_dir)
        self.log_path = self.log_dir / "events.jsonl"

    def log(self, event: str, **fields: Any) -> dict:
        """Append one JSON event and return the redacted record."""
        record = dict(fields)
        record["timestamp"] = _utc_timestamp()
        record["event"] = event
        record = redact(record)

        self.log_dir.mkdir(parents=True, exist_ok=True)
        try:
            line = json.dumps(record, ensure_ascii=False, default=str)
        except Exception:
            line = json.dumps(
                {"timestamp": record.get("timestamp"),
                 "event": str(event),
                 "[redaction_error]": "record could not be serialized"},
                ensure_ascii=False,
            )

        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        return record

    def log_model_call(
        self,
        *,
        model: str,
        duration_ms: float,
        status: str = "ok",
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error: str | None = None,
        **extra: Any,
    ) -> dict:
        fields: dict[str, Any] = dict(extra)
        fields.update(
            model=model,
            duration_ms=duration_ms,
            status=status,
        )
        if input_tokens is not None:
            fields["input_tokens"] = input_tokens
        if output_tokens is not None:
            fields["output_tokens"] = output_tokens
        if error is not None:
            fields["error"] = error
        return self.log("model_call", **fields)

    def log_tool_call(
        self,
        *,
        tool: str,
        duration_ms: float,
        status: str = "ok",
        error: str | None = None,
        **extra: Any,
    ) -> dict:
        fields: dict[str, Any] = dict(extra)
        fields.update(tool=tool, duration_ms=duration_ms, status=status)
        if error is not None:
            fields["error"] = error
        return self.log("tool_call", **fields)

    def log_error(
        self,
        *,
        where: str,
        message: str,
        **extra: Any,
    ) -> dict:
        fields: dict[str, Any] = dict(extra)
        fields.update(where=where, message=message)
        return self.log("error", **fields)
