# DecisionLab — Wave 2 Shared Interface Contract

**Status:** Binding contract for Wave 2 parallel implementation (M3, M5, M6, M9).
**Owner:** Parent Agent (opencode2). Every child agent implements against this file.
**Read before coding:** `PROJECT.md`, `ARCHITECTURE.md`, `MODULES.md`, `DEVELOPMENT_PLAN.md`, `AGENT_HANDOFF.md`, `WAVE1_INTERFACE.md`, then this contract.

---

## 0. Baseline assumed by Wave 2 (do not edit these files)

Wave 1 delivers (interfaces frozen — code must match):

- **Module 2 (MCP server)** — `backend/server/mcp_server.py`: tools `check_inputs`, `score_options`, `find_flip_points`, return shapes in `WAVE1_INTERFACE.md` §2.
- **Module 4 (model adapter)** — `backend/harness/model_adapter.py`:
  `ToolCall(id, name, arguments)`, `ChatMessage(role, content, tool_calls, tool_call_id, name)`,
  `ModelResponse(text, tool_calls, model, usage, finish_reason)`, `ModelAdapter` Protocol with
  `generate(messages, tools=None) -> ModelResponse`, `GeminiAdapter`, `create_adapter(provider=None, model=None)`,
  exceptions `ModelAdapterError`, `ModelConfigError`, `ModelTimeoutError`, `ModelRateLimitError`, `ModelResponseError`.
- **Module 7 (logging/storage)** — `backend/storage/logs.py`: `EventLogger(log_dir="logs")` with
  `log`, `log_model_call`, `log_tool_call`, `log_error`, `redact`; `backend/storage/store.py`: `StorageError`,
  `save_decision`, `load_decision`.
- **Module 1** — `backend/models/schemas.py`, `backend/core/scoring.py`, `backend/core/flip_points.py` (frozen).

If a Wave 1 file is missing or contradicts this contract: **stop and report to Parent**, do not edit it.
Known fallback: if `backend/harness/model_adapter.py` was not delivered in time, the Parent will tell you the replacement.

**Module 1 and Wave 1 files are frozen in Wave 2.** Do not edit them. Report bugs to Parent.

---

## 1. Wave 2 file ownership

| Path | Owner | Purpose |
|---|---|---|
| `backend/client/__init__.py` | **Cline** | package marker |
| `backend/client/mcp_client.py` | **Cline** | M3 MCP client |
| `backend/tests/test_mcp_client.py` | **Cline** | M3 tests |
| `backend/harness/context.py` | **Pi** | M5 structured state + conversation context |
| `backend/harness/agent.py` | **Pi** | M5 agent harness loop |
| `backend/tests/test_harness.py` | **Pi** | M5 tests |
| `backend/harness/rules.py` | **Copilot** | M6 approval, policy, verification |
| `backend/tests/test_rules.py` | **Copilot** | M6 tests |
| `backend/cli.py` | **Hermes** | M9 command-line interface |
| `backend/tests/test_cli.py` | **Hermes** | M9 tests |
| `requirements.txt`, `pyproject.toml`, `DecisionLab_Agent_Handover/**` | **Parent** | global config/docs |

Same ownership rules as Wave 1: own only your files, no extra files, no new dependencies without Parent approval,
no network/LLM calls in tests, absolute imports, report files changed + real pytest output.

---

## 2. M3 — MCP Client (`backend/client/mcp_client.py`) — Owner: Cline

Use the official MCP Python SDK (`mcp`, installed 2.3.0 — verify the installed client API and report the pattern used).

### 2.1 Public interface (frozen)

```python
from __future__ import annotations
from typing import Any

class MCPClientError(Exception):
    """Base error for MCP client failures."""

class MCPConnectionError(MCPClientError):
    """Could not start/connect to the MCP server, or the connection dropped."""

class MCPTimeoutError(MCPClientError):
    """A tool call or connection attempt exceeded its timeout."""

class MCPToolError(MCPClientError):
    """Protocol-level tool error or unreadable tool result."""

class MCPClient:
    def __init__(self, server_command: list[str] | None = None, *,
                 env: dict[str, str] | None = None, timeout_s: float = 30.0) -> None: ...
    async def connect(self) -> None: ...
    async def close(self) -> None: ...
    async def list_tools(self) -> list[dict[str, Any]]: ...
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...
    async def __aenter__(self) -> "MCPClient": ...
    async def __aexit__(self, *exc_info) -> None: ...
```

### 2.2 Behavior
- Default `server_command` = `[sys.executable, "-m", "backend.server.mcp_server"]`; start it with working directory = repository root (`Path(__file__).resolve().parents[2]`).
- Lifecycle: `connect()` opens the stdio session and initializes it; raises `MCPConnectionError` if the server cannot start/initialize. `close()` is idempotent and safe to call after a failed connect. `__aenter__`/`__aexit__` call connect/close.
- `list_tools() -> list[dict]`: neutral tool specs, one per MCP tool:
  `{"name": str, "description": str, "parameters": <input schema dict>}`. Raises `MCPConnectionError` if not connected / connection lost.
- `call_tool(name, arguments) -> dict`:
  - Sends the MCP tool call with the structured arguments. Enforces `timeout_s` per call (`MCPTimeoutError` on expiry).
  - Returns the tool's **structured dict result as-is** (including `{"ok": false, "error": {...}}` envelopes — those are normal results, not exceptions).
  - Prefer `structuredContent` when the SDK provides a dict; otherwise parse JSON from the first text content item. Unparseable result or MCP protocol `isError=True` → `MCPToolError` with a clear message.
  - Connection drop / not connected → `MCPConnectionError`.
- Keep the client generic: it must not know which tools exist beyond forwarding names/arguments.

### 2.3 Tests (`backend/tests/test_mcp_client.py`)
Use `asyncio.run(...)` inside normal pytest functions (no pytest-asyncio needed). Integration against the real MCP server over stdio (offline; no network):
- connect + `list_tools()` returns exactly the three names `check_inputs`, `score_options`, `find_flip_points` with descriptions and parameter schemas (dict with `type`/`properties`).
- `call_tool("check_inputs", valid)` returns `{"ok": true, "ready": true, "problems": []}`; invalid data returns `{"ok": true, "ready": false, "problems": [...]}`.
- `call_tool("score_options", hand example)` (A: price 10, speed 5; B: price 20, speed 10; price LIB w=5, speed HIB w=5) returns ranking with both totals 75.0 and tie.
- `call_tool("find_flip_points", ...)` returns the structured `flip_points` list.
- bad server command / unreachable server → `MCPConnectionError`.
- unknown tool name → `MCPToolError` (or a structured error dict — assert and document which; prefer `MCPToolError`).
- `close()` twice is safe; `list_tools()` after close raises `MCPConnectionError`.

---

## 3. M5 — Agent Harness & Context (`backend/harness/context.py`, `backend/harness/agent.py`) — Owner: Pi

### 3.1 `backend/harness/context.py` (frozen)

```python
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Literal

from backend.harness.model_adapter import ChatMessage, ToolCall

ApprovalStatus = Literal["none", "proposed", "approved", "stale"]

@dataclass
class DecisionState:
    options: list[str] = field(default_factory=list)
    criteria: list[dict[str, str]] = field(default_factory=list)   # [{"name": str, "direction": str}]
    values: dict[str, dict[str, float]] = field(default_factory=dict)
    proposed_weights: dict[str, float] | None = None
    approved_weights: dict[str, float] | None = None
    approval_status: ApprovalStatus = "none"
    stage: str = "collecting"            # "collecting" | "awaiting_approval" | "approved" | "scored"
    last_score_result: dict[str, Any] | None = None
    last_flip_result: dict[str, Any] | None = None

@dataclass
class ConversationContext:
    messages: list[ChatMessage] = field(default_factory=list)
    decision: DecisionState = field(default_factory=DecisionState)
    max_messages: int = 40               # max non-system messages kept when building for the model

    def add_system(self, text: str) -> None: ...
    def add_user(self, text: str) -> None: ...
    def add_assistant(self, text: str | None = None, tool_calls: list[ToolCall] | None = None) -> None: ...
    def add_tool_result(self, tool_call_id: str, name: str, content: str) -> None: ...
    def build_messages(self) -> list[ChatMessage]: ...
```
- `build_messages()` returns a **copy** for the model: all system messages first/kept, then the most recent `max_messages` non-system messages. Never drop a system message; never start the trimmed window with an orphan `tool` message (drop/move it unless its preceding assistant tool-call message is kept). The structured `decision` is never affected by trimming.
- `DecisionState` field defaults must be per-instance (use `field(default_factory=...)`).

### 3.2 `backend/harness/agent.py` (frozen)

```python
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

from backend.client.mcp_client import MCPClient
from backend.harness.context import ConversationContext, DecisionState
from backend.harness.model_adapter import ModelAdapter
from backend.harness.rules import RuleEngine, VerificationResult
from backend.storage.logs import EventLogger

@dataclass
class AgentTurnResult:
    reply: str
    awaiting_approval: bool = False
    proposed_weights: dict[str, float] | None = None
    model_calls: int = 0
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    blocked_tools: list[dict[str, Any]] = field(default_factory=list)
    verification: VerificationResult | None = None
    verified_result_shown: bool = False

class AgentHarness:
    def __init__(self, adapter: ModelAdapter, mcp_client: MCPClient, *,
                 rules: RuleEngine | None = None, context: ConversationContext | None = None,
                 logger: EventLogger | None = None, max_model_calls: int = 8) -> None: ...

    @property
    def context(self) -> ConversationContext: ...
    @property
    def decision(self) -> DecisionState: ...

    def record_approval(self, weights: dict[str, float]) -> None: ...
    async def handle_user_message(self, text: str) -> AgentTurnResult: ...
```

### 3.3 Harness behavior
- **Setup:** if `context` is None, create `ConversationContext()` and add a system prompt (`SYSTEM_PROMPT` constant in `agent.py`). If `rules` is None, create `RuleEngine(context)`. That system prompt must explain: DecisionLab role; never calculate scores or invent values yourself; use the three MCP tools via the tool interface; order of operations (validate with `check_inputs` → propose weights → scoring only after approval → explain with `find_flip_points` when useful); if a tool call is blocked pending approval, ask the user to review and approve the weights; never claim approval yourself. Tool specs come from `await mcp_client.list_tools()` (called once, cached).
- **Per user message:** `context.add_user(text)`; run loop up to `max_model_calls` (default 8) **model calls**, counting every `adapter.generate(...)` call (including verification retries, including on subsequent user messages: fresh budget per user message).
- **Per model response:**
  1. Count the call; if `logger` is set, call `logger.log_model_call(model=resp.model or "unknown", duration_ms=<measured>, status="ok", input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"))` (log errors/status on exceptions: `status="error"`, `error=str(exc)` then re-raise).
  2. `context.add_assistant(resp.text or None, resp.tool_calls or None)`.
  3. **If `resp.tool_calls`:** for each `ToolCall` in order:
     - `decision = self.rules.check_tool_call(tc.name, tc.arguments)`.
     - **Blocked** → append to `blocked_tools`; if `logger`: `logger.log_tool_call(tool=tc.name, duration_ms=0.0, status="blocked", error=decision.code)`.
       - If `decision.code == "approval_required"`: **stop immediately** and return `AgentTurnResult(reply=resp.text or <short approval message>, awaiting_approval=True, proposed_weights=context.decision.proposed_weights, ...)`.
       - Otherwise (`unknown_tool`, `invalid_arguments`, `argument_mismatch`): `context.add_tool_result(tc.id, tc.name, json.dumps({"ok": False, "error": {"code": decision.code, "message": decision.reason or decision.code}}))` and continue with the next tool call.
     - **Allowed** → `result = await mcp_client.call_tool(tc.name, tc.arguments)` (measure duration; log with `logger.log_tool_call(tool=tc.name, duration_ms=..., status="ok"|"error")`). Catch `MCPToolError` / `MCPTimeoutError` / `MCPConnectionError` and convert to a tool-result envelope `{"ok": false, "error": {"code": "tool_error"|"tool_timeout"|"connection_error", "message": str(exc)}}` (never crash the loop for a single tool failure).
       - `context.add_tool_result(tc.id, tc.name, json.dumps(result))`; append result to `tool_results`.
       - Side effects:
         - `check_inputs` with `result.get("ok") is True` and `result.get("ready") is True`: record `context.decision.options/criteria/values` from the tool-call arguments (normalized: criteria as `[{"name": ..., "direction": ...}]` with default `"higher_is_better"`). If the recorded options/criteria/values changed compared to before → invalidate approval via `rules.invalidate_approval()` (sets `approved_weights=None`, stale/none) and clear `last_score_result`/`last_flip_result`; set stage `"collecting"` or `"awaiting_approval"` as appropriate.
         - `score_options` with `result.get("ok") is True`: `context.decision.last_score_result = result`; stage `"scored"`.
         - `find_flip_points` with `result.get("ok") is True`: `context.decision.last_flip_result = result`.
     - After processing all tool calls, **continue the loop** (next model call).
  4. **If no tool calls:** candidate final answer `text = resp.text or ""`.
     - `vr = self.rules.verify_response(text, context.decision.last_score_result)`.
     - If `vr.matches` → return `AgentTurnResult(reply=text, verification=vr, ...)`.
     - If mismatch and not yet retried → append a user-role corrective message: `"Your reply did not match the verified tool output. Restate the answer using only the tool results. Mismatches: <mismatches joined>"`; set retried flag; continue loop (this next generate call counts toward the 8).
     - If mismatch persists after the one retry → build a deterministic fallback text from `context.decision.last_score_result` (show winner(s), ranking, totals, ties — from tool data only) and return `AgentTurnResult(reply=<fallback>, verification=vr, verified_result_shown=True, ...)`.
- **Loop exhausted** (model-call limit hit without a final answer): return `AgentTurnResult(reply="I couldn't finish within the allowed number of model calls for this message. Please try again.", ...)` safely (no exception).
- `record_approval(weights)` delegates to `rules.record_approval(weights)` (trusted path; the model can never call this).
- Harness never calculates scores, never alters tool results, never lets the model set approval state.

### 3.4 Tests (`backend/tests/test_harness.py`)
Use in-memory fake adapter and fake MCP client (scripted `ModelResponse`s / cancellable JSON dicts); real `ConversationContext`, `RuleEngine`, `EventLogger(tmp_path)`. Cover at least:
- Plain text answer, no tools (verification trivially passes, `model_calls == 1`).
- `check_inputs` → recorded decision data; tool result fed back to next model call (assert next call's messages include the tool message).
- `score_options` before approval → blocked, `awaiting_approval=True`, `proposed_weights` populated, MCP client was NOT called for `score_options`.
- `record_approval(...)` then next user turn allows `score_options`; `last_score_result` set; allowed after approval on first try.
- Weight change after approval re-blocks (stale approval).
- `find_flip_points` blocked until approval, allowed after.
- Unknown tool blocked and fed back as error tool result; loop continues.
- Max 8 model calls enforced: scripted adapter always returns a tool call → loop stops at 8 calls, safe reply.
- Verification mismatch → retry once (model call count increases) then fallback `verified_result_shown=True` with tool-output text (or success if second reply matches).
- Logs written for model/tool calls (logger with tmp_path).

---

## 4. M6 — Approval, Policy & Result Verification (`backend/harness/rules.py`) — Owner: Copilot

### 4.1 Public interface (frozen)

```python
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Literal

from backend.harness.context import ConversationContext, DecisionState

ALLOWED_TOOLS = frozenset({"check_inputs", "score_options", "find_flip_points"})

class PolicyError(Exception):
    """Raised for invalid direct policy operations (e.g. recording invalid weights)."""

BlockCode = Literal["ok", "approval_required", "argument_mismatch", "invalid_arguments", "unknown_tool"]

@dataclass
class RuleDecision:
    allowed: bool
    code: BlockCode = "ok"
    reason: str | None = None

@dataclass
class VerificationResult:
    matches: bool
    mismatches: list[str] = field(default_factory=list)

class RuleEngine:
    def __init__(self, context: ConversationContext) -> None: ...
    def check_tool_call(self, name: str, arguments: dict[str, Any]) -> RuleDecision: ...
    def record_approval(self, weights: dict[str, float]) -> None: ...
    def invalidate_approval(self) -> None: ...
    def verify_response(self, text: str, score_result: dict[str, Any] | None) -> VerificationResult: ...
```

### 4.2 Policy rules
- **Unknown tool** → `allowed=False, code="unknown_tool"`.
- **Argument schema** (use `backend.models.schemas.Decision` / `Criterion` validation where natural — Module 1 stays the single source of truth for decision/weight rules):
  - `check_inputs`: `options` list[str], `criteria` list of dicts with `name` str (+ optional valid `direction`), `values` dict[str, dict[str, float|int]]; optional `weights` dict valid if present. Required keys missing/wrong types → `invalid_arguments`.
  - `score_options` and `find_flip_points`: `options`, `criteria`, `values`, `weights` all required with valid shapes and weights valid (keys == criteria names, each in [0,10], at least one > 0) → else `invalid_arguments`.
- **Data integrity** (for `score_options` and `find_flip_points`): the arguments' options/criteria/values must match the recorded `context.decision` data (recorded from the last valid `check_inputs`). Compare exact options order, criteria as ordered `(name, direction)` pairs (default direction `"higher_is_better"`), and values numerically (`math.isclose` rel_tol=1e-9, same keys). If no decision data recorded or mismatch → `allowed=False, code="argument_mismatch"`.
- **Approval** (for `score_options` and `find_flip_points`):
  - If `decision.approved_weights` is not None and the call's weights equal it exactly (same keys, `math.isclose` abs_tol=1e-9) → `allowed=True, code="ok"`.
  - Otherwise → block with `code="approval_required"`, and record the proposal: `decision.proposed_weights = weights`, `decision.approval_status = "proposed"`, `decision.stage = "awaiting_approval"`.
  - Old approval must never authorize different weights: if `approved_weights` exists but differs from the call's weights → block as above (approval_required), status `"proposed"`; the previous `approved_weights` stays as-is until a new `record_approval` replaces it.
- `record_approval(weights)`: valid weights for the current criteria required (else raise `PolicyError`). Sets `decision.proposed_weights = weights`, `decision.approved_weights = weights`, `decision.approval_status = "approved"`, `decision.stage = "approved"`.
- `invalidate_approval()`: `decision.approved_weights = None`; `decision.approval_status = "stale"` if any previous approved/proposed state existed else `"none"`; clears `decision.last_score_result`? (Harness handles result clearing; rules only clears approval fields: `approved_weights=None`, `proposed_weights=None`, status stale/none, stage `"collecting"`).
- Never execute tools; rules only decide.

### 4.3 `verify_response(text, score_result)`
- If `score_result` is None or not `score_result.get("ok")` → `VerificationResult(matches=True, mismatches=[])`.
- `ranking = score_result.get("ranking", [])`; winners = `[row["option"] for row in ranking if row.get("rank") == 1]`; totals = `{row["option"]: float(row["total"]) for row in ranking}`.
- Check 1: every winner name appears in `text` (case-insensitive substring). Missing → mismatch `"winner '<name>' is not mentioned"`.
- Check 2: extract decimal numbers with regex `\d+\.\d+` from `text`. For each number `x` with `1.0 < x <= 100.0`:
  - skip if the ±30-character window around it contains the word `weight` (case-insensitive) AND `x <= 10.0`;
  - skip if `x` matches any total within `abs(x - total) <= 0.05` or `rel_tol=1e-3`;
  - else mismatch `"reported score <x> does not match tool totals"`.
- Check 3: if the response mentions an option name other than a winner in a way that... (do not attempt semantic parsing beyond Checks 1–2).
- `matches = len(mismatches) == 0`. Document the heuristic in the module docstring.

### 4.4 Tests (`backend/tests/test_rules.py`)
Cover: unknown tool; malformed/extra/missing args; check_inputs allowed with valid args and with optional weights; score/find blocked before approval → `approval_required` + proposed_weights recorded; blocked when data not recorded; blocked when data differs from recorded; allowed with approved weights; weight change after approval → blocked again (old approval does not apply); `record_approval` sets state; invalid weights raise `PolicyError`; `invalidate_approval` clears approval (`stale`); `find_flip_points` requires approval same as scoring; `verify_response`: None result → match; winner mentioned + matching decimals → match; missing winner → mismatch; wrong decimal total → mismatch; tie with two winners mentions both; decimal within tolerance ±0.05 → match; weight-context decimal ≤10 skipped; zero-weight valid weights.

---

## 5. M9 — Command-Line Interface (`backend/cli.py`) — Owner: Hermes

### 5.1 Public interface (frozen)

```python
from __future__ import annotations
from typing import Any, Callable

async def run_cli(*, adapter: Any | None = None, mcp_client: Any | None = None,
                  logger: Any | None = None,
                  input_fn: Callable[[str], str] = input,
                  print_fn: Callable[..., None] = print) -> int: ...

def main(argv: list[str] | None = None) -> int: ...   # asyncio.run(run_cli()); __main__ guard raises SystemExit(main())
```
Runnable as `python -m backend.cli`.

### 5.2 Behavior
- If `adapter` is None: `create_adapter()`; catch `ModelConfigError` → print a friendly message (no key/config; do not print secrets) and return `1`.
- If `mcp_client` is None: construct `MCPClient()`; `await connect()`; catch `MCPConnectionError` → friendly message and return `1`. Always `await close()` in `finally` when the CLI created the client.
- Build `EventLogger()` if `logger` is None (default `logs/`), then `AgentHarness(adapter, mcp_client, logger=logger)`.
- Print a short banner: e.g. `DecisionLab — describe a decision. Type /exit to quit.`
- Loop:
  - `text = input_fn("You> ")`; `EOFError`/`KeyboardInterrupt` → print goodbye and return `0`.
  - blank → continue. `/exit` or `/quit` → print goodbye, return `0`.
  - `result = await harness.handle_user_message(text)`; `print_fn(result.reply)`.
  - If `result.awaiting_approval and result.proposed_weights`:
    - Print the proposed weights clearly, one per line (`criterion: weight`).
    - Prompt `input_fn("Approve these weights? [y]es / edit as name=value, ... / [n]o> ")`.
    - `y`/`yes` → `harness.record_approval(result.proposed_weights)`; then auto-continue with `result = await harness.handle_user_message("I approve these weights. Please continue.")` and print `result.reply` (also print proposed weights again if it somehow awaits approval again; guard against loop — do not prompt approval more than 3 times per user turn).
    - edit input (`name=value` pairs separated by commas/spaces, e.g. `price=7, speed=3`) → parse floats; must exactly match the criteria names; on invalid input re-prompt up to 3 attempts total (then print a message and continue outer loop); valid → `harness.record_approval(edited)` then auto-continue with a message including the edited weights, e.g. `"I approve these weights: price=7.0, speed=3.0. Please continue."`; print the reply.
    - anything else (`n`, `no`, empty) → print that scoring stays blocked until the user approves weights.
  - Error handling inside the loop: catch `MCPConnectionError`, `MCPTimeoutError`, `ModelAdapterError` → print an understandable error message (no stack trace, no keys) and continue the loop. Any other unexpected exception → print a generic error and continue (or let KeyboardInterrupt exit).
- Result presentation is done by the harness/model reply; CLI must not recompute scores.

### 5.3 Tests (`backend/tests/test_cli.py`)
Use scripted fake adapter + scripted fake MCP client (or real MCP client against the real server — offline is fine) and fake `input_fn`/`print_fn`; no network. Cover: start with missing key → friendly error, return 1; `/exit` and EOF → return 0; normal reply printed; awaiting-approval flow shows weights, `y` records approval and auto-continues; weight edit parses and records; `n` leaves scoring blocked; adapter error caught and loop continues; MCP connection failure at start returns 1. Run everything via `asyncio.run(run_cli(...))`.

---

## 6. Report format (same as Wave 1)
1. Summary. 2. Files changed (only owned). 3. Public names + any deviation from this contract. 4. Commands run + real `python -m pytest -q` output. 5. Bugs/ambiguities. 6. Dependency/contract requests.

Stop and report if a Wave 1 name or contract detail is missing/contradictory; do not silently work around it.

---

## 7. Copy-paste briefs

### Brief — Cline (M3: MCP Client)
> You are **Cline**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE2_INTERFACE.md` first (binding contract for Wave 2), especially Section 2 and 6. **You own exactly:** `backend/client/__init__.py`, `backend/client/mcp_client.py`, `backend/tests/test_mcp_client.py`. Build Module 3 per Section 2: `MCPClient` (async, official `mcp` SDK 2.3.0, stdio to `python -m backend.server.mcp_server`, cwd = repo root) with `connect`, `close`, `list_tools`, `call_tool`, async context manager, and exceptions `MCPClientError`, `MCPConnectionError`, `MCPTimeoutError`, `MCPToolError`. Tools are forwarded generically; results return the structured dict as-is; timeouts and connection failures mapped per contract. Write `backend/tests/test_mcp_client.py` covering Section 2.3 against the real MCP server over stdio (offline). Do NOT edit Wave 1 / Module 1 files. Run `python -m pytest -q` from repo root and report per Section 6 with real output.

### Brief — Pi (M5: Agent Harness & Context)
> You are **Pi**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE2_INTERFACE.md` first (binding contract for Wave 2), especially Sections 3 and 6. **You own exactly:** `backend/harness/context.py`, `backend/harness/agent.py`, `backend/tests/test_harness.py`. Implement Section 3 exactly: `DecisionState`, `ConversationContext` (`build_messages` trimming preserving system and no orphan tool messages), `AgentTurnResult`, `AgentHarness` (`handle_user_message` async loop, max 8 model calls, tool routing through `RuleEngine` + `MCPClient`, approval-required stop returning `awaiting_approval`/`proposed_weights`, state updates after valid `check_inputs` / `score_options` / `find_flip_points`, verification retry once then deterministic fallback, logging via optional `EventLogger`), `record_approval`, `SYSTEM_PROMPT`. Use `backend.harness.rules.RuleEngine` per Section 4 (Copilot is writing it in parallel against the same contract) and `backend.client.mcp_client.MCPClient` per Section 2 (Cline, parallel) and Wave 1's `model_adapter.py` / `logs.py`. Tests use fake adapter + fake MCP client (no network) and real context/rules/logger. Do NOT edit any file you do not own. Run `python -m pytest -q` from repo root and report per Section 6 with real output.

### Brief — Copilot (M6: Approval, Policy & Result Verification)
> You are **Copilot**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE2_INTERFACE.md` first (binding contract for Wave 2), especially Sections 4 and 6. **You own exactly:** `backend/harness/rules.py`, `backend/tests/test_rules.py`. Implement Section 4 exactly: `ALLOWED_TOOLS`, `PolicyError`, `BlockCode`, `RuleDecision`, `VerificationResult`, `RuleEngine(check_tool_call, record_approval, invalidate_approval, verify_response)`. Enforce unknown tools, argument schemas, data integrity against recorded decision data, approval required for `score_options` and `find_flip_points`, proposal recording (`proposed_weights`, status `proposed`), stale approvals never authorizing changed weights, `record_approval` validation, `invalidate_approval`, and the documented verification heuristic. Use Module 1 `Decision`/`Criterion` for schema validation where natural; rules never execute tools. Write `backend/tests/test_rules.py` covering Section 4.4 (use a real `ConversationContext` from `backend.harness.context` — Pi is writing it in parallel against the same contract). Do NOT edit files you do not own. Run `python -m pytest -q` from repo root and report per Section 6 with real output.

### Brief — Hermes (M9: CLI)
> You are **Hermes**, continuing the DecisionLab multi-agent build. Read `DecisionLab_Agent_Handover/WAVE2_INTERFACE.md` first (binding contract for Wave 2), especially Sections 5 and 6. **You own exactly:** `backend/cli.py`, `backend/tests/test_cli.py`. Implement Module 9 per Section 5: `async run_cli(...)` and `def main(...)`, runnable via `python -m backend.cli`, with friendly startup errors for missing config (`ModelConfigError` → return 1) and MCP connection failure (`MCPConnectionError` → return 1), input loop (`/exit`, `/quit`, EOF, KeyboardInterrupt → return 0), printing replies, the weight-approval prompt flow (approve, edit as `name=value` pairs, decline, max 3 approval prompts per turn), auto-continue after approval via `harness.handle_user_message(...)`, error handling for `MCPConnectionError`/`MCPTimeoutError`/`ModelAdapterError` that keeps the session alive, and always closing a CLI-created MCP client. `AgentHarness` comes from `backend.harness.agent` (Pi, parallel against the same contract), `MCPClient` from `backend.client.mcp_client` (Cline), adapter from `backend.harness.model_adapter` (Wave 1), `EventLogger` from `backend.storage.logs` (Wave 1). Tests use scripted fake adapter / fake MCP client or real offline MCP server; no network, no real API keys. Do NOT edit files you do not own. Run `python -m pytest -q` from repo root and report per Section 6 with real output.
