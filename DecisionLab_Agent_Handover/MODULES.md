# DecisionLab — Module Responsibilities

This document describes the modules in plain language and identifies their boundaries.

## Backend modules — build first

### 1. Scoring core — `backend/core/scoring.py`
**Job:** Do the mathematics.

Responsibilities:
- Normalize higher-is-better and lower-is-better values.
- Calculate weighted totals.
- Rank options.
- Detect ties.
- Find flip points.
- Return structured results.

Must not:
- Call an LLM.
- Guess missing values.
- decide or alter user weights.

### 2. Data models and validation — `backend/models/schemas.py`
**Job:** Define what valid decision data looks like.

Responsibilities:
- Define option, criterion, value and weight structures.
- Validate types and allowed ranges with Pydantic.
- Report missing or invalid fields clearly.
- Reject zero or negative criterion values.
- Require at least one positive weight.

Must not silently repair or invent user data.

### 3. MCP server — `backend/server/mcp_server.py`
**Job:** Make the three backend functions available as MCP tools.

Responsibilities:
- Register `check_inputs`, `score_options` and `find_flip_points`.
- Validate tool inputs.
- Call the appropriate application/scoring functions.
- Return structured results and useful errors.

### 4. MCP client — `backend/client/mcp_client.py`
**Job:** Let the harness connect to and call the MCP server.

Responsibilities:
- Establish and close the MCP connection.
- Discover available tools.
- Invoke approved tools.
- Return tool results and surface connection errors.

### 5. Model adapter — `backend/harness/model_adapter.py`
**Job:** Communicate with the selected LLM provider.

Responsibilities:
- Send messages and relevant context.
- Receive text and tool-call requests.
- Convert provider-specific responses into a consistent internal format.
- Handle timeouts, rate limits and API errors.

Keep provider-specific code here.

### 6. Agent harness — `backend/harness/agent.py`
**Job:** Coordinate the conversation and tool-use loop.

Responsibilities:
- Maintain the current decision as structured state.
- Send requests through the model adapter.
- inspect model tool requests.
- Route permitted calls through the MCP client.
- Return tool results to the model.
- Enforce the maximum model-call limit.

The harness is the orchestrator and policy enforcement point.

### 7. Rules, approval and verification — `backend/harness/rules.py`
**Job:** Enforce the project's non-negotiable rules.

Responsibilities:
- Track whether the current weights have been approved.
- Invalidate approval when weights change.
- Block scoring and flip-point calls until approval.
- Check requested tool arguments against user-provided/approved data.
- Compare the final winner and scores against tool output.
- Retry a mismatch once, then show tool output directly.

Approval must be enforced in application code, not only in a prompt.

### 8. Context management — `backend/harness/context.py`
**Job:** Keep the useful information for the current decision.

Responsibilities:
- Store options, criteria, values and weights in structured form.
- Track the current workflow stage and approval state.
- Keep relevant conversation context.
- Trim old chat turns without losing the structured decision.

### 9. Logging and storage — `backend/storage/`
**Job:** Record activity and save useful results.

Responsibilities:
- Record model calls, tool calls, errors, duration and token counts.
- Save decisions/results as JSON where appropriate.
- Avoid recording API keys or secrets.

### 10. Tests and evaluation — `backend/tests/` and `evals/`
**Job:** Prove that components and the complete agent behave correctly.

Responsibilities:
- Unit-test scoring and validation.
- Test approval enforcement and tool-call checks.
- Run 20 written agent cases.
- Compare runs with approval/verification enabled and disabled where safe and useful for evaluation.
- Report success rate, model calls and elapsed time.

## Frontend modules — build after backend

1. **Chat interface:** conversation view, message input and response display.
2. **Decision input form:** collect the decision question, options, criteria and values.
3. **Criteria and weight editor:** show proposed weights and allow edits.
4. **Approval interface:** obtain explicit approval before scoring.
5. **Results dashboard:** show winner, ranking, totals and trade-offs.
6. **Score comparison charts:** visualize scores and criterion contributions.
7. **Flip-point visualization:** explain how changing a weight may change the winner.

The frontend must display backend results; it must not duplicate or reimplement scoring calculations.
