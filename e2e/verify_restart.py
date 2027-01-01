"""Task 2: Actual process-level backend restart verification.

Starts a real uvicorn subprocess against isolated temp directories, exercises
session creation, pending approval, hard stop, fresh subprocess restart,
session continuity, stale approval rejection, and fresh approval + scoring.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
PORT = 8012
BASE_URL = f"http://127.0.0.1:{PORT}"


def wait_for_server(timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(f"{BASE_URL}/api/status", timeout=1.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Server did not start on {BASE_URL} within {timeout_s}s")


def start_backend(history_dir: Path, session_dir: Path) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["E2E_PORT"] = str(PORT)
    env["DECISIONLAB_HISTORY_DIR"] = str(history_dir)
    env["DECISIONLAB_SESSION_DIR"] = str(session_dir)
    env["DECISIONLAB_PROVIDER"] = "nvidia_chat"
    env["NVIDIA_API_KEY"] = "restart-test-dummy-key"
    return subprocess.Popen(
        [sys.executable, str(REPO_ROOT / "e2e" / "mock_backend_server.py")],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="decisionlab_restart_") as tmp:
        tmp_path = Path(tmp)
        history_dir = tmp_path / "decisions"
        session_dir = tmp_path / "sessions"
        history_dir.mkdir()
        session_dir.mkdir()

        session_id = "restart-proc-sess-1"
        results: dict[str, object] = {}

        # --- Process #1 ---
        p1 = start_backend(history_dir, session_dir)
        try:
            wait_for_server()
            r1 = httpx.post(
                f"{BASE_URL}/api/chat",
                json={"session_id": session_id, "message": "Compare Atlas and Meridian laptops"},
                timeout=30.0,
            )
            r1.raise_for_status()
            d1 = r1.json()
            assert d1["ok"] is True, f"Turn 1 failed: {d1}"
            assert d1["awaiting_approval"] is True, f"Expected awaiting_approval: {d1}"
            old_approval_id = d1["approval_request"]["approval_id"]
            results["turn1_approval_id"] = old_approval_id

            session_file = session_dir / f"{session_id}.json"
            assert session_file.exists(), "Persisted session file was not created"
            persisted = json.loads(session_file.read_text(encoding="utf-8"))
            assert "restart-test-dummy-key" not in session_file.read_text(encoding="utf-8")
            assert persisted["schema_version"] == 1
            results["persisted_message_count"] = len(persisted["messages"])
        finally:
            p1.terminate()
            p1.wait(timeout=10)
        results["process1_stopped"] = True

        # --- Process #2 (fresh process, same temp storage) ---
        p2 = start_backend(history_dir, session_dir)
        try:
            wait_for_server()

            # Stale approval ID from process #1 must be rejected clearly
            stale = httpx.post(
                f"{BASE_URL}/api/chat/approve",
                json={"session_id": session_id, "approval_id": old_approval_id, "action": "approve"},
                timeout=15.0,
            )
            assert stale.status_code == 404, f"Expected 404 on stale approval, got {stale.status_code}: {stale.text}"
            results["stale_approval_status"] = stale.status_code
            results["stale_approval_detail"] = stale.json()["detail"]

            # Continue chat -> session restored, fresh approval requested
            r2 = httpx.post(
                f"{BASE_URL}/api/chat",
                json={"session_id": session_id, "message": "Continue comparing Atlas and Meridian"},
                timeout=30.0,
            )
            r2.raise_for_status()
            d2 = r2.json()
            assert d2["ok"] is True, f"Turn 2 failed: {d2}"
            assert d2["session_restored"] is True, f"Expected session_restored=True: {d2}"
            assert d2["awaiting_approval"] is True, f"Expected fresh approval: {d2}"
            new_approval_id = d2["approval_request"]["approval_id"]
            assert new_approval_id != old_approval_id
            results["turn2_session_restored"] = True
            results["turn2_new_approval_id"] = new_approval_id

            # Fresh approve -> scores via real MCP
            r3 = httpx.post(
                f"{BASE_URL}/api/chat/approve",
                json={"session_id": session_id, "approval_id": new_approval_id, "action": "approve"},
                timeout=30.0,
            )
            r3.raise_for_status()
            d3 = r3.json()
            assert d3["ok"] is True, f"Fresh approve failed: {d3}"
            assert d3["status"] == "approved"
            assert "Atlas" in d3["reply"], f"Expected verified score reply: {d3}"
            results["fresh_approve_reply"] = d3["reply"]

            # Duplicate approval must fail with 409 (no duplicate scoring)
            dup = httpx.post(
                f"{BASE_URL}/api/chat/approve",
                json={"session_id": session_id, "approval_id": new_approval_id, "action": "approve"},
                timeout=15.0,
            )
            assert dup.status_code == 409, f"Expected 409 on duplicate approve, got {dup.status_code}"
            results["duplicate_approval_status"] = dup.status_code
        finally:
            p2.terminate()
            p2.wait(timeout=10)
        results["process2_stopped"] = True

        print(json.dumps({"ok": True, "results": results}, indent=2))


if __name__ == "__main__":
    main()
