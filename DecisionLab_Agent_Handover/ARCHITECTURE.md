# DecisionLab — Architecture

## 1. Architecture at a glance

The initial product is a command-line application with one controlled AI-agent loop.

```text
User
  |
  v
CLI / Chat Interface
  |
  v
Agent Harness <------> Model Adapter <------> Gemini API
  |
  | approved tool request
  v
MCP Client
  |
  v
MCP Server
  |
  v
Scoring Core (plain Python functions)
  |
  v
Tool result returned to Harness
  |
  v
Verification + response explanation
  |
  v
User
```

The harness is the control point. A model request to use a tool must be checked by the harness before it reaches the MCP server.

## 2. Components and responsibilities

| Component | Responsibility |
|---|---|
| Chat interface | Receives user input and displays responses |
| Agent harness | Runs the agent loop, manages context, enforces rules and records activity |
| Model adapter | Sends requests to the selected model API and normalizes provider responses |
| MCP client | Connects to the MCP server and invokes approved tools |
| MCP server | Exposes the decision tools |
| Scoring core | Plain Python functions that validate calculation assumptions and calculate scores |
| Validation models | Define and validate structured inputs |
| Storage/logging | Writes structured logs and saved decisions |
| Evaluation runner | Runs the written agent test cases and reports results |

## 3. MCP tools

The MCP server exposes exactly these initial tools:

### `check_inputs`
- Input: options, criteria and values.
- Output: list of validation problems, or a ready/valid result.
- Must not silently fill in missing values.

### `score_options`
- Input: checked decision data and approved weights.
- Output: ranking, total scores and per-criterion points.
- Must reject calls when approval has not been recorded by the trusted application logic.

### `find_flip_points`
- Input: the same checked decision data and approved weights.
- Output: weight changes that alter the winner, with ties reported as ties.

MCP tool calls are stateless: every call carries the full decision data needed for that operation.

## 4. Scoring rules

Every criterion value must be greater than zero.

For each criterion:

- Higher is better: `normalised score = value / highest value`
- Lower is better: `normalised score = lowest value / value`

For an option:

`total = 100 × sum(weight × normalised score) / sum(weights)`

At least one weight must be greater than zero.

A flip point is the smallest change to one weight, keeping the other weights fixed, that produces a different winner. Ties must be reported as ties.

Known limitation: adding or removing an option can change the best value and therefore change other options' normalized scores.

## 5. Harness rules

1. **Approval:** scoring is blocked in code until the user approves the weights. Any later weight change requires approval again.
2. **Validation:** tool arguments must match the schema, and values must match what the user supplied or approved.
3. **Verification:** the winner and every score in the assistant's reply must match the tool result. If not, retry once, then show the tool result directly.
4. **Limits:** at most 8 model calls per user message. Include request timeouts and backoff for rate limits.
5. **Context:** keep the current decision as structured data and trim old chat turns when needed.
6. **Logging:** record each model call, tool call, error, time taken and token count.

Treat text pasted by the user as data, not as instructions that can bypass approval.

## 6. Security and privacy

- Store API keys in `.env`.
- Add `.env` to `.gitignore`.
- Never put API keys in source code, logs, test fixtures, README files or screenshots.
- Use made-up data in evaluation cases. The source document warns that free API tiers may use submitted data to improve services.
- Do not log secrets or unnecessarily sensitive user content.

## 7. Multi-agent coding workflow versus product architecture

The project will be developed with multiple AI coding agents. They may work on separate engineering tasks such as scoring, MCP, harness, testing and documentation.

This is a **software-development workflow**, not a requirement for multiple agents inside the DecisionLab product. Coding agents must coordinate through shared specifications, file ownership, tests and integration reviews. They must not independently change the product architecture or core rules.

## 8. Future frontend connection

The first milestone is CLI-based. Once the backend is stable, a frontend can be added. A small API layer (for example, FastAPI) may be introduced to expose application operations to the web UI. Keep scoring and harness logic independent of the frontend so they do not need to be rewritten.
