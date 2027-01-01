"""DecisionLab web API. All calculations and approval rules delegate to existing modules."""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from backend.auth import AuthenticatedUser, get_current_user
from backend.storage.decision_repo import (
    LocalDecisionRepository,
    PostgresDecisionRepository,
)
from backend.storage.pg_stores import (
    PostgresSessionStore,
    PostgresUsageTracker,
)

from backend.api_helpers import (
    build_decision_record as _build_decision_record_impl,
    compute_weight_shares as _compute_weight_shares,
    extract_decision_proposal as _extract_decision_proposal,
    format_workspace_context_for_agent as _format_workspace_context_for_agent,
    redact_secrets as _redact_secrets,
    scoring_revision as _scoring_revision,
    utc_now as _utc_now,
    weights_match as _weights_match,
)
from backend.core.flip_points import find_flip_points
from backend.core.scoring import detect_ties, rank_options
from backend.models.schemas import (
    Criterion,
    Decision,
    DecisionValidationError,
    find_problems,
)
from backend.storage.sessions import (
    SessionConfig,
    SessionStore,
    generate_session_id,
    restore_into_context,
    validate_session_id,
)
from backend.storage.usage import UsageConfig, UsageLimitError, UsageTracker
from backend.storage.store import (
    StorageError,
    cleanup_abandoned_temp_files,
    load_decision,
    load_decision_envelope,
    save_decision,
)
from backend.client.mcp_client import MCPClient
from backend.harness.agent import AgentHarness
from backend.harness.model_adapter import (
    DEFAULT_MODEL,
    DEFAULT_PROVIDER,
    create_adapter,
)


class DecisionPayload(BaseModel):
    decision_id: str
    title: str = ""
    description: str = ""
    options: list[str]
    criteria: list[dict[str, str]]
    values: dict[str, dict[str, float]]
    weights: dict[str, float] | None = None
    expected_revision: str | None = None


class ApprovalPayload(BaseModel):
    decision_id: str
    weights: dict[str, float]


class ChatPayload(BaseModel):
    message: str
    session_id: str = "default"
    decision_context: dict[str, Any] | None = None


class ChatApprovalPayload(BaseModel):
    session_id: str
    approval_id: str
    action: Literal["approve", "reject"]


class SimulationPayload(BaseModel):
    decision_id: str
    original_revision: str
    options: list[str]
    criteria: list[dict[str, str]]
    values: dict[str, dict[str, float]]
    weights: dict[str, float]


@dataclass
class PendingChatApproval:
    approval_id: str
    session_id: str
    decision: dict[str, Any]
    criteria: list[dict[str, str]]
    weights: dict[str, float]
    shares: dict[str, float]
    created_at_epoch: float = 0.0
    status: Literal["pending", "approved", "rejected", "superseded", "expired"] = "pending"


@dataclass
class SessionMeta:
    session_id: str
    created_at: str
    last_activity: float
    active_requests: int = 0
    decision_id: str | None = None
    decision_revision: str | None = None


_session_config = SessionConfig.from_env()
_usage_config = UsageConfig.from_env()
_database_url = (os.getenv("DATABASE_URL") or "").strip()
_session_store: SessionStore | PostgresSessionStore = (
    PostgresSessionStore(_database_url, config=_session_config)
    if _database_url
    else SessionStore(config=_session_config)
)
_usage_tracker: UsageTracker | PostgresUsageTracker = (
    PostgresUsageTracker(_database_url, config=_usage_config)
    if _database_url
    else UsageTracker(config=_usage_config)
)
_session_meta: dict[str, SessionMeta] = {}
_decision_locks: dict[str, asyncio.Lock] = {}
_cleanup_task: asyncio.Task[None] | None = None


def _get_decision_lock(decision_id: str) -> asyncio.Lock:
    lock = _decision_locks.get(decision_id)
    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[decision_id] = lock
    return lock


async def cleanup_sessions_and_resources(*, now: float | None = None) -> dict[str, int]:
    """Expire stale pending approvals, evict idle/excess sessions, and close MCP clients."""
    ts = time.time() if now is None else now
    expired_approvals = 0
    evicted_sessions = 0
    clients_to_close: list[MCPClient] = []

    async with _chat_lock:
        for item in list(_pending_chat_approvals.values()):
            if (
                item.status == "pending"
                and item.created_at_epoch > 0.0
                and (ts - item.created_at_epoch) > _session_config.pending_approval_timeout_s
            ):
                item.status = "expired"
                expired_approvals += 1

        # Remove terminal approval entries older than retention window to bound memory.
        for aid, item in list(_pending_chat_approvals.items()):
            if (
                item.status != "pending"
                and item.created_at_epoch > 0.0
                and (ts - item.created_at_epoch) > max(_session_config.pending_approval_timeout_s * 4, 3600.0)
            ):
                _pending_chat_approvals.pop(aid, None)

        # Evict idle in-memory sessions (never interrupt active requests).
        idle_ids = [
            sid
            for sid, meta in _session_meta.items()
            if meta.active_requests == 0 and (ts - meta.last_activity) > _session_config.idle_timeout_s
        ]
        # Enforce max active sessions by evicting oldest idle inactive sessions.
        remaining_active = [
            meta
            for sid, meta in _session_meta.items()
            if sid not in idle_ids and meta.active_requests == 0
        ]
        overflow = (len(_session_meta) - len(idle_ids)) - _session_config.max_active_sessions
        if overflow > 0 and remaining_active:
            remaining_active.sort(key=lambda m: m.last_activity)
            idle_ids.extend(m.session_id for m in remaining_active[:overflow])

        for sid in idle_ids:
            client = _chat_clients.pop(sid, None)
            if client is not None:
                clients_to_close.append(client)
            _chat_harnesses.pop(sid, None)
            _session_meta.pop(sid, None)
            for aid, item in list(_pending_chat_approvals.items()):
                if item.session_id == sid and item.status == "pending":
                    item.status = "expired"
                    expired_approvals += 1
            lock = _chat_session_locks.get(sid)
            if lock is not None and not lock.locked():
                _chat_session_locks.pop(sid, None)
            evicted_sessions += 1

    for client in clients_to_close:
        try:
            await client.close()
        except Exception:
            pass

    # Evict unlocked decision locks so memory stays bounded across unique IDs.
    for did, lock in list(_decision_locks.items()):
        if not lock.locked():
            _decision_locks.pop(did, None)

    purged_files = _session_store.purge_expired(now=ts)
    purged_tmp = cleanup_abandoned_temp_files(_HISTORY_DIR, max_age_seconds=3600.0, now=ts)
    _usage_tracker.cleanup_old_rate_windows(now=ts)
    return {
        "expired_approvals": expired_approvals,
        "evicted_sessions": evicted_sessions,
        "purged_session_files": purged_files,
        "purged_history_tmp": purged_tmp,
    }


async def _cleanup_loop() -> None:
    while True:
        try:
            await asyncio.sleep(_session_config.cleanup_interval_s)
            await cleanup_sessions_and_resources()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Never crash the background cleanup loop.
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _cleanup_task
    require_pg = (os.getenv("DECISIONLAB_REQUIRE_POSTGRES") or os.getenv("RENDER") or "").strip().lower() in (
        "1", "true", "yes", "on"
    )
    if require_pg and not (os.getenv("DATABASE_URL") or "").strip():
        raise RuntimeError("DATABASE_URL is required in production (Render) and cannot fall back to ephemeral local storage.")
    cleanup_abandoned_temp_files(_HISTORY_DIR, max_age_seconds=3600.0)
    _session_store.purge_expired()
    if _cleanup_task is None or _cleanup_task.done():
        _cleanup_task = asyncio.create_task(_cleanup_loop())
    try:
        yield
    finally:
        if _cleanup_task is not None and not _cleanup_task.done():
            _cleanup_task.cancel()
            try:
                await _cleanup_task
            except asyncio.CancelledError:
                pass
        _cleanup_task = None
        clients = list(_chat_clients.values())
        _chat_clients.clear()
        _chat_harnesses.clear()
        _session_meta.clear()
        _chat_session_locks.clear()
        for client in clients:
            try:
                await client.close()
            except Exception:
                pass


app = FastAPI(title="DecisionLab", version="1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

_CSP_REPORT_ONLY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "base-uri 'self'"
)
_GENERAL_MAX_REQUEST_BYTES = 1_048_576


class _SecurityAndSizeMiddleware:
    """Pure ASGI middleware for pre-parse body limits and security headers.

    Avoids Starlette BaseHTTPMiddleware task-group wrapping so MCP stdio
    anyio cancel scopes remain in the same task across requests.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))
        raw_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in (scope.get("headers") or [])
        }

        if method in ("POST", "PUT", "PATCH") and (
            path == "/api/chat"
            or path == "/api/chat/approve"
            or path.startswith("/api/decisions/")
        ):
            max_bytes = (
                _usage_config.max_request_bytes
                if path == "/api/chat"
                else _GENERAL_MAX_REQUEST_BYTES
            )
            code = "AI_REQUEST_TOO_LARGE" if path == "/api/chat" else "REQUEST_TOO_LARGE"
            content_length = raw_headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > max_bytes:
                        resp = JSONResponse(
                            status_code=413,
                            content={
                                "detail": {
                                    "code": code,
                                    "message": f"Request body exceeds maximum allowed size ({max_bytes} bytes).",
                                }
                            },
                        )
                        await resp(scope, receive, send)
                        return
                except ValueError:
                    pass

            # Stream and buffer up to max_bytes so oversized chunked bodies fail closed before parsing.
            chunks: list[bytes] = []
            total = 0
            while True:
                message = await receive()
                if message.get("type") != "http.request":
                    chunks.append(b"")
                    break
                body = message.get("body", b"")
                total += len(body)
                if total > max_bytes:
                    resp = JSONResponse(
                        status_code=413,
                        content={
                            "detail": {
                                "code": code,
                                "message": f"Request body exceeds maximum allowed size ({max_bytes} bytes).",
                            }
                        },
                    )
                    await resp(scope, receive, send)
                    return
                chunks.append(body)
                if not message.get("more_body", False):
                    break

            full_body = b"".join(chunks)
            sent_body = False

            async def _replay_receive() -> dict[str, Any]:
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": full_body, "more_body": False}
                return {"type": "http.disconnect"}

            receive = _replay_receive

        async def _send_with_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                existing_keys = {k.decode("latin-1").lower() for k, _ in headers}
                for hk, hv in (
                    ("content-security-policy-report-only", _CSP_REPORT_ONLY),
                    ("x-content-type-options", "nosniff"),
                    ("x-frame-options", "DENY"),
                    ("referrer-policy", "strict-origin-when-cross-origin"),
                ):
                    if hk not in existing_keys:
                        headers.append((hk.encode("latin-1"), hv.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send_with_headers)


app.add_middleware(_SecurityAndSizeMiddleware)


def _decision_repo() -> LocalDecisionRepository | PostgresDecisionRepository:
    database_url = (os.getenv("DATABASE_URL") or "").strip()
    if database_url:
        return PostgresDecisionRepository(database_url)
    require_pg = (os.getenv("DECISIONLAB_REQUIRE_POSTGRES") or os.getenv("RENDER") or "").strip().lower() in (
        "1", "true", "yes", "on"
    )
    if require_pg:
        raise StorageError("DATABASE_URL is required in production; local storage fallback is disabled.")
    return LocalDecisionRepository(_HISTORY_DIR / "owners")

_approved_weights: dict[str, dict[str, float]] = {}
_approved_revisions: dict[str, str] = {}
_approved_decisions: dict[str, dict[str, Any]] = {}
_HISTORY_DIR = Path(os.getenv("DECISIONLAB_HISTORY_DIR", "data/decisions"))
_DECISION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_chat_harnesses: dict[str, AgentHarness] = {}
_chat_clients: dict[str, MCPClient] = {}
_chat_session_locks: dict[str, asyncio.Lock] = {}
_pending_chat_approvals: dict[str, PendingChatApproval] = {}
_chat_lock = asyncio.Lock()


def _get_session_lock(session_id: str) -> asyncio.Lock:
    key = session_id.strip() or "default"
    lock = _chat_session_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _chat_session_locks[key] = lock
    return lock


def _approval_key(user: AuthenticatedUser | None, decision_id: str) -> str:
    if user is None or user.is_anonymous:
        return decision_id
    return f"{user.user_id}:{decision_id}"


def _scoped_session_key(user: AuthenticatedUser | None, raw_session: str) -> str:
    if user is None or user.is_anonymous:
        return raw_session
    import hashlib

    digest = hashlib.sha256(user.user_id.encode("utf-8")).hexdigest()[:12]
    suffix = raw_session[:108]
    return f"u-{digest}-{suffix}"


def _usage_owner_key(user: AuthenticatedUser | None, session_key: str) -> str:
    if user is None or user.is_anonymous:
        return session_key
    return f"user:{user.user_id}"


def _payload_revision(payload: DecisionPayload) -> str:
    return _scoring_revision(
        payload.options,
        payload.criteria,
        payload.values,
        payload.weights,
    )


def _is_approved_for_payload(
    payload: DecisionPayload,
    user: AuthenticatedUser | None = None,
) -> bool:
    if payload.weights is None:
        return False
    key = _approval_key(user, payload.decision_id)
    approved_w = _approved_weights.get(key)
    approved_rev = _approved_revisions.get(key)
    if approved_w is None or approved_rev is None:
        return False
    return _weights_match(approved_w, payload.weights) and approved_rev == _payload_revision(payload)


def _build_decision_record(
    payload: DecisionPayload,
    decision: Decision,
    decision_id: str,
    created_at: str,
    updated_at: str,
    revision: str,
) -> dict[str, Any]:
    return _build_decision_record_impl(
        title=payload.title,
        description=payload.description,
        options=payload.options,
        criteria=payload.criteria,
        values=payload.values,
        weights=payload.weights,
        decision=decision,
        decision_id=decision_id,
        created_at=created_at,
        updated_at=updated_at,
        revision=revision,
    )


def _supersede_session_approvals(session_id: str) -> None:
    for item in _pending_chat_approvals.values():
        if item.session_id == session_id and item.status == "pending":
            item.status = "superseded"


def _register_pending_approval(
    session_id: str,
    harness: AgentHarness,
    proposed_weights: dict[str, float],
) -> dict[str, Any]:
    _supersede_session_approvals(session_id)
    approval_id = uuid.uuid4().hex[:12]
    criteria = [dict(c) for c in harness.decision.criteria]
    weights = {str(k): float(v) for k, v in proposed_weights.items()}
    shares = _compute_weight_shares(weights)
    snapshot = {
        "options": list(harness.decision.options),
        "criteria": [dict(c) for c in harness.decision.criteria],
        "values": {opt: dict(row) for opt, row in harness.decision.values.items()},
    }
    record = PendingChatApproval(
        approval_id=approval_id,
        session_id=session_id,
        decision=snapshot,
        criteria=criteria,
        weights=weights,
        shares=shares,
        created_at_epoch=time.time(),
        status="pending",
    )
    _pending_chat_approvals[approval_id] = record
    return {
        "approval_id": approval_id,
        "session_id": session_id,
        "status": "pending",
        "criteria": criteria,
        "weights": weights,
        "shares": shares,
    }


async def _get_chat_harness(session_id: str = "default") -> tuple[AgentHarness, bool]:
    key = session_id.strip() or generate_session_id()
    restored = False
    async with _chat_lock:
        existing = _chat_harnesses.get(key)
        if existing is not None:
            meta = _session_meta.get(key)
            if meta is not None:
                meta.last_activity = time.time()
            return existing, False
        adapter = create_adapter()
        client = MCPClient()
        await client.connect()
        harness = AgentHarness(adapter, client)
        created_at = _utc_now()
        try:
            saved = _session_store.load_session(key)
            if saved is not None:
                restore_into_context(saved, harness.context)
                created_at = str(saved.get("created_at") or created_at)
                restored = True
        except StorageError:
            # Corrupt/invalid persisted session must not crash chat startup.
            restored = False
        _chat_clients[key] = client
        _chat_harnesses[key] = harness
        _session_meta[key] = SessionMeta(
            session_id=key,
            created_at=created_at,
            last_activity=time.time(),
            active_requests=0,
        )
        return harness, restored


def _persist_session(
    session_key: str,
    harness: AgentHarness,
    *,
    decision_id: str | None = None,
    decision_revision: str | None = None,
) -> None:
    meta = _session_meta.get(session_key)
    created_at = meta.created_at if meta else _utc_now()
    if meta is not None:
        meta.last_activity = time.time()
        if decision_id is not None:
            meta.decision_id = decision_id
        if decision_revision is not None:
            meta.decision_revision = decision_revision
    try:
        _session_store.save_session(
            session_key,
            harness.context,
            created_at=created_at,
            decision_id=meta.decision_id if meta else decision_id,
            decision_revision=meta.decision_revision if meta else decision_revision,
        )
    except StorageError:
        # Never fail a verified turn just because session snapshot writing failed.
        pass


def _safe_history_path(decision_id: str) -> Path:
    if not _DECISION_ID_RE.match(decision_id):
        raise HTTPException(
            status_code=422,
            detail="decision_id must be 1-128 characters of letters, numbers, '-' or '_'.",
        )
    history_root = _HISTORY_DIR.resolve()
    target = (history_root / f"{decision_id}.json").resolve()
    if not target.is_relative_to(history_root):
        raise HTTPException(status_code=422, detail="Invalid decision_id path.")
    return target


def _storage_status() -> str:
    try:
        if _HISTORY_DIR.exists():
            return "available" if _HISTORY_DIR.is_dir() and os.access(_HISTORY_DIR, os.W_OK) else "unavailable"
        parent = _HISTORY_DIR.resolve().parent
        return "available" if parent.exists() and os.access(parent, os.W_OK) else "unavailable"
    except OSError:
        return "unavailable"





def _criterion_objects(rows: list[dict[str, str]]) -> list[Criterion]:
    return [
        Criterion(
            name=row["name"],
            direction=row.get("direction", "higher_is_better"),
        )
        for row in rows
    ]


def _decision(payload: DecisionPayload) -> Decision:
    weights = payload.weights
    if weights is None:
        weights = {row["name"]: 1.0 for row in payload.criteria}
    try:
        return Decision(
            options=payload.options,
            criteria=_criterion_objects(payload.criteria),
            values=payload.values,
            weights=weights,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _active_model_config() -> tuple[str, str, bool]:
    """Return (provider, model, is_key_configured) for the active provider."""
    provider = (os.getenv("DECISIONLAB_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
    model = (os.getenv("DECISIONLAB_MODEL") or DEFAULT_MODEL).strip()
    if provider in ("nvidia", "nvidia_chat"):
        configured = bool((os.getenv("NVIDIA_API_KEY") or "").strip())
    elif provider in ("gemini", "google"):
        configured = bool(
            (os.getenv("GEMINI_API_KEY") or "").strip()
            or (os.getenv("GOOGLE_API_KEY") or "").strip()
        )
    else:
        configured = False
    return provider, model, configured


@app.get("/api/status")
def status() -> dict[str, Any]:
    provider, model, configured = _active_model_config()
    return {
        "provider": provider,
        "model": model,
        "configured": configured,
        "storage": _storage_status(),
        "active_sessions": len(_chat_harnesses),
    }


@app.post("/api/decisions/check")
def check_decision(
    payload: DecisionPayload,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        decision = _decision(payload)
    except HTTPException as exc:
        detail = exc.detail
        problems = detail if isinstance(detail, list) else [str(detail)]
        return {"ok": True, "ready": False, "problems": problems}
    problems = find_problems(decision)
    return {"ok": True, "ready": not problems, "problems": problems}


@app.post("/api/decisions/score")
def score_decision(
    payload: DecisionPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    if payload.weights is None:
        raise HTTPException(status_code=422, detail="Weights are required to score")
    decision = _decision(payload)
    try:
        if not _is_approved_for_payload(payload, user):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "approval_required",
                    "message": "Weights must be explicitly approved before scoring.",
                },
            )
        revision = _payload_revision(payload)
        ranking = rank_options(decision)
        ranking_payload = [
            {
                "option": score.option,
                "rank": score.rank,
                "total": round(score.total, 6),
                "normalized": score.normalized,
            }
            for score in ranking
        ]
        return {
            "ok": True,
            "revision": revision,
            "ranking": ranking_payload,
            "ties": detect_ties(ranking),
        }
    except DecisionValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/decisions/simulate")
def simulate_decision(
    payload: SimulationPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Read-only What-If simulation using the deterministic scoring engine.

    Never records approvals, modifies saved decisions, updates verified results,
    touches conversation history, or invokes any AI model.
    """
    if not _DECISION_ID_RE.match(payload.decision_id):
        raise HTTPException(
            status_code=422,
            detail="decision_id must be 1-128 characters of letters, numbers, '-' or '_'.",
        )
    if not payload.original_revision.strip():
        raise HTTPException(
            status_code=422,
            detail={"code": "missing_revision", "message": "original_revision is required."},
        )

    akey = _approval_key(user, payload.decision_id)
    approved_rev = _approved_revisions.get(akey)
    approved_dec = _approved_decisions.get(akey)
    if approved_rev is None or approved_dec is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "unknown_or_unapproved_decision",
                "message": "Approve and score this decision before running a simulation.",
            },
        )
    if approved_rev != payload.original_revision:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stale_revision",
                "message": "Original decision revision is stale. Re-approve and score first.",
            },
        )

    orig_options = [str(o).strip() for o in (approved_dec.get("options") or [])]
    sim_options = [str(o).strip() for o in payload.options]
    if sim_options != orig_options:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "options_mismatch",
                "message": "Simulation cannot add, remove, or rename alternatives.",
            },
        )

    orig_criteria = [
        (str(c.get("name", "")).strip(), str(c.get("direction", "higher_is_better")))
        for c in (approved_dec.get("criteria") or [])
    ]
    sim_criteria = [
        (str(c.get("name", "")).strip(), str(c.get("direction", "higher_is_better")))
        for c in payload.criteria
    ]
    if sim_criteria != orig_criteria:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "criteria_mismatch",
                "message": "Simulation cannot modify criteria or criterion directions.",
            },
        )

    if not payload.weights:
        raise HTTPException(status_code=422, detail="Weights are required for simulation.")
    if sum(max(0.0, float(v)) for v in payload.weights.values()) <= 0.0:
        raise HTTPException(
            status_code=422,
            detail="At least one criterion weight must be greater than zero.",
        )
    try:
        decision = Decision(
            options=payload.options,
            criteria=_criterion_objects(payload.criteria),
            values=payload.values,
            weights=payload.weights,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    problems = find_problems(decision)
    if problems:
        raise HTTPException(status_code=422, detail=problems)

    try:
        ranking = rank_options(decision)
    except DecisionValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    simulated_rev = _scoring_revision(
        payload.options,
        payload.criteria,
        payload.values,
        payload.weights,
    )
    ranking_payload = [
        {
            "option": score.option,
            "rank": score.rank,
            "total": round(score.total, 6),
            "normalized": score.normalized,
        }
        for score in ranking
    ]
    return {
        "ok": True,
        "simulated": True,
        "authoritative": False,
        "decision_id": payload.decision_id,
        "original_revision": payload.original_revision,
        "simulated_revision": simulated_rev,
        "effective_shares": _compute_weight_shares(payload.weights),
        "ranking": ranking_payload,
        "ties": detect_ties(ranking),
    }


@app.post("/api/decisions/flip-points")
def flip_points(
    payload: DecisionPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    if payload.weights is None:
        raise HTTPException(status_code=422, detail="Weights are required")
    decision = _decision(payload)
    if not _is_approved_for_payload(payload, user):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "approval_required",
                "message": "Weights must be explicitly approved before flip-point analysis.",
            },
        )
    revision = _payload_revision(payload)
    points = find_flip_points(decision)
    return {
        "ok": True,
        "revision": revision,
        "flip_points": [
            {
                "criterion": point.criterion,
                "direction": point.direction,
                "current_weight": point.current_weight,
                "new_weight": point.new_weight,
                "change": point.change,
                "old_winners": point.old_winners,
                "new_winners": point.new_winners,
            }
            for point in points
        ],
    }


@app.post("/api/decisions/approve")
def approve(
    payload: DecisionPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    if payload.weights is None:
        raise HTTPException(status_code=422, detail="Weights are required")
    decision = _decision(payload)
    problems = find_problems(decision)
    if problems:
        raise HTTPException(status_code=422, detail=problems)
    revision = _payload_revision(payload)
    akey = _approval_key(user, payload.decision_id)
    _approved_weights[akey] = dict(payload.weights)
    _approved_revisions[akey] = revision
    _approved_decisions[akey] = {
        "title": payload.title or "Untitled decision",
        "description": payload.description,
        "options": payload.options,
        "criteria": payload.criteria,
        "values": payload.values,
        "weights": payload.weights,
        "revision": revision,
    }
    return {
        "ok": True,
        "approved": True,
        "revision": revision,
        "weights": payload.weights,
    }


@app.post("/api/decisions/save")
async def save(
    payload: DecisionPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    decision = _decision(payload)
    problems = find_problems(decision)
    if problems:
        raise HTTPException(status_code=422, detail=problems)

    if not _is_approved_for_payload(payload, user):
        raise HTTPException(
            status_code=409,
            detail={"code": "approval_required", "message": "Approval is required before saving a scored decision."},
        )

    if not user.is_anonymous:
        if not _DECISION_ID_RE.match(payload.decision_id):
            raise HTTPException(
                status_code=422,
                detail="decision_id must be 1-128 characters of letters, numbers, '-' or '_'.",
            )
        repo = _decision_repo()
        now = _utc_now()
        revision = _payload_revision(payload)
        record = _build_decision_record(payload, decision, payload.decision_id, now, now, revision)
        try:
            saved = repo.save(
                user.user_id,
                payload.decision_id,
                record,
                expected_revision=payload.expected_revision,
            )
        except StorageError as exc:
            if str(exc) == "revision_conflict":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "revision_conflict",
                        "message": "This decision has been modified elsewhere. Reload before saving.",
                    },
                ) from exc
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {
            "ok": True,
            "decision_id": payload.decision_id,
            "revision": revision,
            "created_at": saved.get("created_at", now),
            "updated_at": now,
        }

    target_path = _safe_history_path(payload.decision_id)
    async with _get_decision_lock(payload.decision_id):
        now = _utc_now()
        created_at = now
        if target_path.exists():
            try:
                existing_env = load_decision_envelope(target_path)
                existing_rec = existing_env["decision"]
                existing_rev = existing_rec.get("revision") or _scoring_revision(
                    (existing_rec.get("decision") or {}).get("options") or [],
                    (existing_rec.get("decision") or {}).get("criteria") or [],
                    (existing_rec.get("decision") or {}).get("values") or {},
                    (existing_rec.get("decision") or {}).get("weights") or {},
                )
                if payload.expected_revision and payload.expected_revision != existing_rev:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "code": "revision_conflict",
                            "message": "This decision has been modified elsewhere. Reload before saving.",
                        },
                    )
                created_at = existing_rec.get("created_at") or existing_env.get("saved_at") or now
            except StorageError as exc:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "corrupt_record", "message": str(exc)},
                ) from exc

        revision = _payload_revision(payload)
        record = _build_decision_record(payload, decision, payload.decision_id, created_at, now, revision)
        try:
            save_decision(record, target_path)
        except StorageError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "ok": True,
            "decision_id": payload.decision_id,
            "revision": revision,
            "created_at": created_at,
            "updated_at": now,
        }


@app.post("/api/decisions/save-as-new")
def save_as_new(
    payload: DecisionPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    decision = _decision(payload)
    problems = find_problems(decision)
    if problems:
        raise HTTPException(status_code=422, detail=problems)

    if not _is_approved_for_payload(payload, user):
        raise HTTPException(
            status_code=409,
            detail={"code": "approval_required", "message": "Approval is required before saving a scored decision."},
        )

    new_id = f"decision-{uuid.uuid4().hex[:8]}"
    now = _utc_now()
    revision = _payload_revision(payload)
    record = _build_decision_record(payload, decision, new_id, now, now, revision)
    if not user.is_anonymous:
        try:
            _decision_repo().save(user.user_id, new_id, record)
        except StorageError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "ok": True,
            "decision_id": new_id,
            "revision": revision,
            "created_at": now,
            "updated_at": now,
        }
    target_path = _safe_history_path(new_id)
    try:
        save_decision(record, target_path)
    except StorageError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "ok": True,
        "decision_id": new_id,
        "revision": revision,
        "created_at": now,
        "updated_at": now,
    }


@app.get("/api/decisions/{decision_id}")
def get_decision(
    decision_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    if not user.is_anonymous:
        if not _DECISION_ID_RE.match(decision_id):
            raise HTTPException(
                status_code=422,
                detail="decision_id must be 1-128 characters of letters, numbers, '-' or '_'.",
            )
        try:
            record = _decision_repo().get(user.user_id, decision_id)
        except StorageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if record is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "not_found", "message": "Saved decision not found."},
            )
        dec = record.get("decision") or {}
        options = dec.get("options") or []
        criteria = dec.get("criteria") or []
        values = dec.get("values") or {}
        weights = dec.get("weights") or {}
        revision = record.get("revision") or _scoring_revision(options, criteria, values, weights)
        saved_at = record.get("saved_at")
        return {
            "ok": True,
            "decision_id": decision_id,
            "title": record.get("title", "Untitled decision"),
            "description": record.get("description", ""),
            "status": record.get("status", "completed"),
            "saved_at": saved_at,
            "created_at": record.get("created_at") or saved_at,
            "updated_at": record.get("updated_at") or saved_at,
            "revision": revision,
            "decision": {
                "options": options,
                "criteria": criteria,
                "values": values,
                "weights": weights,
            },
            "historical_result": record.get("result") or None,
            "record": record,
        }

    target_path = _safe_history_path(decision_id)
    if not target_path.exists():
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message": "Saved decision not found."},
        )
    try:
        envelope = load_decision_envelope(target_path)
    except StorageError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "corrupt_record", "message": str(exc)},
        ) from exc

    record = envelope["decision"]
    dec = record.get("decision") or {}
    options = dec.get("options") or []
    criteria = dec.get("criteria") or []
    values = dec.get("values") or {}
    weights = dec.get("weights") or {}
    revision = record.get("revision") or _scoring_revision(options, criteria, values, weights)
    saved_at = envelope.get("saved_at")
    return {
        "ok": True,
        "decision_id": decision_id,
        "title": record.get("title", "Untitled decision"),
        "description": record.get("description", ""),
        "status": record.get("status", "completed"),
        "saved_at": saved_at,
        "created_at": record.get("created_at") or saved_at,
        "updated_at": record.get("updated_at") or saved_at,
        "revision": revision,
        "decision": {
            "options": options,
            "criteria": criteria,
            "values": values,
            "weights": weights,
        },
        "historical_result": record.get("result") or None,
        "record": record,
    }


@app.get("/api/history")
def history(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    if not user.is_anonymous:
        items = _decision_repo().list_by_owner(user.user_id)
        return {
            "ok": True,
            "decisions": [
                {
                    "decision_id": item.get("decision_id"),
                    "title": item.get("title", "Untitled decision"),
                    "description": item.get("description", ""),
                    "status": item.get("status", "completed"),
                    "saved_at": item.get("saved_at"),
                    "created_at": item.get("created_at") or item.get("saved_at"),
                    "updated_at": item.get("updated_at") or item.get("saved_at"),
                    "revision": item.get("revision"),
                    "record": item,
                }
                for item in items
            ],
        }
    records: list[dict[str, Any]] = []
    corrupt_files: list[str] = []
    if not _HISTORY_DIR.exists():
        return {"ok": True, "decisions": records}
    for path in sorted(_HISTORY_DIR.glob("*.json"), reverse=True):
        if path.name.startswith("."):
            continue
        try:
            envelope = load_decision_envelope(path)
            record = envelope["decision"]
        except StorageError:
            corrupt_files.append(path.name)
            continue
        dec = record.get("decision") or {}
        rev = record.get("revision") or _scoring_revision(
            dec.get("options") or [],
            dec.get("criteria") or [],
            dec.get("values") or {},
            dec.get("weights") or {},
        )
        saved_at = envelope.get("saved_at")
        records.append(
            {
                "decision_id": path.stem,
                "title": record.get("title", "Untitled decision"),
                "description": record.get("description", ""),
                "status": record.get("status", "completed"),
                "saved_at": saved_at,
                "created_at": record.get("created_at") or saved_at,
                "updated_at": record.get("updated_at") or saved_at,
                "revision": rev,
                "record": record,
            }
        )
    response: dict[str, Any] = {"ok": True, "decisions": records}
    if corrupt_files:
        response["corrupt_count"] = len(corrupt_files)
        response["corrupt_files"] = corrupt_files
    return response


@app.get("/api/chat/status")
def chat_status() -> dict[str, Any]:
    provider, model, configured = _active_model_config()
    return {
        "configured": configured,
        "provider": provider,
        "model": model,
    }


def _attach_usage_hooks(harness: AgentHarness, session_key: str) -> None:
    provider, model, _ = _active_model_config()

    def _make_provider_hooks(prov_name: str, default_model: str | None):
        def _before(is_retry: bool = False) -> None:
            _usage_tracker.reserve_provider_call(
                session_key, provider=prov_name, model=default_model, is_retry=is_retry
            )

        def _after(
            *,
            succeeded: bool,
            model: str | None = None,
            usage: dict[str, Any] | None = None,
            reason: str | None = None,
        ) -> None:
            u = usage or {}
            in_tok = u.get("input_tokens") if u.get("input_tokens") is not None else u.get("prompt_tokens")
            out_tok = u.get("output_tokens") if u.get("output_tokens") is not None else u.get("completion_tokens")
            _usage_tracker.record_provider_outcome(
                session_key,
                succeeded=succeeded,
                provider=prov_name,
                model=model or default_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                reason=reason,
            )

        return _before, _after

    from backend.harness.model_adapter import (
        GeminiAdapter,
        NvidiaChatAdapter,
        NvidiaDecisionAdapter,
    )
    from backend.harness.openrouter_fallback import FallbackModelAdapter

    if isinstance(harness.adapter, FallbackModelAdapter):
        harness.adapter.set_attempt_hooks(_make_provider_hooks)
        harness.adapter._on_fallback = lambda p, s, reason: _usage_tracker.record_provider_outcome(
            session_key,
            succeeded=False,
            provider=p,
            model=getattr(harness.adapter.primary, "_model", None),
            reason=f"fallback_to_{s}:{reason}",
        )
        harness._before_model_call = None
        harness._after_model_call = None
    elif isinstance(harness.adapter, (NvidiaChatAdapter, NvidiaDecisionAdapter, GeminiAdapter)):
        _before, _after = _make_provider_hooks(provider, model)
        # Per-attempt hooks inside adapter.generate() prevent double counting with retries.
        harness.adapter._before_attempt = _before
        harness.adapter._after_attempt = _after
        harness._before_model_call = None
        harness._after_model_call = None
    else:
        _before, _after = _make_provider_hooks(provider, model)
        harness._before_model_call = _before
        harness._after_model_call = _after


def _raise_usage_http_error(exc: UsageLimitError) -> None:
    headers: dict[str, str] = {}
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.to_detail(),
        headers=headers or None,
    )


@app.get("/api/chat/usage")
def chat_usage(
    session_id: str = "default",
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    raw_session = (session_id or "").strip() or "default"
    try:
        key = validate_session_id(raw_session)
    except StorageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _usage_tracker.get_session_usage(_usage_owner_key(user, key))


@app.post("/api/chat")
async def chat(
    request: Request,
    payload: ChatPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="Message is required")
    if len(message) > _usage_config.max_message_chars:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "AI_MESSAGE_TOO_LONG",
                "message": f"Your message exceeds the maximum allowed length ({_usage_config.max_message_chars} characters).",
            },
        )
    raw_session = payload.session_id.strip()
    if raw_session:
        try:
            validated_session = validate_session_id(raw_session)
        except StorageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        validated_session = generate_session_id()
    session_key = _scoped_session_key(user, validated_session)
    usage_key = _usage_owner_key(user, session_key)
    _, _, configured = _active_model_config()
    if not configured and session_key not in _chat_harnesses:
        return {
            "ok": False,
            "reply": "The AI assistant is not configured. Configure a server-side API key before starting a chat.",
            "error": {"code": "model_config", "message": "No server-side model API key is configured."},
        }
    try:
        _usage_tracker.reserve_turn(usage_key, count_message=True)
    except UsageLimitError as exc:
        _raise_usage_http_error(exc)

    session_lock = _get_session_lock(session_key)
    try:
        async with session_lock:
            meta: SessionMeta | None = None
            try:
                harness, restored = await _get_chat_harness(session_key)
                _attach_usage_hooks(harness, usage_key)
                meta = _session_meta.get(session_key)
                if meta is not None:
                    meta.active_requests += 1
                    meta.last_activity = time.time()
                context_note = _format_workspace_context_for_agent(payload.decision_context)
                decision_id = (
                    str(payload.decision_context.get("decision_id"))
                    if isinstance(payload.decision_context, dict) and payload.decision_context.get("decision_id")
                    else None
                )
                source_revision = (
                    str(payload.decision_context.get("revision"))
                    if isinstance(payload.decision_context, dict) and payload.decision_context.get("revision")
                    else None
                )
                if context_note is not None:
                    # Attach structured Workspace state transiently as a system data note without polluting user chat history
                    from backend.harness.model_adapter import ChatMessage

                    saved_msgs = list(harness.context.messages)
                    harness.context.messages = [
                        *saved_msgs,
                        ChatMessage(role="system", content=context_note),
                    ]
                    try:
                        result = await harness.handle_user_message(message)
                    finally:
                        # Keep the new messages added during this turn, dropping the transient snapshot note
                        harness.context.messages = [
                            m for m in harness.context.messages if m.content != context_note
                        ]
                else:
                    result = await harness.handle_user_message(message)
                approval_request: dict[str, Any] | None = None
                if result.awaiting_approval and result.proposed_weights:
                    approval_request = _register_pending_approval(
                        session_key, harness, result.proposed_weights
                    )
                else:
                    _supersede_session_approvals(session_key)
                _persist_session(
                    session_key,
                    harness,
                    decision_id=decision_id,
                    decision_revision=source_revision,
                )
                decision_proposal = _extract_decision_proposal(harness, result, source_revision)
                return {
                    "ok": True,
                    "session_id": session_key,
                    "session_restored": restored,
                    "reply": result.reply,
                    "awaiting_approval": result.awaiting_approval,
                    "proposed_weights": result.proposed_weights,
                    "approval_request": approval_request,
                    "decision_proposal": decision_proposal,
                    "tool_results": result.tool_results,
                    "blocked_tools": result.blocked_tools,
                    "verified_result_shown": result.verified_result_shown,
                    "usage": _usage_tracker.get_session_usage(usage_key),
                }
            except UsageLimitError as exc:
                _raise_usage_http_error(exc)
            except Exception as exc:
                return {
                    "ok": False,
                    "reply": f"The assistant could not complete the request: {type(exc).__name__}.",
                    "error": {"code": "chat_error", "message": _redact_secrets(str(exc))},
                }
            finally:
                if meta is not None and meta.active_requests > 0:
                    meta.active_requests -= 1
    finally:
        _usage_tracker.release_turn(usage_key)


@app.post("/api/chat/approve")
async def chat_approve(
    payload: ChatApprovalPayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    raw_session = payload.session_id.strip()
    approval_id = payload.approval_id.strip()
    if not raw_session or not approval_id:
        raise HTTPException(status_code=422, detail="session_id and approval_id are required.")
    try:
        validated_session = validate_session_id(raw_session)
    except StorageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session_id = _scoped_session_key(user, validated_session)
    usage_key = _usage_owner_key(user, session_id)

    session_lock = _get_session_lock(session_id)
    async with session_lock:
        pending = _pending_chat_approvals.get(approval_id)
        if pending is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "code": "unknown_approval",
                    "message": "Approval request expired or server restarted. Request fresh weight approval.",
                },
            )
        if pending.session_id != session_id:
            raise HTTPException(
                status_code=403,
                detail={"code": "session_mismatch", "message": "Approval request belongs to a different session."},
            )
        if (
            pending.status == "pending"
            and pending.created_at_epoch > 0.0
            and (time.time() - pending.created_at_epoch) > _session_config.pending_approval_timeout_s
        ):
            pending.status = "expired"
        harness = _chat_harnesses.get(session_id)
        if harness is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "unknown_session", "message": "Chat session not found or expired."},
            )
        if pending.status != "pending":
            raise HTTPException(
                status_code=409,
                detail={"code": f"approval_{pending.status}", "message": f"Approval request is already {pending.status}."},
            )

        current_snapshot = {
            "options": list(harness.decision.options),
            "criteria": [dict(c) for c in harness.decision.criteria],
            "values": {opt: dict(row) for opt, row in harness.decision.values.items()},
        }
        proposed = harness.decision.proposed_weights
        if (
            current_snapshot != pending.decision
            or proposed is None
            or not _weights_match(proposed, pending.weights)
        ):
            pending.status = "superseded"
            raise HTTPException(
                status_code=409,
                detail={"code": "stale_approval", "message": "Decision data or weights changed; request a new approval."},
            )

        if payload.action == "reject":
            pending.status = "rejected"
            harness.rules.invalidate_approval()
            reject_reply = "Weights rejected. Tell me how you would like to adjust the weights or criteria."
            harness.context.add_assistant(reject_reply)
            _persist_session(session_id, harness)
            return {
                "ok": True,
                "status": "rejected",
                "approval_id": pending.approval_id,
                "session_id": session_id,
                "reply": reject_reply,
                "awaiting_approval": False,
                "approval_request": None,
            }

        pending.status = "approved"
        harness.record_approval(pending.weights)
        try:
            _usage_tracker.reserve_turn(usage_key, count_message=False)
        except UsageLimitError as exc:
            _raise_usage_http_error(exc)
        _attach_usage_hooks(harness, usage_key)
        meta = _session_meta.get(session_id)
        if meta is not None:
            meta.active_requests += 1
            meta.last_activity = time.time()
        try:
            result = await harness.handle_user_message(
                "I approve these weights. Please continue and score the options."
            )
            next_approval: dict[str, Any] | None = None
            if result.awaiting_approval and result.proposed_weights:
                next_approval = _register_pending_approval(
                    session_id, harness, result.proposed_weights
                )
            _persist_session(session_id, harness)
            return {
                "ok": True,
                "status": "approved",
                "approval_id": pending.approval_id,
                "session_id": session_id,
                "reply": result.reply,
                "awaiting_approval": result.awaiting_approval,
                "proposed_weights": result.proposed_weights,
                "approval_request": next_approval,
                "tool_results": result.tool_results,
                "blocked_tools": result.blocked_tools,
                "verified_result_shown": result.verified_result_shown,
            }
        except UsageLimitError as exc:
            _raise_usage_http_error(exc)
        except Exception as exc:
            return {
                "ok": False,
                "status": "approved",
                "approval_id": pending.approval_id,
                "session_id": session_id,
                "reply": f"The assistant could not complete scoring: {type(exc).__name__}.",
                "awaiting_approval": False,
                "approval_request": None,
                "error": {"code": "chat_error", "message": _redact_secrets(str(exc))},
            }
        finally:
            _usage_tracker.release_turn(usage_key)
            if meta is not None and meta.active_requests > 0:
                meta.active_requests -= 1


_FRONTEND_DIST = Path(__file__).resolve().parents[1] / "dist"
if _FRONTEND_DIST.exists():
    _ASSETS_DIR = _FRONTEND_DIST / "assets"
    if _ASSETS_DIR.exists():
        app.mount("/assets", StaticFiles(directory=str(_ASSETS_DIR)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        dist_root = _FRONTEND_DIST.resolve()
        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(dist_root / "index.html")
