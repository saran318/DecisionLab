"""Phase 4C — Safe, idempotent PostgreSQL schema migration runner.

Usage:
    DATABASE_URL=postgresql://... python -m backend.storage.migrate

Reads `backend/storage/db_schema.sql` and applies it inside a single transaction.
Never logs or prints connection strings or credentials.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

SCHEMA_PATH = Path(__file__).with_name("db_schema.sql")


def apply_schema(database_url: str, *, schema_path: Path = SCHEMA_PATH) -> None:
    """Apply db_schema.sql idempotently inside a single PostgreSQL transaction."""
    url = (database_url or "").strip()
    if not url:
        raise ValueError("DATABASE_URL is required to run PostgreSQL migrations.")
    if not schema_path.is_file():
        raise FileNotFoundError(f"Schema file not found: {schema_path.name}")

    try:
        import psycopg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("PostgreSQL driver (psycopg) is not installed.") from exc

    sql = schema_path.read_text(encoding="utf-8")
    with psycopg.connect(url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()


def main() -> int:
    load_dotenv()
    # Prefer unpooled/direct URL for schema migrations (Neon best practice).
    url = (os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("DATABASE_URL") or "").strip()
    if not url:
        print("Error: DATABASE_URL_UNPOOLED or DATABASE_URL environment variable is not set.", file=sys.stderr)
        return 1
    try:
        apply_schema(url)
        print("Applied DecisionLab PostgreSQL schema successfully (idempotent).")
        return 0
    except Exception as exc:
        # Never print exc details that might include DSN/credentials.
        print(f"Migration failed ({type(exc).__name__}). Verify DATABASE_URL and connectivity.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
