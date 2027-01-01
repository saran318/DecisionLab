import os

from fastapi.testclient import TestClient

from backend.api import app


client = TestClient(app)


def laptop_payload():
    return {
        "decision_id": "test-laptops",
        "title": "Laptop decision",
        "description": "Compare three laptops.",
        "options": ["A", "B"],
        "criteria": [
            {"name": "price", "direction": "lower_is_better"},
            {"name": "speed", "direction": "higher_is_better"},
        ],
        "values": {
            "A": {"price": 10, "speed": 5},
            "B": {"price": 20, "speed": 10},
        },
        "weights": {"price": 5, "speed": 5},
    }


def test_status_endpoint_reports_server_configuration(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    response = client.get("/api/status")
    assert response.status_code == 200
    assert response.json()["configured"] is False
    assert "provider" in response.json()
    assert "model" in response.json()


def test_check_decision_valid_and_invalid():
    valid = client.post("/api/decisions/check", json=laptop_payload())
    assert valid.status_code == 200
    assert valid.json() == {"ok": True, "ready": True, "problems": []}

    invalid = laptop_payload()
    invalid["values"]["A"]["price"] = 0
    response = client.post("/api/decisions/check", json=invalid)
    assert response.status_code == 200
    assert response.json()["ready"] is False
    assert response.json()["problems"]


def test_scoring_is_blocked_without_approval():
    payload = laptop_payload()
    payload["decision_id"] = "unapproved-api-test"
    response = client.post("/api/decisions/score", json=payload)
    assert response.status_code == 409
    assert "approval_required" in str(response.json()["detail"])


def test_approve_score_and_flip_points_end_to_end():
    payload = laptop_payload()
    approved = client.post("/api/decisions/approve", json=payload)
    assert approved.status_code == 200
    assert approved.json()["approved"] is True

    scored = client.post("/api/decisions/score", json=payload)
    assert scored.status_code == 200
    assert scored.json()["ok"] is True
    assert [(row["option"], row["total"]) for row in scored.json()["ranking"]] == [
        ("A", 75.0),
        ("B", 75.0),
    ]
    assert scored.json()["ties"] == [["A", "B"]]

    flips = client.post("/api/decisions/flip-points", json=payload)
    assert flips.status_code == 200
    assert flips.json()["ok"] is True
    assert isinstance(flips.json()["flip_points"], list)


def test_changed_weights_need_new_approval():
    payload = laptop_payload()
    payload["decision_id"] = "changed-weight-api-test"
    approved = client.post("/api/decisions/approve", json=payload)
    assert approved.status_code == 200

    changed = dict(payload)
    changed["weights"] = {"price": 6, "speed": 4}
    response = client.post("/api/decisions/score", json=changed)
    assert response.status_code == 409


def test_chat_without_server_key_returns_configuration_result(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    response = client.post("/api/chat", json={"message": "Why does A win?"})
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "model_config"


def test_history_starts_empty_for_tmp_directory(monkeypatch, tmp_path):
    import backend.api as api_module

    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    response = client.get("/api/history")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "decisions": []}


def test_save_rejects_path_traversal_decision_id(monkeypatch, tmp_path):
    import backend.api as api_module

    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    payload = laptop_payload()
    payload["decision_id"] = "../escape"
    assert client.post("/api/decisions/approve", json=payload).status_code == 200
    response = client.post("/api/decisions/save", json=payload)
    assert response.status_code == 422


def test_save_and_history_with_valid_decision_id(monkeypatch, tmp_path):
    import backend.api as api_module

    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    payload = laptop_payload()
    payload["decision_id"] = "valid-laptop-1"
    assert client.post("/api/decisions/approve", json=payload).status_code == 200
    saved = client.post("/api/decisions/save", json=payload)
    assert saved.status_code == 200
    assert saved.json()["ok"] is True

    hist = client.get("/api/history")
    assert hist.status_code == 200
    assert len(hist.json()["decisions"]) == 1
    assert hist.json()["decisions"][0]["decision_id"] == "valid-laptop-1"


def test_redact_secrets_masks_env_keys(monkeypatch):
    import backend.api as api_module

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-secret-123")
    assert api_module._redact_secrets("failed with nvapi-secret-123") == "failed with [REDACTED]"


# ---------------------------------------------------------------------------
# In-chat weight approval tests (Task 3.5)
# ---------------------------------------------------------------------------


def _setup_chat_session(monkeypatch, session_id: str, scripted_responses: list, mcp_overrides: dict | None = None):
    import backend.api as api_module
    from backend.harness.agent import AgentHarness
    from backend.harness.model_adapter import ModelResponse, ToolCall

    class _ScriptedAdapter:
        def __init__(self, responses):
            self._responses = list(responses)

        def generate(self, messages, tools=None):
            outcome = self._responses.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    class _FakeMCP:
        async def list_tools(self):
            return [
                {"name": "check_inputs", "description": "check", "parameters": {"type": "object", "properties": {}}},
                {"name": "score_options", "description": "score", "parameters": {"type": "object", "properties": {}}},
                {"name": "find_flip_points", "description": "flip", "parameters": {"type": "object", "properties": {}}},
            ]

        async def call_tool(self, name, arguments):
            if mcp_overrides and name in mcp_overrides:
                val = mcp_overrides[name]
                if isinstance(val, Exception):
                    raise val
                return val
            if name == "check_inputs":
                return {"ok": True, "ready": True, "problems": []}
            if name == "score_options":
                return {
                    "ok": True,
                    "ranking": [
                        {"option": "Atlas", "rank": 1, "total": 90.0, "normalized": {"price": 1.0, "speed": 0.8}},
                        {"option": "Meridian", "rank": 2, "total": 70.0, "normalized": {"price": 0.5, "speed": 0.9}},
                    ],
                    "ties": [],
                }
            return {"ok": True, "flip_points": []}

    api_module._chat_harnesses.pop(session_id, None)
    for aid in [k for k, v in list(api_module._pending_chat_approvals.items()) if v.session_id == session_id]:
        api_module._pending_chat_approvals.pop(aid, None)

    harness = AgentHarness(_ScriptedAdapter(scripted_responses), _FakeMCP())
    api_module._chat_harnesses[session_id] = harness
    return harness


def test_in_chat_approval_end_to_end(monkeypatch):
    from backend.harness.model_adapter import ModelResponse, ToolCall

    args = {
        "options": ["Atlas", "Meridian"],
        "criteria": [
            {"name": "price", "direction": "lower_is_better"},
            {"name": "speed", "direction": "higher_is_better"},
        ],
        "values": {
            "Atlas": {"price": 1000.0, "speed": 80.0},
            "Meridian": {"price": 1400.0, "speed": 90.0},
        },
    }
    scored_args = {**args, "weights": {"price": 6.0, "speed": 4.0}}
    _setup_chat_session(
        monkeypatch,
        "sess-e2e",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="t1", name="check_inputs", arguments=args)]),
            ModelResponse(
                text="Please approve weights: price 6, speed 4.",
                tool_calls=[ToolCall(id="t2", name="score_options", arguments=scored_args)],
            ),
            ModelResponse(text="", tool_calls=[ToolCall(id="t3", name="score_options", arguments=scored_args)]),
            ModelResponse(text="Atlas wins with 90.00 over Meridian (70.00)."),
        ],
    )

    turn1 = client.post("/api/chat", json={"session_id": "sess-e2e", "message": "Compare Atlas and Meridian"})
    assert turn1.status_code == 200
    body1 = turn1.json()
    assert body1["ok"] is True
    assert body1["awaiting_approval"] is True
    req = body1["approval_request"]
    assert req["session_id"] == "sess-e2e"
    assert req["status"] == "pending"
    assert req["weights"] == {"price": 6.0, "speed": 4.0}
    assert req["shares"] == {"price": 60.0, "speed": 40.0}

    # Duplicate/cross-session/unknown checks before approving
    cross = client.post(
        "/api/chat/approve",
        json={"session_id": "other-sess", "approval_id": req["approval_id"], "action": "approve"},
    )
    assert cross.status_code == 403

    # Approve and continue scoring
    approved = client.post(
        "/api/chat/approve",
        json={"session_id": "sess-e2e", "approval_id": req["approval_id"], "action": "approve"},
    )
    assert approved.status_code == 200
    body2 = approved.json()
    assert body2["ok"] is True
    assert body2["status"] == "approved"
    assert "Atlas" in body2["reply"]
    assert body2["awaiting_approval"] is False

    # Duplicate approval must be rejected
    dup = client.post(
        "/api/chat/approve",
        json={"session_id": "sess-e2e", "approval_id": req["approval_id"], "action": "approve"},
    )
    assert dup.status_code == 409


def test_in_chat_rejection_and_revised_proposal(monkeypatch):
    from backend.harness.model_adapter import ModelResponse, ToolCall

    args = {
        "options": ["Atlas", "Meridian"],
        "criteria": [{"name": "price", "direction": "lower_is_better"}],
        "values": {"Atlas": {"price": 1000.0}, "Meridian": {"price": 1400.0}},
    }
    w1 = {**args, "weights": {"price": 5.0}}
    w2 = {**args, "weights": {"price": 8.0}}
    harness = _setup_chat_session(
        monkeypatch,
        "sess-reject",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="t1", name="check_inputs", arguments=args)]),
            ModelResponse(text="Propose price=5", tool_calls=[ToolCall(id="t2", name="score_options", arguments=w1)]),
            ModelResponse(text="Propose price=8", tool_calls=[ToolCall(id="t3", name="score_options", arguments=w2)]),
        ],
    )

    r1 = client.post("/api/chat", json={"session_id": "sess-reject", "message": "Compare"}).json()
    aid1 = r1["approval_request"]["approval_id"]

    rej = client.post(
        "/api/chat/approve",
        json={"session_id": "sess-reject", "approval_id": aid1, "action": "reject"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
    assert harness.decision.approved_weights is None

    # Cannot approve a rejected proposal
    retry_rej = client.post(
        "/api/chat/approve",
        json={"session_id": "sess-reject", "approval_id": aid1, "action": "approve"},
    )
    assert retry_rej.status_code == 409

    # Revised proposal gets a new approval_id
    r2 = client.post("/api/chat", json={"session_id": "sess-reject", "message": "Use price 8"}).json()
    assert r2["awaiting_approval"] is True
    assert r2["approval_request"]["approval_id"] != aid1
    assert r2["approval_request"]["weights"] == {"price": 8.0}


def test_in_chat_approval_validation_stale_and_errors(monkeypatch):
    from backend.harness.model_adapter import ModelResponse, ToolCall

    # Invalid payload / missing session / unknown approval / unknown session
    assert client.post("/api/chat/approve", json={"session_id": "", "approval_id": "x", "action": "approve"}).status_code == 422
    assert client.post("/api/chat/approve", json={"session_id": "s", "approval_id": "x", "action": "bad"}).status_code == 422
    assert client.post("/api/chat/approve", json={"session_id": "s", "approval_id": "missing-id", "action": "approve"}).status_code == 404

    args = {
        "options": ["Atlas", "Meridian"],
        "criteria": [{"name": "price", "direction": "lower_is_better"}],
        "values": {"Atlas": {"price": 1000.0}, "Meridian": {"price": 1400.0}},
    }
    w1 = {**args, "weights": {"price": 5.0}}
    harness = _setup_chat_session(
        monkeypatch,
        "sess-stale",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="t1", name="check_inputs", arguments=args)]),
            ModelResponse(text="Propose price=5", tool_calls=[ToolCall(id="t2", name="score_options", arguments=w1)]),
        ],
    )
    r1 = client.post("/api/chat", json={"session_id": "sess-stale", "message": "Compare"}).json()
    aid = r1["approval_request"]["approval_id"]

    # Mutate criteria/weights -> stale_approval (409)
    harness.decision.proposed_weights = {"price": 9.0}
    stale = client.post("/api/chat/approve", json={"session_id": "sess-stale", "approval_id": aid, "action": "approve"})
    assert stale.status_code == 409


def test_in_chat_approval_model_and_tool_failures_after_approval(monkeypatch):
    from backend.harness.model_adapter import ModelAdapterError, ModelResponse, ToolCall
    from backend.client.mcp_client import MCPToolError

    args = {
        "options": ["Atlas", "Meridian"],
        "criteria": [{"name": "price", "direction": "lower_is_better"}],
        "values": {"Atlas": {"price": 1000.0}, "Meridian": {"price": 1400.0}},
    }
    w1 = {**args, "weights": {"price": 5.0}}
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-SUPER-SECRET")

    _setup_chat_session(
        monkeypatch,
        "sess-modelfail",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="t1", name="check_inputs", arguments=args)]),
            ModelResponse(text="Propose", tool_calls=[ToolCall(id="t2", name="score_options", arguments=w1)]),
            ModelAdapterError("provider failed with nvapi-SUPER-SECRET"),
        ],
    )
    r1 = client.post("/api/chat", json={"session_id": "sess-modelfail", "message": "Compare"}).json()
    res = client.post(
        "/api/chat/approve",
        json={"session_id": "sess-modelfail", "approval_id": r1["approval_request"]["approval_id"], "action": "approve"},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is False
    assert "nvapi-SUPER-SECRET" not in res.json()["error"]["message"]

    _setup_chat_session(
        monkeypatch,
        "sess-toolfail",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="t1", name="check_inputs", arguments=args)]),
            ModelResponse(text="Propose", tool_calls=[ToolCall(id="t2", name="score_options", arguments=w1)]),
            ModelResponse(text="", tool_calls=[ToolCall(id="t3", name="score_options", arguments=w1)]),
            ModelResponse(text="Scoring tool failed; please retry."),
        ],
        mcp_overrides={"score_options": MCPToolError("mcp boom")},
    )
    r2 = client.post("/api/chat", json={"session_id": "sess-toolfail", "message": "Compare"}).json()
    res2 = client.post(
        "/api/chat/approve",
        json={"session_id": "sess-toolfail", "approval_id": r2["approval_request"]["approval_id"], "action": "approve"},
    )
    assert res2.status_code == 200
    assert res2.json()["ok"] is True
    assert res2.json()["tool_results"][0]["ok"] is False


async def test_in_chat_concurrent_approvals_only_execute_once(monkeypatch):
    import asyncio
    import httpx
    import backend.api as api_module
    from backend.harness.model_adapter import ModelResponse, ToolCall

    args = {
        "options": ["Atlas", "Meridian"],
        "criteria": [{"name": "price", "direction": "lower_is_better"}],
        "values": {"Atlas": {"price": 1000.0}, "Meridian": {"price": 1400.0}},
    }
    w1 = {**args, "weights": {"price": 5.0}}
    _setup_chat_session(
        monkeypatch,
        "sess-conc",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="t1", name="check_inputs", arguments=args)]),
            ModelResponse(text="Propose", tool_calls=[ToolCall(id="t2", name="score_options", arguments=w1)]),
            ModelResponse(text="", tool_calls=[ToolCall(id="t3", name="score_options", arguments=w1)]),
            ModelResponse(text="Atlas wins with 100.00."),
        ],
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_module.app), base_url="http://test") as ac:
        r1 = await ac.post("/api/chat", json={"session_id": "sess-conc", "message": "Compare"})
        aid = r1.json()["approval_request"]["approval_id"]
        res_a, res_b = await asyncio.gather(
            ac.post("/api/chat/approve", json={"session_id": "sess-conc", "approval_id": aid, "action": "approve"}),
            ac.post("/api/chat/approve", json={"session_id": "sess-conc", "approval_id": aid, "action": "approve"}),
        )
    statuses = sorted([res_a.status_code, res_b.status_code])
    assert statuses == [200, 409]


# ---------------------------------------------------------------------------
# Phase 0B tests: GET decision, Save Changes/New, Revision Invalidation, Sync
# ---------------------------------------------------------------------------


def test_get_decision_valid_missing_invalid_corrupt_and_legacy(monkeypatch, tmp_path):
    import json
    import backend.api as api_module

    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    payload = laptop_payload()
    payload["decision_id"] = "get-valid-1"
    assert client.post("/api/decisions/approve", json=payload).status_code == 200
    saved = client.post("/api/decisions/save", json=payload)
    assert saved.status_code == 200

    res = client.get("/api/decisions/get-valid-1")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["decision_id"] == "get-valid-1"
    assert body["saved_at"] is not None
    assert body["created_at"] == saved.json()["created_at"]
    assert body["revision"] == saved.json()["revision"]
    assert body["historical_result"]["ranking"]

    # Missing
    assert client.get("/api/decisions/does-not-exist").status_code == 404
    # Invalid / path traversal
    assert client.get("/api/decisions/bad.id!").status_code == 422

    # Corrupted JSON (must not leak full filesystem path)
    corrupt_file = tmp_path / "corrupt-1.json"
    corrupt_file.write_text("{not valid json", encoding="utf-8")
    corrupt = client.get("/api/decisions/corrupt-1")
    assert corrupt.status_code == 422
    assert str(tmp_path) not in str(corrupt.json())

    # Legacy record missing created_at / updated_at / revision / description
    legacy_file = tmp_path / "legacy-1.json"
    legacy_env = {
        "schema_version": 1,
        "saved_at": "2026-01-01T00:00:00Z",
        "decision": {
            "title": "Legacy Choice",
            "status": "completed",
            "decision": {
                "options": ["X", "Y"],
                "criteria": [{"name": "c", "direction": "higher_is_better"}],
                "values": {"X": {"c": 10}, "Y": {"c": 5}},
                "weights": {"c": 5},
            },
        },
    }
    legacy_file.write_text(json.dumps(legacy_env), encoding="utf-8")
    legacy_res = client.get("/api/decisions/legacy-1")
    assert legacy_res.status_code == 200
    assert legacy_res.json()["title"] == "Legacy Choice"
    assert legacy_res.json()["created_at"] == "2026-01-01T00:00:00Z"
    assert legacy_res.json()["revision"]
    assert legacy_res.json()["historical_result"] is None


def test_save_changes_preserves_created_at_and_detects_revision_conflict(monkeypatch, tmp_path):
    import backend.api as api_module

    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    payload = laptop_payload()
    payload["decision_id"] = "edit-me-1"
    app1 = client.post("/api/decisions/approve", json=payload)
    assert app1.status_code == 200
    s1 = client.post("/api/decisions/save", json=payload).json()
    created_at = s1["created_at"]
    rev1 = s1["revision"]

    # Stale expected_revision must be rejected with 409
    stale = {**payload, "expected_revision": "stale-rev-0000"}
    assert client.post("/api/decisions/save", json=stale).status_code == 409

    # Edit value -> must re-approve -> save with expected_revision=rev1
    edited = {
        **payload,
        "values": {"A": {"price": 8, "speed": 5}, "B": {"price": 20, "speed": 10}},
        "expected_revision": rev1,
    }
    assert client.post("/api/decisions/score", json=edited).status_code == 409
    assert client.post("/api/decisions/approve", json=edited).status_code == 200
    s2 = client.post("/api/decisions/save", json=edited)
    assert s2.status_code == 200
    assert s2.json()["created_at"] == created_at
    assert s2.json()["revision"] != rev1


def test_save_as_new_preserves_original_and_isolates_approval(monkeypatch, tmp_path):
    import backend.api as api_module

    monkeypatch.setattr(api_module, "_HISTORY_DIR", tmp_path)
    payload = laptop_payload()
    payload["decision_id"] = "orig-1"
    assert client.post("/api/decisions/approve", json=payload).status_code == 200
    orig = client.post("/api/decisions/save", json=payload).json()

    copied = client.post("/api/decisions/save-as-new", json=payload)
    assert copied.status_code == 200
    new_id = copied.json()["decision_id"]
    assert new_id != "orig-1"
    assert (tmp_path / "orig-1.json").exists()
    assert (tmp_path / f"{new_id}.json").exists()
    assert new_id not in api_module._approved_weights
    assert orig["revision"] == copied.json()["revision"]


def test_invalidation_rules_cosmetic_vs_scoring_changes():
    payload = laptop_payload()
    payload["decision_id"] = "inv-1"
    assert client.post("/api/decisions/approve", json=payload).status_code == 200

    # Cosmetic title change must NOT invalidate approval
    cosmetic = {**payload, "title": "Renamed Decision Title", "description": "Updated notes"}
    assert client.post("/api/decisions/score", json=cosmetic).status_code == 200

    # Criterion direction change MUST invalidate approval
    dir_changed = {
        **payload,
        "criteria": [
            {"name": "price", "direction": "higher_is_better"},
            {"name": "speed", "direction": "higher_is_better"},
        ],
    }
    assert client.post("/api/decisions/score", json=dir_changed).status_code == 409

    # Evaluation value change MUST invalidate approval
    val_changed = {
        **payload,
        "values": {"A": {"price": 12, "speed": 5}, "B": {"price": 20, "speed": 10}},
    }
    assert client.post("/api/decisions/score", json=val_changed).status_code == 409


def test_chat_context_sync_and_decision_proposal(monkeypatch):
    from backend.harness.model_adapter import ModelResponse, ToolCall

    args = {
        "options": ["React", "Angular", "Vue"],
        "criteria": [
            {"name": "Speed", "direction": "higher_is_better"},
            {"name": "Learning", "direction": "lower_is_better"},
        ],
        "values": {
            "React": {"Speed": 9.0, "Learning": 5.0},
            "Angular": {"Speed": 7.0, "Learning": 8.0},
            "Vue": {"Speed": 8.0, "Learning": 4.0},
        },
    }
    scored_args = {**args, "weights": {"Speed": 6.0, "Learning": 4.0}}
    harness = _setup_chat_session(
        monkeypatch,
        "sess-sync",
        [
            ModelResponse(text="", tool_calls=[ToolCall(id="c1", name="check_inputs", arguments=args)]),
            ModelResponse(text="Proposed weights.", tool_calls=[ToolCall(id="c2", name="score_options", arguments=scored_args)]),
        ],
    )
    res = client.post(
        "/api/chat",
        json={
            "session_id": "sess-sync",
            "message": "Compare frameworks",
            "decision_context": {
                "decision_id": "fw-1",
                "title": "Frontend Framework",
                "revision": "rev-abc",
                "options": ["React", "Angular", "Vue"],
                "criteria": args["criteria"],
                "values": args["values"],
                "weights": {},
            },
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    prop = body["decision_proposal"]
    assert prop is not None
    assert prop["options"] == ["React", "Angular", "Vue"]
    assert prop["suggested_weights"] == {"Speed": 6.0, "Learning": 4.0}
    assert prop["source_revision"] == "rev-abc"
    # Transient context note must NOT remain in visible conversation history
    assert all("WORKSPACE_STATE_DATA" not in (m.content or "") for m in harness.context.messages)
