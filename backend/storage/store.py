"""Atomic local persistence for validated decision dictionaries."""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.storage.logs import redact


class StorageError(Exception):
    """Raised when a decision cannot be saved or loaded safely."""


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def backup_path_for(path: str | os.PathLike) -> Path:
    """Return the hidden, single-slot backup path alongside a record file."""
    destination = Path(path)
    return destination.parent / f".{destination.name}.bak"


def atomic_write_json(
    payload: dict[str, Any],
    path: str | os.PathLike,
    *,
    create_backup: bool = False,
) -> Path:
    """Atomically write a redacted JSON dict to ``path`` using same-dir temp + fsync."""
    if not isinstance(payload, dict):
        raise StorageError("payload must be a dictionary")

    destination = Path(path)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError(f"could not create parent directory: {exc}") from exc

    redacted_payload = redact(payload)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(destination.parent),
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            json.dump(redacted_payload, handle, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())

        if create_backup and destination.is_file():
            try:
                existing_bytes = destination.read_bytes()
                # Only back up valid JSON so we never overwrite a good backup with corrupt data.
                json.loads(existing_bytes.decode("utf-8"))
                bak = backup_path_for(destination)
                bak_tmp: str | None = None
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        dir=str(destination.parent),
                        prefix=f".{destination.name}.bak.",
                        suffix=".tmp",
                        delete=False,
                    ) as bak_handle:
                        bak_tmp = bak_handle.name
                        bak_handle.write(existing_bytes)
                        bak_handle.flush()
                        os.fsync(bak_handle.fileno())
                    os.replace(bak_tmp, bak)
                finally:
                    if bak_tmp is not None:
                        Path(bak_tmp).unlink(missing_ok=True)
            except (OSError, UnicodeDecodeError, ValueError):
                # Keep the previous valid backup if the current destination cannot be read/parsed.
                pass

        os.replace(temp_name, destination)
        return destination
    except (OSError, TypeError, ValueError) as exc:
        if temp_name is not None:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass
        raise StorageError(f"could not save file '{destination.name}': {exc}") from exc


def cleanup_abandoned_temp_files(
    directory: str | os.PathLike,
    *,
    max_age_seconds: float = 3600.0,
    now: float | None = None,
) -> int:
    """Remove abandoned hidden ``.*.tmp`` files older than ``max_age_seconds``."""
    target_dir = Path(directory)
    if not target_dir.is_dir():
        return 0
    current = time.time() if now is None else now
    removed = 0
    for entry in target_dir.iterdir():
        if not (entry.is_file() and entry.name.startswith(".") and entry.name.endswith(".tmp")):
            continue
        try:
            age = current - entry.stat().st_mtime
            if age >= max_age_seconds:
                entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def save_decision(
    data: dict,
    path: str | os.PathLike,
    *,
    create_backup: bool = True,
) -> Path:
    """Save a decision in an atomic, redacted JSON envelope."""
    if not isinstance(data, dict):
        raise StorageError("decision data must be a dictionary")

    envelope = {
        "schema_version": 1,
        "saved_at": _utc_timestamp(),
        "decision": redact(data),
    }
    return atomic_write_json(envelope, path, create_backup=create_backup)


def load_decision_envelope(path: str | os.PathLike) -> dict:
    """Load and validate a decision JSON envelope (schema_version, saved_at, decision)."""
    source = Path(path)
    if not source.is_file():
        raise StorageError(f"decision file not found: '{source.name}'")

    try:
        with source.open("r", encoding="utf-8") as handle:
            envelope: Any = json.load(handle)
    except json.JSONDecodeError as exc:
        raise StorageError(f"corrupt JSON in decision file '{source.name}': {exc.msg}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise StorageError(f"could not read decision file '{source.name}': {exc}") from exc

    if not isinstance(envelope, dict):
        raise StorageError("wrong envelope shape: top-level JSON must be an object")
    if (
        "schema_version" not in envelope
        or not isinstance(envelope["schema_version"], int)
        or isinstance(envelope["schema_version"], bool)
    ):
        raise StorageError("wrong envelope shape: schema_version must be an integer")
    if envelope["schema_version"] != 1:
        raise StorageError(
            f"unsupported schema_version {envelope['schema_version']}; expected 1"
        )
    if "saved_at" not in envelope or not isinstance(envelope["saved_at"], str):
        raise StorageError("wrong envelope shape: saved_at must be a string")
    if "decision" not in envelope or not isinstance(envelope["decision"], dict):
        raise StorageError("wrong envelope shape: decision must be an object")

    return envelope


def load_decision(path: str | os.PathLike) -> dict:
    """Load and validate a decision from a JSON envelope."""
    return load_decision_envelope(path)["decision"]
