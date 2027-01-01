"""Phase 4B — Owner-scoped decision storage repository.

Supports:
- LocalDecisionRepository: isolated per-owner directories using existing atomic
  store.py writes (never touches legacy anonymous data/decisions/ files).
- PostgresDecisionRepository: parameterized PostgreSQL adapter for AWS Amplify
  Basic PostgreSQL when DATABASE_URL is configured and psycopg is installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from backend.storage.store import (
    StorageError,
    load_decision_envelope,
    save_decision,
)

_DECISION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _safe_owner_dir(root: Path, owner_id: str) -> Path:
    digest = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()[:24]
    return root / f"owner-{digest}"


class LocalDecisionRepository:
    """Owner-isolated atomic JSON repository for local dev and offline tests."""

    def __init__(self, root_dir: str | os.PathLike) -> None:
        self.root_dir = Path(root_dir)

    def _target(self, owner_id: str, decision_id: str) -> Path:
        if not _DECISION_ID_RE.match(decision_id):
            raise StorageError("Invalid decision_id format.")
        owner_root = _safe_owner_dir(self.root_dir, owner_id).resolve()
        target = (owner_root / f"{decision_id}.json").resolve()
        if not target.is_relative_to(owner_root):
            raise StorageError("Invalid decision_id path.")
        return target

    def save(
        self,
        owner_id: str,
        decision_id: str,
        record: dict[str, Any],
        *,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        target = self._target(owner_id, decision_id)
        if target.exists():
            existing_env = load_decision_envelope(target)
            existing_rec = existing_env["decision"]
            if existing_rec.get("owner_id") != owner_id:
                raise StorageError("Decision belongs to a different owner.")
            existing_rev = existing_rec.get("revision")
            if expected_revision and existing_rev != expected_revision:
                raise StorageError("revision_conflict")
            if existing_rec.get("created_at"):
                record = {**record, "created_at": existing_rec["created_at"]}
        owned_record = {**record, "owner_id": owner_id, "decision_id": decision_id}
        save_decision(owned_record, target)
        return owned_record

    def get(self, owner_id: str, decision_id: str) -> dict[str, Any] | None:
        target = self._target(owner_id, decision_id)
        if not target.is_file():
            return None
        envelope = load_decision_envelope(target)
        record = envelope["decision"]
        if record.get("owner_id") != owner_id:
            return None
        return {**record, "saved_at": envelope.get("saved_at")}

    def list_by_owner(self, owner_id: str) -> list[dict[str, Any]]:
        owner_root = _safe_owner_dir(self.root_dir, owner_id)
        if not owner_root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in sorted(owner_root.glob("*.json"), reverse=True):
            if path.name.startswith("."):
                continue
            try:
                env = load_decision_envelope(path)
                rec = env["decision"]
                if rec.get("owner_id") != owner_id:
                    continue
                items.append({**rec, "decision_id": path.stem, "saved_at": env.get("saved_at")})
            except StorageError:
                continue
        return items


class PostgresDecisionRepository:
    """Parameterized PostgreSQL repository for Amplify Basic PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def _connect(self):
        try:
            import psycopg  # type: ignore[import-not-found]
        except ImportError as exc:
            raise StorageError("PostgreSQL driver (psycopg) is not installed.") from exc
        try:
            return psycopg.connect(self.database_url, connect_timeout=5)
        except Exception as exc:
            raise StorageError("Database is temporarily unavailable.") from exc

    def save(
        self,
        owner_id: str,
        decision_id: str,
        record: dict[str, Any],
        *,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        if not _DECISION_ID_RE.match(decision_id):
            raise StorageError("Invalid decision_id format.")
        conn = self._connect()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner_id,))
                    cur.execute(
                        "SELECT revision, created_at FROM decisions WHERE owner_id = %s AND decision_id = %s FOR UPDATE",
                        (owner_id, decision_id),
                    )
                    existing = cur.fetchone()
                    if existing and expected_revision and existing[0] != expected_revision:
                        raise StorageError("revision_conflict")
                    cur.execute(
                        """
                        INSERT INTO decisions (
                            owner_id, decision_id, title, description, status,
                            decision_json, result_json, revision, schema_version, created_at, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s)
                        ON CONFLICT (owner_id, decision_id) DO UPDATE SET
                            title = EXCLUDED.title,
                            description = EXCLUDED.description,
                            status = EXCLUDED.status,
                            decision_json = EXCLUDED.decision_json,
                            result_json = EXCLUDED.result_json,
                            revision = EXCLUDED.revision,
                            updated_at = EXCLUDED.updated_at
                        """,
                        (
                            owner_id,
                            decision_id,
                            record.get("title", "Untitled decision"),
                            record.get("description", ""),
                            record.get("status", "completed"),
                            json.dumps(record.get("decision") or {}),
                            json.dumps(record.get("result")) if record.get("result") is not None else None,
                            record.get("revision", ""),
                            1,
                            existing[1] if existing else record.get("created_at"),
                            record.get("updated_at"),
                        ),
                    )
            return {**record, "owner_id": owner_id, "decision_id": decision_id}
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError("Could not save decision to database.") from exc
        finally:
            conn.close()

    def get(self, owner_id: str, decision_id: str) -> dict[str, Any] | None:
        if not _DECISION_ID_RE.match(decision_id):
            raise StorageError("Invalid decision_id format.")
        conn = self._connect()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner_id,))
                    cur.execute(
                        """
                        SELECT decision_id, title, description, status, decision_json, result_json, revision, created_at, updated_at
                        FROM decisions
                        WHERE owner_id = %s AND decision_id = %s
                        """,
                        (owner_id, decision_id),
                    )
                    row = cur.fetchone()
                    if not row:
                        return None
                    return {
                        "owner_id": owner_id,
                        "decision_id": row[0],
                        "title": row[1],
                        "description": row[2],
                        "status": row[3],
                        "decision": row[4],
                        "result": row[5],
                        "revision": row[6],
                        "created_at": str(row[7]),
                        "updated_at": str(row[8]),
                        "saved_at": str(row[8]),
                    }
        except Exception as exc:
            raise StorageError("Could not retrieve decision from database.") from exc
        finally:
            conn.close()

    def list_by_owner(self, owner_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.current_owner_id', %s, true)", (owner_id,))
                    cur.execute(
                        """
                        SELECT decision_id, title, description, status, decision_json, result_json, revision, created_at, updated_at
                        FROM decisions
                        WHERE owner_id = %s
                        ORDER BY updated_at DESC
                        """,
                        (owner_id,),
                    )
                    return [
                        {
                            "owner_id": owner_id,
                            "decision_id": row[0],
                            "title": row[1],
                            "description": row[2],
                            "status": row[3],
                            "decision": row[4],
                            "result": row[5],
                            "revision": row[6],
                            "created_at": str(row[7]),
                            "updated_at": str(row[8]),
                            "saved_at": str(row[8]),
                        }
                        for row in cur.fetchall()
                    ]
        except Exception as exc:
            raise StorageError("Could not list decisions from database.") from exc
        finally:
            conn.close()
