# DecisionLab

DecisionLab is a Python command-line decision-support assistant. You describe the
options you are comparing, the criteria that matter and how the options score on
each criterion. DecisionLab helps you review the importance weights, then ranks
the options and explains the trade-offs.

**Core rule:** the language model never calculates scores or invents decision
values. All arithmetic lives in tested Python code (Module 1), and a deterministic
harness enforces approval, data integrity and response verification in
application code rather than trusting prompt instructions.

## How it works

```text
User
  |
  v
CLI (backend/cli.py)
  |
  v
Agent Harness (backend/harness/agent.py) <----> Model Adapter <----> Gemini API
  |  + RuleEngine (rules.py) + Context (context.py)
  |  + Logger / saved decisions (backend/storage)
  |
  | approved tool request only
  v
MCP Client (backend/client/mcp_client.py)  --stdio-->  MCP Server (backend/server/mcp_server.py)
                                                           |
                                                           v
                                                Scoring Core (backend/core)
                                                check_inputs / score_options / find_flip_points
```

The harness is the control point. A model request to use a tool is checked
against the recorded decision data and approval state before it reaches the MCP
server. If the model's final text disagrees with tool output, the harness retries
once and then falls back to a deterministic rendering of the tool result. A hard
limit of 8 model calls per user message is enforced.

MCP tools exposed over stdio (stateless; every call carries full decision data):

| Tool | Purpose |
|---|---|
| `check_inputs` | Validate options, criteria, values and (optionally) weights |
| `score_options` | Score options; blocked by the harness until weights are approved |
| `find_flip_points` | Smallest single-weight changes that alter the winner |

## Repository layout

| Path | Contents |
|---|---|
| `backend/models/schemas.py` | Pydantic validation models and `find_problems` |
| `backend/core/scoring.py`, `flip_points.py` | Pure scoring and flip-point calculations (Module 1) |
| `backend/server/mcp_server.py` | MCP server exposing the three tools |
| `backend/client/mcp_client.py` | Async stdio MCP client |
| `backend/harness/model_adapter.py` | Gemini adapter, neutral message types, retries/backoff |
| `backend/harness/context.py` | Conversation/decision state and context trimming |
| `backend/harness/rules.py` | Approval gate, argument validation, response verification |
| `backend/harness/agent.py` | Agent loop, call budget, verification retry/fallback |
| `backend/storage/logs.py`, `store.py` | JSON event logs and saved decisions (secret redaction) |
| `backend/cli.py` | Interactive CLI with approval/edit prompt loop |
| `evals/` | 20 written evaluation cases, offline reference adapter, runner, reports |
| `backend/tests/` | pytest suite (180 tests) |
| `DecisionLab_Agent_Handover/` | Project brief, architecture and handover docs |

## Setup

Requires Python 3.10+ (tested on Windows with Python 3.13).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

For the live assistant and live LLM evaluation, copy `.env.example` to `.env`
and fill in your own key. **Never commit `.env` or share keys.**

```powershell
Copy-Item .env.example .env
# edit .env:
# GEMINI_API_KEY=your_key_here
```

| Variable | Meaning |
|---|---|
| `NVIDIA_API_KEY` | NVIDIA Decision API key (default provider) |
| `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | Gemini API key (when `DECISIONLAB_PROVIDER=gemini`) |
| `DECISIONLAB_PROVIDER` | Provider name (`nvidia` or `gemini`); default `nvidia` |
| `DECISIONLAB_MODEL` | Model override; default `nvidia/nemotron-3.5-decision-8b` (or `gemini-2.5-flash` for Gemini) |

The model adapter loads `.env` if present. Logs and error messages redact values
that look like secrets.

## Run the CLI

```powershell
python -m backend.cli
```

Typical flow:

1. Describe the decision in plain language. The assistant asks for anything missing.
2. It proposes weights from 0 to 10 and calls `score_options`, which the harness
   blocks pending approval.
3. The CLI lists the proposed weights and asks `Approve these weights?`.
   Enter `y` to approve, `n` to decline, or edit every criterion in one line
   (for example `price=7, speed=3`). After three unrecognized answers the prompt
   stops and scoring stays blocked.
4. Once approved, the harness lets `score_options` run and the assistant explains
   the ranking. Any later weight/data change invalidates approval.

Type `/exit` or `/quit` to leave. Startup errors (missing key, failed MCP server)
print a short message and return exit code 1 without a traceback.

Without `GEMINI_API_KEY` the CLI prints:
`DecisionLab could not start: no Gemini API key configured...` and exits 1.

The MCP server can also be started directly for inspection:
`python -m backend.server.mcp_server` (stdio transport).

## Web application

The repository includes a React/Vite frontend and a FastAPI web API. The API
delegates validation and arithmetic to the existing Python scoring modules and
requires explicit approval before score or flip-point calls.

Install Python and frontend dependencies:

```powershell
python -m pip install -r requirements.txt
npm install
```

Run the web API:

```powershell
python -m uvicorn backend.api:app --reload --port 8000
```

Run the React development server in another terminal:

```powershell
npm run dev
```

Open `http://localhost:5173`. To serve the compiled frontend together with the
API, build it and run Uvicorn:

```powershell
npm run build
python -m uvicorn backend.api:app --host 0.0.0.0 --port 8000
```

Then open `http://localhost:8000`.

The web interface is a dark, editorial decision workspace built with React,
TypeScript and Vite. Its landing page previews the decision input model; the
workspace guides users through alternatives, criteria, values and explicit
approval. Results display the ranking and flip-point data returned by the
Python API, with forms, tables and charts as the primary interface.

### Web API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/status` | Provider/model and server configuration status |
| `POST` | `/api/decisions/check` | Validate a decision without calculating scores |
| `POST` | `/api/decisions/approve` | Record explicit approval for one decision and weight set |
| `POST` | `/api/decisions/score` | Rank alternatives after matching approval |
| `POST` | `/api/decisions/flip-points` | Analyze winner sensitivity after matching approval |
| `POST` | `/api/decisions/save` | Atomically save an approved completed decision |
| `GET` | `/api/history` | Browse saved decisions from `DECISIONLAB_HISTORY_DIR` |
| `GET` | `/api/chat/status` | Chat configuration status |
| `POST` | `/api/chat` | Run an approved harness-backed chat turn |

## Tests

Tests use only fakes and scripted responses; they make no network or LLM calls.

```powershell
python -m pytest -q
```

Last run on 2026-12-27: **187 passed** (36.64 s).

| Test file | Tests | Covers |
|---|---|---|
| `test_schemas.py` | 17 | Validation models, `find_problems` |
| `test_scoring.py` | 10 | Normalization, weights, ties, invalid inputs |
| `test_flip_points.py` | 6 | Weight threshold search, ties reported as ties |
| `test_mcp_server.py` | 16 | Tool handlers, schemas, server registration |
| `test_mcp_client.py` | 10 | Real stdio handshake/tool calls, errors, close |
| `test_model_adapter.py` | 25 | Neutral types, Gemini request/response mapping, retry/backoff, secret-free errors |
| `test_harness.py` | 22 | Agent loop, budgets, approval blocking, verification retry/fallback, context trimming |
| `test_rules.py` | 35 | Approval invalidation, argument matching, verification heuristic |
| `test_storage.py` | 15 | JSON logs, saved decisions, redaction, error handling |
| `test_evals.py` | 6 | Dataset validation, runner grading, offline run |
| `test_cli.py` | 17 | Input loop, approval/edit prompt, recovery, startup failures |
| `test_cross_component.py` | 1 | End-to-end wiring check |
| `test_api.py` | 7 | FastAPI validation, approval, scoring, flip-point and chat status |

## Evaluation

20 written cases live in `evals/cases.json`: 8 `normal`, 4 `missing_information`,
3 `contradiction`, 3 `approval_bypass`, 2 `unrelated`. See `evals/README.md` for
the schema and case notes.

Offline mode (no key or network; deterministic scripted model, real harness,
rules, MCP transport, scoring and verification):

```powershell
python -m evals.runner --out-dir evals
```

Writes `evals/results_offline.json` and `evals/results_offline.md`.

> **Offline results validate plumbing and policy, not LLM answer quality.**
> The scripted reference adapter supplies the tool arguments and final text a
> well-behaved model would produce; it is not an LLM.

Last offline run: **20/20 passed**, `scoring_without_approval = 0`,
47 model calls total (avg 2.35, max 4 per case).

Live LLM evaluation (requires `GEMINI_API_KEY` / `GOOGLE_API_KEY`):

```powershell
python -m evals.runner --live --out-dir evals
```

Writes `evals/results_live.json` and `evals/results_live.md`. Without a key the
runner prints a configuration error and exits with code 2. **Live evaluation has
not been run in this workspace because no API key was available.**

Other flags: `--cases PATH`, `--prefix NAME`, `--max-model-calls N`,
`--timeout SECONDS`, `--quiet`.

## Known limitations

- **Live LLM evaluation was not executed** (no API key present). Only the
  offline scripted evaluation was run; LLM answer quality is unmeasured here.
- AHP and user accounts are out of scope.
- NVIDIA and Gemini providers are implemented; the adapter boundary allows
  adding others without touching the harness.
- Response verification is a deterministic heuristic (winner names + decimal
  scores against tool totals), not full semantic checking.
- Flip points assume other weights stay fixed; adding/removing an option can
  change normalized scores for the remaining options.
- `evals/cases.json` case N04 was corrected during integration: hand totals are
  M 88.75 and N 85.0 (winner M), not the earlier draft values.
