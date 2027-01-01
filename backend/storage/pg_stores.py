"""Phase 4C.2 — Neon PostgreSQL stores for chat sessions and AI usage quotas.

Drop-in counterparts to local SessionStore (JSON files) and UsageTracker (SQLite)
when DATABASE_URL is configured. Uses parameterized SQL and sets per-transaction
`app.current_owner_id` to honor Neon Row-Level Security policies.

Never logs or exposes connection strings, credentials, API keys, or prompts.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from backend.harness.context import ConversationContext
from backend.storage.sessions import (
    SESSION_SCHEMA_VERSION,
    SessionConfig,
    _utc_timestamp,
    serialize_decision_state,
    serialize_messages,
    validate_session_id,
)
from backend.storage.store import StorageError
from backend.storage.usage import (
    UsageConfig,
    UsageLimitError,
    _next_utc_day_iso,
    _next_utc_month_iso,
    _utc_day,
    _utc_month,
    _utc_now_dt,
)


def _connect_pg(database_url: str, *, error_cls: type[Exception]):
    try:
        import psycopg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise error_cls("PostgreSQL driver (psycopg) is not installed.") from exc
    try:
        return psycopg.connect(database_url, connect_timeout=10)
    except Exception as exc:
        raise error_cls("Database is temporarily unavailable.") from exc


class PostgresSessionStore:
    """Account-isolated PostgreSQL session store honoring RLS policies."""

    def __init__(
        self,
        database_url: str,
        *,
        config: SessionConfig | None = None,
    ) -> None:
        self.database_url = database_url
        self.config = config or SessionConfig.from_env()

    def _owner_for(self, session_id: str, owner_id: str | None) -> str:
        if owner_id and owner_id.strip():
            return owner_id.strip()
        # Local/anonymous fallback: scope session to its own key.
        return session_id

    def save_session(
        self,
        session_id: str,
        context: ConversationContext,
        *,
        owner_id: str | None = None,
        created_at: str | None = None,
        decision_id: str | None = None,
        decision_revision: str | None = None,
        now: float | None = None,
    ) -> None:
        ts = time.time() if now is None else now
        key = validate_session_id(session_id)
        owner = self._owner_for(key, owner_id)
        now_dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        messages_payload = serialize_messages(
            context.messages,
            max_messages=self.config.max_messages_per_session,
        )
        decision_payload = serialize_decision_state(context.decision)
        created_iso = created_at or _utc_timestamp(ts)

        conn = _connect_pg(self.database_url, error_cls=StorageError)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner,))
                    cur.execute(
                        """
                        INSERT INTO chat_sessions (
                            owner_id, session_id, decision_id, decision_revision,
                            messages_json, decision_json, schema_version,
                            created_at, last_activity_at
                        )
                        VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::timestamptz, %s)
                        ON CONFLICT (owner_id, session_id) DO UPDATE SET
                            decision_id = EXCLUDED.decision_id,
                            decision_revision = EXCLUDED.decision_revision,
                            messages_json = EXCLUDED.messages_json,
                            decision_json = EXCLUDED.decision_json,
                            schema_version = EXCLUDED.schema_version,
                            last_activity_at = EXCLUDED.last_activity_at
                        """,
                        (
                            owner,
                            key,
                            decision_id,
                            decision_revision,
                            json.dumps(messages_payload),
                            json.dumps(decision_payload),
                            SESSION_SCHEMA_VERSION,
                            created_iso,
                            now_dt,
                        ),
                    )
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError("Could not persist chat session to database.") from exc
        finally:
            conn.close()

    def load_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        key = validate_session_id(session_id)
        owner = self._owner_for(key, owner_id)
        ts = time.time() if now is None else now

        conn = _connect_pg(self.database_url, error_cls=StorageError)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner,))
                    cur.execute(
                        """
                        SELECT session_id, decision_id, decision_revision,
                               messages_json, decision_json, schema_version,
                               created_at, last_activity_at
                        FROM chat_sessions
                        WHERE owner_id = %s AND session_id = %s
                        """,
                        (owner, key),
                    )
                    row = cur.fetchone()
                    if not row:
                        return None
                    last_dt = row[7]
                    last_epoch = last_dt.timestamp() if isinstance(last_dt, datetime) else ts
                    if (ts - float(last_epoch)) > self.config.persisted_retention_s:
                        return None
                    return {
                        "schema_version": row[5],
                        "session_id": row[0],
                        "decision_id": row[1],
                        "decision_revision": row[2],
                        "created_at": str(row[6]),
                        "last_activity_at": str(row[7]),
                        "last_activity_epoch": last_epoch,
                        "messages": row[3] if isinstance(row[3], list) else [],
                        "decision": row[4] if isinstance(row[4], dict) else {},
                    }
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError("Could not load chat session from database.") from exc
        finally:
            conn.close()

    def delete_session(self, session_id: str, *, owner_id: str | None = None) -> None:
        key = validate_session_id(session_id)
        owner = self._owner_for(key, owner_id)
        try:
            conn = _connect_pg(self.database_url, error_cls=StorageError)
        except StorageError:
            return
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner,))
                    cur.execute(
                        "DELETE FROM chat_sessions WHERE owner_id = %s AND session_id = %s",
                        (owner, key),
                    )
        except Exception:
            pass
        finally:
            conn.close()

    def purge_expired(self, *, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        cutoff = datetime.fromtimestamp(ts - self.config.persisted_retention_s, tz=timezone.utc)
        try:
            conn = _connect_pg(self.database_url, error_cls=StorageError)
        except StorageError:
            return 0
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM chat_sessions WHERE last_activity_at < %s",
                        (cutoff,),
                    )
                    return int(cur.rowcount or 0)
        except Exception:
            return 0
        finally:
            conn.close()


class PostgresUsageTracker:
    """Atomic, restart-persistent PostgreSQL AI usage ledger & rate limiter."""

    def __init__(
        self,
        database_url: str,
        *,
        config: UsageConfig | None = None,
    ) -> None:
        self.database_url = database_url
        self.config = config or UsageConfig.from_env()
        self._lock = threading.Lock()
        self._rate_windows: dict[str, deque[float]] = {}
        self._inflight: dict[str, int] = {}

    def _connect(self):
        try:
            return _connect_pg(self.database_url, error_cls=RuntimeError)
        except RuntimeError as exc:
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

    def reserve_turn(
        self,
        owner_id: str,
        *,
        count_message: bool = True,
        now: float | None = None,
    ) -> None:
        self._check_enabled()
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        next_day_iso, day_retry = _next_utc_day_iso(ts)
        next_month_iso, month_retry = _next_utc_month_iso(ts)

        with self._lock:
            inflight = self._inflight.get(owner_id, 0)
            if inflight >= self.config.max_concurrent:
                raise UsageLimitError(
                    status_code=429,
                    code="AI_CONCURRENT_LIMIT",
                    message="An AI request is already running for this session. Please wait.",
                    retry_after=2,
                )
            window = self._rate_windows.setdefault(owner_id, deque())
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
            # Reserve locally BEFORE releasing lock so concurrent threads fail fast.
            self._inflight[owner_id] = inflight + 1

        try:
            conn = self._connect()
            try:
                with conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner_id,))
                        # Check global limits with row lock.
                        cur.execute(
                            "INSERT INTO global_daily_usage (utc_day) VALUES (%s) ON CONFLICT (utc_day) DO NOTHING",
                            (day,),
                        )
                        cur.execute(
                            "SELECT provider_calls FROM global_daily_usage WHERE utc_day = %s FOR UPDATE",
                            (day,),
                        )
                        g_day = cur.fetchone()
                        if (g_day[0] if g_day else 0) >= self.config.global_calls_per_day:
                            raise UsageLimitError(
                                status_code=429,
                                code="AI_GLOBAL_DAILY_LIMIT",
                                message="Daily global AI limit reached. Manual Workspace tools remain available.",
                                retry_after=day_retry,
                                remaining=0,
                                reset_at=next_day_iso,
                            )
                        cur.execute(
                            "INSERT INTO global_monthly_usage (utc_month) VALUES (%s) ON CONFLICT (utc_month) DO NOTHING",
                            (month,),
                        )
                        cur.execute(
                            "SELECT provider_calls FROM global_monthly_usage WHERE utc_month = %s FOR UPDATE",
                            (month,),
                        )
                        g_month = cur.fetchone()
                        if (g_month[0] if g_month else 0) >= self.config.global_calls_per_month:
                            raise UsageLimitError(
                                status_code=429,
                                code="AI_GLOBAL_MONTHLY_LIMIT",
                                message="Monthly global AI limit reached. Manual Workspace tools remain available.",
                                retry_after=month_retry,
                                remaining=0,
                                reset_at=next_month_iso,
                            )
                        if count_message:
                            cur.execute(
                                """
                                INSERT INTO user_daily_usage (owner_id, utc_day, messages_used, provider_calls)
                                VALUES (%s, %s, 0, 0)
                                ON CONFLICT (owner_id, utc_day) DO NOTHING
                                """,
                                (owner_id, day),
                            )
                            cur.execute(
                                "SELECT messages_used FROM user_daily_usage WHERE owner_id = %s AND utc_day = %s FOR UPDATE",
                                (owner_id, day),
                            )
                            row = cur.fetchone()
                            used = int(row[0]) if row else 0
                            if used >= self.config.messages_per_day:
                                raise UsageLimitError(
                                    status_code=429,
                                    code="AI_DAILY_LIMIT_REACHED",
                                    message="Daily AI message limit reached.",
                                    retry_after=day_retry,
                                    remaining=0,
                                    reset_at=next_day_iso,
                                )
                            cur.execute(
                                "UPDATE user_daily_usage SET messages_used = messages_used + 1 WHERE owner_id = %s AND utc_day = %s",
                                (owner_id, day),
                            )
            except UsageLimitError:
                raise
            except Exception as exc:
                raise UsageLimitError(
                    status_code=503,
                    code="AI_USAGE_STORAGE_UNAVAILABLE",
                    message="Usage accounting storage is temporarily unavailable; AI calls are paused.",
                ) from exc
            finally:
                conn.close()
        except Exception:
            self.release_turn(owner_id)
            raise

        with self._lock:
            self._rate_windows.setdefault(owner_id, deque()).append(ts)

    def release_turn(self, owner_id: str) -> None:
        with self._lock:
            cur = self._inflight.get(owner_id, 0)
            if cur <= 1:
                self._inflight.pop(owner_id, None)
            else:
                self._inflight[owner_id] = cur - 1

    def reserve_provider_call(
        self,
        owner_id: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        is_retry: bool = False,
        now: float | None = None,
    ) -> None:
        self._check_enabled()
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        next_day_iso, day_retry = _next_utc_day_iso(ts)
        next_month_iso, month_retry = _next_utc_month_iso(ts)
        retry_inc = 1 if is_retry else 0

        conn = self._connect()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner_id,))
                    cur.execute(
                        "INSERT INTO global_daily_usage (utc_day) VALUES (%s) ON CONFLICT (utc_day) DO NOTHING",
                        (day,),
                    )
                    cur.execute(
                        "SELECT provider_calls FROM global_daily_usage WHERE utc_day = %s FOR UPDATE",
                        (day,),
                    )
                    g_day = cur.fetchone()
                    if (g_day[0] if g_day else 0) >= self.config.global_calls_per_day:
                        raise UsageLimitError(
                            status_code=429,
                            code="AI_GLOBAL_DAILY_LIMIT",
                            message="Daily global AI limit reached.",
                            retry_after=day_retry,
                            remaining=0,
                            reset_at=next_day_iso,
                        )
                    cur.execute(
                        "INSERT INTO global_monthly_usage (utc_month) VALUES (%s) ON CONFLICT (utc_month) DO NOTHING",
                        (month,),
                    )
                    cur.execute(
                        "SELECT provider_calls FROM global_monthly_usage WHERE utc_month = %s FOR UPDATE",
                        (month,),
                    )
                    g_month = cur.fetchone()
                    if (g_month[0] if g_month else 0) >= self.config.global_calls_per_month:
                        raise UsageLimitError(
                            status_code=429,
                            code="AI_GLOBAL_MONTHLY_LIMIT",
                            message="Monthly global AI limit reached.",
                            retry_after=month_retry,
                            remaining=0,
                            reset_at=next_month_iso,
                        )
                    cur.execute(
                        "UPDATE global_daily_usage SET provider_calls = provider_calls + 1, retries = retries + %s WHERE utc_day = %s",
                        (retry_inc, day),
                    )
                    cur.execute(
                        "UPDATE global_monthly_usage SET provider_calls = provider_calls + 1, retries = retries + %s WHERE utc_month = %s",
                        (retry_inc, month),
                    )
                    cur.execute(
                        """
                        INSERT INTO user_daily_usage (owner_id, utc_day, messages_used, provider_calls)
                        VALUES (%s, %s, 0, 1)
                        ON CONFLICT (owner_id, utc_day) DO UPDATE SET provider_calls = user_daily_usage.provider_calls + 1
                        """,
                        (owner_id, day),
                    )
        except UsageLimitError:
            raise
        except Exception as exc:
            raise UsageLimitError(
                status_code=503,
                code="AI_USAGE_STORAGE_UNAVAILABLE",
                message="Usage accounting storage is temporarily unavailable; AI calls are paused.",
            ) from exc
        finally:
            conn.close()

    def record_provider_outcome(
        self,
        owner_id: str,
        *,
        succeeded: bool,
        provider: str | None = None,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        reason: str | None = None,
        now: float | None = None,
    ) -> None:
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        in_tok = int(input_tokens) if isinstance(input_tokens, int) and not isinstance(input_tokens, bool) else None
        out_tok = int(output_tokens) if isinstance(output_tokens, int) and not isinstance(output_tokens, bool) else None
        total_tok = (in_tok + out_tok) if (in_tok is not None and out_tok is not None) else None
        succ_inc = 1 if succeeded else 0
        fail_inc = 0 if succeeded else 1
        try:
            conn = self._connect()
        except UsageLimitError:
            return
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE global_daily_usage
                        SET succeeded = succeeded + %s,
                            failed = failed + %s,
                            input_tokens = input_tokens + %s,
                            output_tokens = output_tokens + %s,
                            total_tokens = total_tokens + %s
                        WHERE utc_day = %s
                        """,
                        (succ_inc, fail_inc, in_tok or 0, out_tok or 0, total_tok or 0, day),
                    )
                    cur.execute(
                        """
                        UPDATE global_monthly_usage
                        SET succeeded = succeeded + %s,
                            failed = failed + %s,
                            input_tokens = input_tokens + %s,
                            output_tokens = output_tokens + %s,
                            total_tokens = total_tokens + %s
                        WHERE utc_month = %s
                        """,
                        (succ_inc, fail_inc, in_tok or 0, out_tok or 0, total_tok or 0, month),
                    )
                    cur.execute(
                        """
                        INSERT INTO usage_events (ts_utc, owner_id, provider, model, outcome, input_tokens, output_tokens, total_tokens, reason)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            _utc_now_dt(ts),
                            owner_id,
                            provider,
                            model,
                            "ok" if succeeded else "error",
                            in_tok,
                            out_tok,
                            total_tok,
                            reason,
                        ),
                    )
        except Exception:
            pass
        finally:
            conn.close()

    def get_session_usage(self, owner_id: str, *, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else now
        day = _utc_day(ts)
        month = _utc_month(ts)
        next_day_iso, _ = _next_utc_day_iso(ts)
        ai_available = self.config.ai_enabled and (
            self.config.paid_usage_enabled or self.config.free_tier_verified
        )
        used = 0
        try:
            conn = self._connect()
            try:
                with conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner_id,))
                        cur.execute(
                            "SELECT messages_used FROM user_daily_usage WHERE owner_id = %s AND utc_day = %s",
                            (owner_id, day),
                        )
                        row = cur.fetchone()
                        used = int(row[0]) if row else 0
                        cur.execute(
                            "SELECT provider_calls FROM global_daily_usage WHERE utc_day = %s",
                            (day,),
                        )
                        g_day = cur.fetchone()
                        cur.execute(
                            "SELECT provider_calls FROM global_monthly_usage WHERE utc_month = %s",
                            (month,),
                        )
                        g_month = cur.fetchone()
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
        ts = time.time() if now is None else now
        cutoff = ts - 60.0
        with self._lock:
            stale = [sid for sid, dq in self._rate_windows.items() if not dq or dq[-1] <= cutoff]
            for sid in stale:
                self._rate_windows.pop(sid, None)
