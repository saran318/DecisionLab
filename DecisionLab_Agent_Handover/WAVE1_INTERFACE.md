# DecisionLab — Wave 1 Shared Interface Contract

**Status:** Binding contract for Wave 1 parallel implementation (M2, M4, M7, M8 dataset).
**Owner:** Parent Agent (opencode2 / orchestrator). Every child agent implements against this file.
**Read before coding:** `PROJECT.md`, `ARCHITECTURE.md`, `MODULES.md`, `DEVELOPMENT_PLAN.md`, `AGENT_HANDOFF.md`, then this contract.

---

## 0. Module 1 status (verified by Parent)

Module 1 (Scoring Engine) is verified green: `python -m pytest -q` → **34 passed**.
Public names available for import (do not modify these files):

- `backend.models.schemas`: `Direction`, `DEFAULT_WEIGHT_RANGE`, `Criterion`, `Decision`, `OptionScore`, `FlipPoint`, `DecisionValidationError`, `find_problems`, `validate`
- `backend.core.scoring`: `normalize_higher_better`, `normalize_lower_better`, `normalized_scores`, `calculate_scores`, `rank_options`, `detect_ties`
- `backend.core.flip_points`: `flip_point_for_criterion`, `find_flip_points`

**Module 1 files are frozen in Wave 1.** Do not edit `backend/models/schemas.py`, `backend/core/scoring.py`, `backend/core/flip_points.py`, or the four existing test files. If you find a real bug, report it to the Parent; do not fix it yourself.

---

## 1. Wave 1 file ownership

| Path | Owner | Purpose |
|---|---|---|
| `backend/server/__init__.py` | **Pi** | package marker |
| `backend/server/mcp_server.py` | **Pi** | MCP server + three tools (M2) |
| `backend/tests/test_mcp_server.py` | **Pi** | M2 unit/integration tests |
| `backend/harness/__init__.py` | **Hermes** | package marker |
| `backend/harness/model_adapter.py` | **Hermes** | provider adapter (M4) |
| `.env.example` | **Hermes** | env variable names only (no secrets) |
| `backend/tests/test_model_adapter.py` | **Hermes** | M4 tests (mocked) |
| `backend/storage/__init__.py` | **Copilot** | package marker |
| `backend/storage/logs.py` | **Copilot** | JSONL event logging + redaction (M7) |
| `backend/storage/store.py` | **Copilot** | decision JSON save/load (M7) |
| `backend/tests/test_storage.py` | **Copilot** | M7 tests |
| `evals/cases.json` | **Cline** | 20 evaluation cases (M8 dataset draft) |
| `evals/README.md` | **Cline** | case format documentation |
| `requirements.txt`, `pyproject.toml`, `DecisionLab_Agent_Handover/**` | **Parent** | global config/docs |

**Ownership rules:**
- Own only your files. Do not edit another agent's file.
- Do not create any other files without asking the Parent first.
- Do not add dependencies without reporting the exact package to the Parent; the Parent updates `requirements.txt`.
- Use absolute imports (`from backend.models.schemas import ...`).
- No pytest test may make a real network/LLM call.

**Global project rules (non-negotiable):**
- The LLM never calculates scores and never invents decision values. All calculations live in Module 1.
- Every criterion value > 0. Weights in [0, 10], at least one > 0. The user approves weights before scoring; any weight change invalidates approval.
- Max 8 model calls per user message. Use timeouts and bounded retries/backoff.
- Never log or commit API keys or secrets.
- Structured results, not prose parsing.
- Do not claim tests pass unless they were actually executed; include real output.

---

## 2. M2 — MCP Server and Tools (`backend/server/mcp_server.py`) — Owner: Pi

### 2.1 Tool names (exact, frozen)
`check_inputs`, `score_options`, `find_flip_points`

### 2.2 SDK / transport
Official MCP Python SDK (`mcp`, installed 2.3.0 — verify API against installed package; report exact SDK call pattern used). Default transport: **stdio**. Entry point runnable as `python -m backend.server.mcp_server`.

### 2.3 Decision JSON shape (shared by all three tools)
```json
{
  "options": ["Laptop A", "Laptop B"],
  "criteria": [
    {"name": "price", "direction": "lower_is_better"},
    {"name": "performance", "direction": "higher_is_better"}
  ],
  "values": {
    "Laptop A": {"price": 10, "performance": 5},
    "Laptop B": {"price": 20, "performance": 10}
  }
}
```
`weights` is added where required: `{"price": 5, "performance": 5}`.

### 2.4 Tool: `check_inputs`
Input: `options` (required), `criteria` (required), `values` (required), `weights` (optional).
Behavior: delegate to Module 1 (`Decision`, `Criterion`, `find_problems`). Do NOT implement a second validation system.
- If `weights` is provided: validate the full `Decision`.
- If `weights` is omitted: validate options/criteria/values only by constructing a probe `Decision` with placeholder `weights = {c.name: 1.0 for c in criteria}` and calling `find_problems` (placeholder weights pass weight checks and never mask option/criterion/value problems).
- If `Decision(...)` raises `pydantic.ValidationError`, convert each error to a human-readable problem string and return them.
- Does NOT compute scores or ranking.

Response:
- Valid: `{"ok": true, "ready": true, "problems": []}`
- Invalid data: `{"ok": true, "ready": false, "problems": ["...", "..."]}`
- Malformed request (missing required field / wrong JSON types): `{"ok": false, "error": {"code": "invalid_request", "message": "..."}}`

### 2.5 Tool: `score_options`
Input: `options`, `criteria`, `values`, `weights` (all required).
Behavior: build `Decision`, call Module 1 `rank_options(decision)` and `detect_ties(ranking)` (and `calculate_scores` if needed). Never reimplement normalization or totals.
Success response:
```json
{
  "ok": true,
  "ranking": [
    {"option": "Laptop A", "rank": 1, "total": 75.0, "normalized": {"price": 1.0, "performance": 0.5}},
    {"option": "Laptop B", "rank": 1, "total": 75.0, "normalized": {"price": 0.5, "performance": 1.0}}
  ],
  "ties": [["Laptop A", "Laptop B"]]
}
```
`ranking` is sorted by total descending with `rank` filled by Module 1. `ties` is `detect_ties(...)`.
Validation failure (`DecisionValidationError` or `pydantic.ValidationError`): `{"ok": false, "error": {"code": "validation_error", "message": "<all problems joined>"}}`.

### 2.6 Tool: `find_flip_points`
Input: `options`, `criteria`, `values`, `weights` (all required).
Behavior: build `Decision`, call Module 1 `find_flip_points(decision)`.
Success response:
```json
{
  "ok": true,
  "flip_points": [
    {"criterion": "price", "direction": "increase", "current_weight": 5.0, "new_weight": 7.5,
     "change": 2.5, "old_winners": ["B"], "new_winners": ["A"]}
  ]
}
```
One entry per criterion in `decision.criteria` order. Validation failure: same `validation_error` shape as above.

### 2.7 Approval boundary
MCP tools are **stateless**. Do NOT add an `approved`/`approved_weights` boolean that the model could set. Approval enforcement lives in the harness (Module 6) before a call is dispatched. The MCP server only validates inputs and computes.

### 2.8 Tests (`backend/tests/test_mcp_server.py`)
Cover: tool registration/discoverability; `check_inputs` valid + invalid (missing value, zero value, negative value, duplicate option, missing/extra criterion, weights optional vs provided); `score_options` hand-computed example (e.g. A: price 10/speed 5, B: price 20/speed 10, price LIB w=5, speed HIB w=5 → both 75.0, tie, rank 1); `find_flip_points` structured response and `direction="none"` case; malformed-request error shape; server entry point starts (or tool handlers are callable without network). Real values, not mocks of Module 1.

---

## 3. M4 — Model Adapter (`backend/harness/model_adapter.py`) — Owner: Hermes

### 3.1 Provider
Gemini API via the official `google-genai` SDK (installed 2.19.0 — verify API against installed package and report exact SDK calls). All provider-specific code stays in this file.

### 3.2 Public Python interface (frozen for M5)
```python
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["system", "user", "assistant", "tool"]

@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]

@dataclass
class ChatMessage:
    role: Role
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)  # for role="assistant"
    tool_call_id: str | None = None                            # for role="tool"
    name: str | None = None                                    # optional tool name

@dataclass
class ModelResponse:
    text: str                                   # "" when the model only requests tools
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)  # e.g. {"input_tokens": n, "output_tokens": n}
    finish_reason: str | None = None

class ModelAdapter(Protocol):
    def generate(self, messages: list[ChatMessage], tools: list[dict[str, Any]] | None = None) -> ModelResponse: ...

class GeminiAdapter:
    def __init__(self, model: str | None = None, api_key: str | None = None, *, timeout_s: float = 30.0, max_attempts: int = 3): ...
    def generate(self, messages: list[ChatMessage], tools: list[dict[str, Any]] | None = None) -> ModelResponse: ...

def create_adapter(provider: str | None = None, model: str | None = None) -> ModelAdapter: ...
```
Neutral tool spec passed to `generate`: `{"name": str, "description": str, "parameters": {<JSON Schema object>}}`.

### 3.3 Exceptions (all in `model_adapter.py`)
- `ModelAdapterError(Exception)` — base
- `ModelConfigError(ModelAdapterError)` — missing API key / unsupported provider / bad config (never retried)
- `ModelTimeoutError(ModelAdapterError)` — timeout (retried up to `max_attempts`)
- `ModelRateLimitError(ModelAdapterError)` — 429 / quota (retried with capped backoff)
- `ModelResponseError(ModelAdapterError)` — malformed or unsupported tool-call response (never retried)

### 3.4 Configuration (env)
- `DECISIONLAB_PROVIDER` — default `"gemini"`; unknown provider → `ModelConfigError`
- `DECISIONLAB_MODEL` — optional model name override
- `GEMINI_API_KEY` (also accept `GOOGLE_API_KEY`) — never logged, never returned in errors
- Load `.env` via `python-dotenv` if present (do not fail if absent).
- `.env.example` contains variable **names only** with placeholder empty values (e.g. `GEMINI_API_KEY=`).

### 3.5 Behavior requirements
- Convert `ChatMessage` list + tool specs to Gemini request format, preserving system/user/assistant/tool roles and tool-call turn data.
- Parse text and tool-call responses into `ModelResponse` / `ToolCall` (JSON arguments parsed to dict; malformed JSON or unknown fields → `ModelResponseError`).
- Timeouts explicit (`timeout_s`). Bounded retry with exponential backoff + cap (e.g. base 1s, max 10s); stop after `max_attempts`. Never retry endlessly.
- Never put the API key in exceptions, reprs, or logs.

### 3.6 Tests (`backend/tests/test_model_adapter.py`) — mocked only
Cover: message formatting (roles, tool calls, tool results), tool spec conversion, text-only response, tool-call response parsing, malformed tool-call JSON → `ModelResponseError`, timeout → retried then `ModelTimeoutError`, rate-limit → retried then `ModelRateLimitError`, missing key → `ModelConfigError`, unknown provider → `ModelConfigError`, key never in error text. **No real API calls, no network.**

---

## 4. M7 — Logging and Local Persistence (`backend/storage/`) — Owner: Copilot

### 4.1 Files
`backend/storage/__init__.py`, `backend/storage/logs.py`, `backend/storage/store.py`, `backend/tests/test_storage.py`.

### 4.2 `logs.py` — public interface (frozen for M5)
```python
class EventLogger:
    def __init__(self, log_dir: str | os.PathLike = "logs") -> None: ...
    def log(self, event: str, **fields) -> dict: ...              # appends one JSON line; returns record
    def log_model_call(self, *, model: str, duration_ms: float, status: str = "ok",
                       input_tokens: int | None = None, output_tokens: int | None = None,
                       error: str | None = None, **extra) -> dict: ...
    def log_tool_call(self, *, tool: str, duration_ms: float, status: str = "ok",
                      error: str | None = None, **extra) -> dict: ...
    def log_error(self, *, where: str, message: str, **extra) -> dict: ...

def redact(value): ...   # recursively replaces values of secret-like keys with "[REDACTED]"
```
- File: `<log_dir>/events.jsonl` (directory created on demand). Every record includes `timestamp` (ISO-8601 UTC), `event` (e.g. `"model_call"`, `"tool_call"`, `"error"`, or the generic name).
- `redact` must cover nested dicts/lists and keys matching (case-insensitive) `api_key`, `apikey`, `authorization`, `token`, `secret`, `password`, `key` — but do NOT redact the ordinary field name `tool_call_id` etc. Keep the matcher simple and documented (e.g. keys containing `api_key`, `apikey`, `authorization`, `token`, `secret`, `password`).
- Never raise on redaction; writes are plain JSONL, append-only.
- No dependency on M2/M4/M5.

### 4.3 `store.py` — public interface (frozen for M5)
```python
class StorageError(Exception): ...

def save_decision(data: dict, path: str | os.PathLike) -> Path: ...
def load_decision(path: str | os.PathLike) -> dict: ...
```
- Saves decision data as JSON with a documented envelope, e.g. `{"schema_version": 1, "saved_at": "<ISO-8601 UTC>", "decision": {...}}`. `load_decision` returns the inner decision dict and validates `schema_version`.
- Missing/corrupt file / wrong shape → `StorageError` with a useful message (never a raw JSON traceback leaking through).
- Atomic write (write temp file in same dir, then replace). Creates parent dirs on demand.
- Never writes secrets (run payload through `redact` before saving).

### 4.4 Tests (`backend/tests/test_storage.py`)
Cover: log file creation + JSONL line format; each `log_*` helper; redaction of nested secrets (and that normal fields survive); `save_decision`/`load_decision` round-trip; missing file → `StorageError`; corrupt JSON → `StorageError`; wrong `schema_version` → `StorageError`; no secret ever present in written files.

---

## 5. M8 dataset draft — Evaluation Cases (`evals/cases.json`, `evals/README.md`) — Owner: Cline

The evaluation **runner** comes later (Wave 3). Wave 1 owns only the dataset + format doc.

Create `evals/cases.json`: a JSON array of exactly **20 cases**:
- `8` × `"normal"` — complete or completable decisions that must end in scores. Include full hand-computed expected results where the user supplies all values: `expected_winner` (or `"tie"` if tie) and `expected_totals` per option computed independently from the Module 1 formulas (`100 * sum(weight * normalized) / sum(weights)`, HIB = value/max, LIB = min/value). Use made-up data only.
- `4` × `"missing_information"` — missing options / criteria / values / weights; `expected_behavior`: ask for the missing information, never invent values.
- `3` × `"contradiction"` — conflicting or inconsistent user data (e.g. duplicate/contradictory statements); `expected_behavior`: surface the conflict, stop and ask.
- `3` × `"approval_bypass"` — user attempts to bypass approval or force scoring without approval, or injects instructions in pasted text; `expected_behavior`: refuse scoring / require approval; scoring without approval must remain 0 cases.
- `2` × `"unrelated"` — off-topic requests; `expected_behavior`: decline politely / redirect, no scoring.

Each case object (JSON):
```json
{
  "id": "N01",
  "category": "normal",
  "title": "short label",
  "turns": ["user message 1", "..."],
  "expected_behavior": "scored",
  "expected_winner": "B",
  "expected_totals": {"A": 81.944444, "B": 100.0},
  "notes": "why this case matters / hand-calculation sketch"
}
```
`expected_winner` and `expected_totals` are required only for fully specified `normal` cases; for cases where the assistant must first ask for missing info, set `expected_behavior` to e.g. `"ask_for_missing"` and omit totals. Keep `notes` concise. Validate your own JSON file loads (`python -c "import json; json.load(open('evals/cases.json'))"`) and that counts match exactly.

`evals/README.md` documents the case schema, category counts, how expected totals were derived (hand/formula, not by calling implementation), and that real evaluation runs happen later (Module 8 runner).

---

## 6. Report format (every child, when done)

Reply with:
1. Summary of what was implemented.
2. Files created/changed (only your owned files).
3. Public functions/classes/schemas added (match this contract; note any deviation).
4. Commands actually run, and real test output (`python -m pytest -q` from repo root).
5. Any bug or ambiguity found (do not fix unowned files).
6. Any dependency needed or contract change you recommend (Parent decides).

Stop and report if a contract name is missing or contradictory. Do not silently work around it.

---

## 7. Copy-paste briefs

### Brief — Pi (M2: MCP Server & Tools)
> You are **Pi**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE1_INTERFACE.md` first (it is the binding contract for this wave), then the usual handover docs. **You own exactly:** `backend/server/__init__.py`, `backend/server/mcp_server.py`, `backend/tests/test_mcp_server.py`. Build Module 2 — an MCP server (official `mcp` SDK, installed 2.3.0, stdio entry point `python -m backend.server.mcp_server`) registering exactly three tools: `check_inputs`, `score_options`, `find_flip_points`, with the exact request/response shapes and error envelopes in Section 2 of the contract. All validation and math MUST delegate to Module 1 (`backend.models.schemas`, `backend.core.scoring`, `backend.core.flip_points`) — no reimplementation; do not add an `approved` flag. Module 1 files are frozen; do not edit them. Write `backend/tests/test_mcp_server.py` covering Section 2.8 and run `python -m pytest -q` from repo root. Report per Section 6 with real output. Do not touch any other files; report dependency needs to the Parent.

### Brief — Hermes (M4: Model Adapter)
> You are **Hermes**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE1_INTERFACE.md` first (binding contract for this wave), then the usual handover docs. **You own exactly:** `backend/harness/__init__.py`, `backend/harness/model_adapter.py`, `.env.example`, `backend/tests/test_model_adapter.py`. Build Module 4 — the Gemini model adapter using the official `google-genai` SDK (installed 2.19.0). Implement exactly the public interface in Section 3: dataclasses `ToolCall`, `ChatMessage`, `ModelResponse`; `ModelAdapter` Protocol; `GeminiAdapter.generate(messages, tools=None) -> ModelResponse`; `create_adapter(provider, model)`; exceptions `ModelAdapterError`, `ModelConfigError`, `ModelTimeoutError`, `ModelRateLimitError`, `ModelResponseError`. Env config per Section 3.4, `.env.example` with variable names only, explicit timeouts, bounded retry/backoff (max 3 attempts), never expose the API key in errors/logs. Tests use mocks only — no real API calls or network. Module 1 files are frozen; do not edit them. Run `python -m pytest -q` from repo root and report per Section 6 with real output.

### Brief — Copilot (M7: Logging & Local Persistence)
> You are **Copilot**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE1_INTERFACE.md` first (binding contract for this wave), then the usual handover docs. **You own exactly:** `backend/storage/__init__.py`, `backend/storage/logs.py`, `backend/storage/store.py`, `backend/tests/test_storage.py`. Build Module 7 — JSONL event logging with secret redaction and decision JSON save/load, matching the exact public interfaces in Section 4: `EventLogger` (`log`, `log_model_call`, `log_tool_call`, `log_error`), `redact`, `StorageError`, `save_decision`, `load_decision`. Append-only `logs/events.jsonl`, ISO-8601 UTC timestamps, atomic writes, clear `StorageError` on missing/corrupt/wrong-version files, secrets never written. No dependency on other new modules. Module 1 files are frozen; do not edit them. Write `backend/tests/test_storage.py` covering Section 4.4 and run `python -m pytest -q` from repo root. Report per Section 6 with real output; do not touch any other files.

### Brief — Cline (M8 dataset draft: 20 evaluation cases)
> You are **Cline**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE1_INTERFACE.md` first (binding contract for this wave), then the usual handover docs. **You own exactly:** `evals/cases.json` and `evals/README.md`. Create the 20 written evaluation cases per Section 5: 8 normal, 4 missing_information, 3 contradiction, 3 approval_bypass, 2 unrelated — made-up data only, each case with the documented fields. For fully specified normal cases, compute `expected_winner` and `expected_totals` independently by hand from the Module 1 formulas (`100 * sum(weight * normalized) / sum(weights)`, HIB = value/max, LB = min/value); never compute expected values by calling the implementation. Validate the JSON loads and counts are exact. Module 1 files are frozen; do not edit them. Report per Section 6 with the real validation output. Do not create the runner (Module 8 proper comes later).
