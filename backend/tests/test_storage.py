import json

import pytest

from backend.storage.logs import EventLogger, redact
from backend.storage.store import StorageError, load_decision, save_decision


def read_jsonl(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_log_file_creation_and_jsonl_line_format(tmp_path):
    logger = EventLogger(tmp_path / "nested" / "logs")
    record = logger.log("custom", detail="created")

    assert record["event"] == "custom"
    assert record["detail"] == "created"
    assert "timestamp" in record
    assert record["timestamp"].endswith("Z")

    records = read_jsonl(tmp_path / "nested" / "logs" / "events.jsonl")
    assert records == [record]


def test_log_model_call_helper(tmp_path):
    record = EventLogger(tmp_path).log_model_call(
        model="gemini-test",
        duration_ms=12.5,
        input_tokens=100,
        output_tokens=40,
        extra_field="kept",
    )
    assert record["event"] == "model_call"
    assert record["model"] == "gemini-test"
    assert record["duration_ms"] == 12.5
    assert record["status"] == "ok"
    assert record["input_tokens"] == 100
    assert record["output_tokens"] == 40
    assert record["extra_field"] == "kept"


def test_log_tool_call_helper(tmp_path):
    record = EventLogger(tmp_path).log_tool_call(
        tool="score_options",
        duration_ms=3,
        status="error",
        error="invalid",
    )
    assert record["event"] == "tool_call"
    assert record["tool"] == "score_options"
    assert record["duration_ms"] == 3
    assert record["status"] == "error"
    assert record["error"] == "invalid"


def test_log_error_helper(tmp_path):
    record = EventLogger(tmp_path).log_error(
        where="model",
        message="timeout",
        attempts=3,
    )
    assert record["event"] == "error"
    assert record["where"] == "model"
    assert record["message"] == "timeout"
    assert record["attempts"] == 3


def test_redact_handles_nested_dicts_lists_and_normal_fields():
    value = {
        "api_key": "abc",
        "nested": [
            {"Authorization": "Bearer secret"},
            {"access_token": "def"},
            {"password": "ghi"},
            {"tool_call_id": "call-123"},
        ],
        "client_secret": "jkl",
        "ordinary": "visible",
    }
    result = redact(value)

    assert result["api_key"] == "[REDACTED]"
    assert result["nested"][0]["Authorization"] == "[REDACTED]"
    assert result["nested"][1]["access_token"] == "[REDACTED]"
    assert result["nested"][2]["password"] == "[REDACTED]"
    assert result["nested"][3]["tool_call_id"] == "call-123"
    assert result["client_secret"] == "[REDACTED]"
    assert result["ordinary"] == "visible"


def test_save_and_load_decision_round_trip(tmp_path):
    path = tmp_path / "saved" / "decision.json"
    data = {
        "options": ["A", "B"],
        "criteria": [{"name": "price", "direction": "lower_is_better"}],
        "values": {"A": {"price": 10}, "B": {"price": 20}},
        "weights": {"price": 5},
    }
    saved_path = save_decision(data, path)

    assert saved_path == path
    assert load_decision(path) == data

    envelope = json.loads(path.read_text(encoding="utf-8"))
    assert envelope["schema_version"] == 1
    assert envelope["saved_at"].endswith("Z")
    assert envelope["decision"] == data


def test_save_decision_redacts_nested_secrets(tmp_path):
    path = tmp_path / "decision.json"
    save_decision(
        {
            "options": ["A"],
            "credentials": {"api_key": "do-not-write"},
            "note": "safe",
        },
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "do-not-write" not in text
    assert "[REDACTED]" in text
    assert load_decision(path)["note"] == "safe"


def test_log_output_contains_no_secrets(tmp_path):
    logger = EventLogger(tmp_path)
    logger.log(
        "model_call",
        model="gemini",
        api_key="top-secret",
        payload={"password": "bottom-secret", "tool_call_id": "call-1"},
    )
    text = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert "top-secret" not in text
    assert "bottom-secret" not in text
    assert "[REDACTED]" in text
    assert "call-1" in text


def test_missing_file_raises_storage_error(tmp_path):
    with pytest.raises(StorageError, match="not found"):
        load_decision(tmp_path / "missing.json")


def test_corrupt_json_raises_storage_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not valid", encoding="utf-8")
    with pytest.raises(StorageError, match="corrupt JSON"):
        load_decision(path)


@pytest.mark.parametrize(
    "envelope",
    [
        {"schema_version": 2, "saved_at": "2026-01-01T00:00:00Z", "decision": {}},
        {"schema_version": "1", "saved_at": "2026-01-01T00:00:00Z", "decision": {}},
        {"schema_version": 1, "saved_at": "2026-01-01T00:00:00Z", "decision": []},
        {"schema_version": 1, "saved_at": "2026-01-01T00:00:00Z"},
        [],
    ],
)
def test_wrong_schema_or_shape_raises_storage_error(tmp_path, envelope):
    path = tmp_path / "wrong.json"
    path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(StorageError):
        load_decision(path)
