"""Phase 4A — Backend AI usage limits, rate limiting, tracking, and cost controls.

Uses Python standard-library SQLite and threading locks only (zero external
services or dependencies).

Never persists:
- API keys, authorization headers, environment secrets
- raw user prompts, conversation history, decision values, or response bodies
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


class UsageLimitError(Exception):
    """Structured error raised when an AI usage, rate, size, or cost limit triggers."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        retry_after: int | None = None,
        remaining: int | None = None,
        reset_at: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.remaining = remaining
        self.reset_at = reset_at

    def to_detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.remaining is not None:
            detail["remaining"] = self.remaining
        if self.reset_at is not None:
            detail["reset_at"] = self.reset_at
        return detail


def _parse_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Invalid boolean value for {name}: {raw!r}")


def _parse_non_negative_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer value for {name}: {raw!r}") from exc
    if val < minimum:
        raise ValueError(f"{name} must be >= {minimum}; got {val}")
    return val


@dataclass(frozen=True)
class UsageConfig:
    ai_enabled: bool = True
    messages_per_day: int = 30
    requests_per_minute: int = 5
    max_message_chars: int = 4000
    max_request_bytes: int = 102400
    max_concurrent: int = 1
    global_calls_per_day: int = 500
    global_calls_per_month: int = 10000
    paid_usage_enabled: bool = False
    free_tier_verified: bool = True
    event_retention_days: int = 30

    @classmethod
    def from_env(cls) -> "UsageConfig":
        return cls(
            ai_enabled=_parse_bool("DECISIONLAB_AI_ENABLED", True),
            messages_per_day=_parse_non_negative_int("DECISIONLAB_AI_MESSAGES_PER_DAY", 30, minimum=1),
            requests_per_minute=_parse_non_negative_int("DECISIONLAB_AI_REQUESTS_PER_MINUTE", 5, minimum=1),
            max_message_chars=_parse_non_negative_int("DECISIONLAB_AI_MAX_MESSAGE_CHARS", 4000, minimum=1),
            max_request_bytes=_parse_non_negative_int("DECISIONLAB_AI_MAX_REQUEST_BYTES", 102400, minimum=128),
            max_concurrent=_parse_non_negative_int("DECISIONLAB_AI_MAX_CONCURRENT", 1, minimum=1),
            global_calls_per_day=_parse_non_negative_int("DECISIONLAB_AI_GLOBAL_CALLS_PER_DAY", 500, minimum=0),
            global_calls_per_month=_parse_non_negative_int("DECISIONLAB_AI_GLOBAL_CALLS_PER_MONTH", 10000, minimum=0),
            paid_usage_enabled=_parse_bool("DECISIONLAB_AI_PAID_USAGE_ENABLED", False),
            free_tier_verified=_parse_bool("DECISIONLAB_AI_FREE_TIER_VERIFIED", True),
            event_retention_days=_parse_non_negative_int("DECISIONLAB_AI_EVENT_RETENTION_DAYS", 30, minimum=1),
        )


def _utc_now_dt(ts: float | None = None) -> datetime:
    return datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)


def _utc_day(ts: float | None = None) -> str:
    return _utc_now_dt(ts).strftime("%Y-%m-%d")


def _utc_month(ts: float | None = None) -> str:
    return _utc_now_dt(ts).strftime("%Y-%m")


def _next_utc_day_iso(ts: float | None = None) -> tuple[str, int]:
    now = _utc_now_dt(ts)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    seconds = max(1, int((nxt - now).total_seconds()))
    return nxt.isoformat().replace("+00:00", "Z"), seconds


def _next_utc_month_iso(ts: float | None = None) -> tuple[str, int]:
    now = _utc_now_dt(ts)
    if now.month == 12:
        nxt = now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        nxt = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    seconds = max(1, int((nxt - now).total_seconds()))
    return nxt.isoformat().replace("+00:00", "Z"), seconds


class UsageTracker:
    """Thread-safe, restart-persistent SQLite usage ledger & rate limiter."""

    def __init__(
        self,
        db_path: str | os.PathLike | None = None,
        *,
        config: UsageConfig | None = None,
    ) -> None:
        self.db_path = Path(db_path or os.getenv("DECISIONLAB_USAGE_DB", "data/usage.sqlite3"))
        self.config = config or UsageConfig.from_env()
        self._lock = threading.Lock()
        self._rate_windows: dict[str, deque[float]] = {}
        self._inflight: dict[str, int] = {}
        self._db_ready = False

    def _connect(self) -> sqlite3.Connection:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
            if not self._db_ready:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS session_daily_usage (
                        session_id TEXT NOT NULL,
                        utc_day TEXT NOT NULL,
                        messages_used INTEGER NOT NULL DEFAULT 0,
                        provider_calls INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (session_id, utc_day)
                    );
                    CREATE TABLE IF NOT EXISTS global_daily_usage (
                        utc_day TEXT PRIMARY KEY,
                        provider_calls INTEGER NOT NULL DEFAULT 0,
                        succeeded INTEGER NOT NULL DEFAULT 0,
                        failed INTEGER NOT NULL DEFAULT 0,
                        retries INTEGER NOT NULL DEFAULT 0,
                        input_tokens INTEGER NOT NULL DEFAULT 0,
                        output_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS global_monthly_usage (
                        utc_month TEXT PRIMARY KEY,
                        provider_calls INTEGER NOT NULL DEFAULT 0,
                        succeeded INTEGER NOT NULL DEFAULT 0,
                        failed INTEGER NOT NULL DEFAULT 0,
                        retries INTEGER NOT NULL DEFAULT 0,
                        input_tokens INTEGER NOT NULL DEFAULT 0,
                        output_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts_utc TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        provider TEXT,
                        model TEXT,
                        outcome TEXT NOT NULL,
                        input_tokens INTEGER,
                        output_tokens INTEGER,
                        total_tokens INTEGER,
                        reason TEXT
                    );
                    """
                )
                self._db_ready = True
            return conn
        except sqlite3.Error as exc:
            raise UsageLimitError(
                status_code=503,
                code="AI_USAGE_STORAGE_UNAVAILABLE",
                message="Usage accounting storage is temporarily unavailable; AI calls are paused.",
            ) from exc
        except OSError as exc:
            raise UsageLimitError(
                status_code=503,
                code="AI_USAGE_STORAGE_UNAVAILABLE",
                message="Usage accounting storage is temporarily unavailable; AI calls are paused.",
            ) from exc

    def _check_enabled(self) -> None:
        if not self.config.ai_enabled:
            raise UsageLimitError(
                status_code=503,
                code="AI_DISABLED",
                message="The AI assistant is currently disabled. Manual Workspace tools remain available.",
            )
        if not self.config.paid_usage_enabled and not self.config.free_tier_verified:
            raise UsageLimitError(
                status_code=503,
                code="AI_FREE_TIER_UNVERIFIED",
                message="Paid AI usage is disabled and free-tier eligibility is not verified.",
            )

    def _record_event_locked(
        self,
        conn: sqlite3.Connection,
        *,
        session_id: str,
        outcome: str,
        provider: str | None = None,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        reason: str | None = None,
        ts: float | None = None,
    ) -> None:
        ts_str = _utc_now_dt(ts).isoformat(timespec="seconds").replace("+00:00", "Z")
        conn.execute(
            """
            INSERT INTO usage_events (ts_utc, session_id, provider, model, outcome, input_tokens, output_tokens, total_tokens, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts_str, session_id, provider, model, outcome, input_tokens, output_tokens, total_tokens, reason),
        )

    def reserve_turn(
        self,
        session_id: str,
        *,
        count_message: bool = True,
        now: float | None = None,
    ) -> None:
        """Atomically check enabled, global budget, daily quota, rate limit, and concurrency."""
        self._check_enabled()
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        next_day_iso, day_retry = _next_utc_day_iso(ts)
        next_month_iso, month_retry = _next_utc_month_iso(ts)

        with self._lock:
            # 1. Concurrency check
            inflight = self._inflight.get(session_id, 0)
            if inflight >= self.config.max_concurrent:
                raise UsageLimitError(
                    status_code=429,
                    code="AI_CONCURRENT_LIMIT",
                    message="An AI request is already running for this session. Please wait.",
                    retry_after=2,
                )

            # 2. Rolling 60s rate limit check
            window = self._rate_windows.setdefault(session_id, deque())
            cutoff = ts - 60.0
            while window and window[0] <= cutoff:
                window.popleft()
            if len(window) >= self.config.requests_per_minute:
                retry_after = max(1, int(60.0 - (ts - window[0])) + 1)
                raise UsageLimitError(
                    status_code=429,
                    code="AI_RATE_LIMITED",
                    message="Please wait a moment before sending another message.",
                    retry_after=retry_after,
                )

            # 3. Persistent SQLite checks & atomic message deduction
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                g_day = conn.execute(
                    "SELECT provider_calls FROM global_daily_usage WHERE utc_day = ?", (day,)
                ).fetchone()
                if (g_day[0] if g_day else 0) >= self.config.global_calls_per_day:
                    conn.execute("ROLLBACK")
                    raise UsageLimitError(
                        status_code=429,
                        code="AI_GLOBAL_DAILY_LIMIT",
                        message="Daily global AI limit reached. Manual Workspace tools remain available.",
                        retry_after=day_retry,
                        remaining=0,
                        reset_at=next_day_iso,
                    )
                g_month = conn.execute(
                    "SELECT provider_calls FROM global_monthly_usage WHERE utc_month = ?", (month,)
                ).fetchone()
                if (g_month[0] if g_month else 0) >= self.config.global_calls_per_month:
                    conn.execute("ROLLBACK")
                    raise UsageLimitError(
                        status_code=429,
                        code="AI_GLOBAL_MONTHLY_LIMIT",
                        message="Monthly global AI limit reached. Manual Workspace tools remain available.",
                        retry_after=month_retry,
                        remaining=0,
                        reset_at=next_month_iso,
                    )

                if count_message:
                    row = conn.execute(
                        "SELECT messages_used FROM session_daily_usage WHERE session_id = ? AND utc_day = ?",
                        (session_id, day),
                    ).fetchone()
                    used = row[0] if row else 0
                    if used >= self.config.messages_per_day:
                        conn.execute("ROLLBACK")
                        raise UsageLimitError(
                            status_code=429,
                            code="AI_DAILY_LIMIT_REACHED",
                            message="Daily AI message limit reached.",
                            retry_after=day_retry,
                            remaining=0,
                            reset_at=next_day_iso,
                        )
                    conn.execute(
                        """
                        INSERT INTO session_daily_usage (session_id, utc_day, messages_used, provider_calls)
                        VALUES (?, ?, 1, 0)
                        ON CONFLICT(session_id, utc_day) DO UPDATE SET messages_used = messages_used + 1
                        """,
                        (session_id, day),
                    )
                conn.execute("COMMIT")
            except UsageLimitError:
                raise
            except sqlite3.Error as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise UsageLimitError(
                    status_code=503,
                    code="AI_USAGE_STORAGE_UNAVAILABLE",
                    message="Usage accounting storage is temporarily unavailable; AI calls are paused.",
                ) from exc
            finally:
                conn.close()

            window.append(ts)
            self._inflight[session_id] = inflight + 1

    def release_turn(self, session_id: str) -> None:
        """Always release concurrency reservation in a finally block."""
        with self._lock:
            cur = self._inflight.get(session_id, 0)
            if cur <= 1:
                self._inflight.pop(session_id, None)
            else:
                self._inflight[session_id] = cur - 1

    def reserve_provider_call(
        self,
        session_id: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        is_retry: bool = False,
        now: float | None = None,
    ) -> None:
        """Atomically reserve one actual external provider call against global limits."""
        self._check_enabled()
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        next_day_iso, day_retry = _next_utc_day_iso(ts)
        next_month_iso, month_retry = _next_utc_month_iso(ts)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                g_day = conn.execute(
                    "SELECT provider_calls FROM global_daily_usage WHERE utc_day = ?", (day,)
                ).fetchone()
                if (g_day[0] if g_day else 0) >= self.config.global_calls_per_day:
                    conn.execute("ROLLBACK")
                    raise UsageLimitError(
                        status_code=429,
                        code="AI_GLOBAL_DAILY_LIMIT",
                        message="Daily global AI limit reached.",
                        retry_after=day_retry,
                        remaining=0,
                        reset_at=next_day_iso,
                    )
                g_month = conn.execute(
                    "SELECT provider_calls FROM global_monthly_usage WHERE utc_month = ?", (month,)
                ).fetchone()
                if (g_month[0] if g_month else 0) >= self.config.global_calls_per_month:
                    conn.execute("ROLLBACK")
                    raise UsageLimitError(
                        status_code=429,
                        code="AI_GLOBAL_MONTHLY_LIMIT",
                        message="Monthly global AI limit reached.",
                        retry_after=month_retry,
                        remaining=0,
                        reset_at=next_month_iso,
                    )
                retry_inc = 1 if is_retry else 0
                conn.execute(
                    """
                    INSERT INTO global_daily_usage (utc_day, provider_calls, retries)
                    VALUES (?, 1, ?)
                    ON CONFLICT(utc_day) DO UPDATE SET
                        provider_calls = provider_calls + 1,
                        retries = retries + ?
                    """,
                    (day, retry_inc, retry_inc),
                )
                conn.execute(
                    """
                    INSERT INTO global_monthly_usage (utc_month, provider_calls, retries)
                    VALUES (?, 1, ?)
                    ON CONFLICT(utc_month) DO UPDATE SET
                        provider_calls = provider_calls + 1,
                        retries = retries + ?
                    """,
                    (month, retry_inc, retry_inc),
                )
                conn.execute(
                    """
                    INSERT INTO session_daily_usage (session_id, utc_day, messages_used, provider_calls)
                    VALUES (?, ?, 0, 1)
                    ON CONFLICT(session_id, utc_day) DO UPDATE SET provider_calls = provider_calls + 1
                    """,
                    (session_id, day),
                )
                conn.execute("COMMIT")
            except UsageLimitError:
                raise
            except sqlite3.Error as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise UsageLimitError(
                    status_code=503,
                    code="AI_USAGE_STORAGE_UNAVAILABLE",
                    message="Usage accounting storage is temporarily unavailable; AI calls are paused.",
                ) from exc
            finally:
                conn.close()

    def record_provider_outcome(
        self,
        session_id: str,
        *,
        succeeded: bool,
        provider: str | None = None,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        reason: str | None = None,
        now: float | None = None,
    ) -> None:
        """Record provider call outcome and confirmed token usage (never fabricating counts)."""
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        in_tok = int(input_tokens) if isinstance(input_tokens, int) and not isinstance(input_tokens, bool) else None
        out_tok = int(output_tokens) if isinstance(output_tokens, int) and not isinstance(output_tokens, bool) else None
        total_tok = (in_tok + out_tok) if (in_tok is not None and out_tok is not None) else None

        with self._lock:
            try:
                conn = self._connect()
            except UsageLimitError:
                return
            try:
                conn.execute("BEGIN IMMEDIATE")
                succ_inc = 1 if succeeded else 0
                fail_inc = 0 if succeeded else 1
                conn.execute(
                    """
                    UPDATE global_daily_usage
                    SET succeeded = succeeded + ?,
                        failed = failed + ?,
                        input_tokens = input_tokens + ?,
                        output_tokens = output_tokens + ?,
                        total_tokens = total_tokens + ?
                    WHERE utc_day = ?
                    """,
                    (succ_inc, fail_inc, in_tok or 0, out_tok or 0, total_tok or 0, day),
                )
                conn.execute(
                    """
                    UPDATE global_monthly_usage
                    SET succeeded = succeeded + ?,
                        failed = failed + ?,
                        input_tokens = input_tokens + ?,
                        output_tokens = output_tokens + ?,
                        total_tokens = total_tokens + ?
                    WHERE utc_month = ?
                    """,
                    (succ_inc, fail_inc, in_tok or 0, out_tok or 0, total_tok or 0, month),
                )
                self._record_event_locked(
                    conn,
                    session_id=session_id,
                    provider=provider,
                    model=model,
                    outcome="ok" if succeeded else "error",
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    total_tokens=total_tok,
                    reason=reason,
                    ts=ts,
                )
                conn.execute("COMMIT")
            except sqlite3.Error:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            finally:
                conn.close()

    def get_session_usage(self, session_id: str, *, now: float | None = None) -> dict[str, Any]:
        """Return only this session's safe usage summary."""
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        next_day_iso, _ = _next_utc_day_iso(ts)
        ai_available = self.config.ai_enabled and (self.config.paid_usage_enabled or self.config.free_tier_verified)
        used = 0
        try:
            with self._lock:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT messages_used FROM session_daily_usage WHERE session_id = ? AND utc_day = ?",
                        (session_id, day),
                    ).fetchone()
                    used = int(row[0]) if row else 0
                    g_day = conn.execute(
                        "SELECT provider_calls FROM global_daily_usage WHERE utc_day = ?", (day,)
                    ).fetchone()
                    g_month = conn.execute(
                        "SELECT provider_calls FROM global_monthly_usage WHERE utc_month = ?", (month,)
                    ).fetchone()
                    if (g_day[0] if g_day else 0) >= self.config.global_calls_per_day:
                        ai_available = False
                    if (g_month[0] if g_month else 0) >= self.config.global_calls_per_month:
                        ai_available = False
                finally:
                    conn.close()
        except UsageLimitError:
            ai_available = False

        remaining = max(0, self.config.messages_per_day - used)
        return {
            "daily_limit": self.config.messages_per_day,
            "messages_used": used,
            "messages_remaining": remaining,
            "reset_at": next_day_iso,
            "max_message_chars": self.config.max_message_chars,
            "ai_available": ai_available and remaining > 0,
        }

    def cleanup_old_rate_windows(self, *, now: float | None = None) -> None:
        """Prune idle in-memory rate-limit windows without affecting persisted quotas."""
        ts = time.time() if now is None else now
        cutoff = ts - 60.0
        with self._lock:
            stale = [sid for sid, dq in self._rate_windows.items() if not dq or dq[-1] <= cutoff]
            for sid in stale:
                self._rate_windows.pop(sid, None)
