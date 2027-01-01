# DecisionLab — Development Plan

## Working approach

- Backend first, frontend second.
- Build one module at a time.
- Run tests before integrating the next module.
- Use multiple AI coding agents for parallel development only when module boundaries are clear.
- Keep a human/project-owner review before merging shared changes.
- Do not weaken approval, verification or evaluation to save time.

## Suggested 14-day sequence

| Days | Work | Completion check |
|---|---|---|
| 1 | Repository setup, environment, API key handling and one model test | Model responds from a minimal test |
| 2–3 | Scoring core and unit tests | Scoring tests pass |
| 4–5 | Pydantic models, input checks and MCP server | Tools work in MCP Inspector |
| 6 | MCP client and integration | Harness-side client can call tools |
| 7–8 | Model adapter and agent loop | A full decision runs in the CLI |
| 9–10 | Approval, verification, call limits, context and logs | Rules are enforced in code |
| 11–12 | Run 20 evaluation cases and fix failures | Results table is filled |
| 13 | README, architecture diagram and demo | Another person can run the project |
| 14 | Buffer and interview practice | Project can be explained clearly |

The sequence can be adjusted if integration reveals dependencies. Do not claim a milestone is complete until its completion check passes.

## Multi-agent coding plan

Use specialist coding agents with bounded tasks. Suggested roles:

### Agent A — Scoring and data models
Owns scoring functions, Pydantic schemas and unit tests for these components.

### Agent B — MCP integration
Owns MCP server/client integration and tool registration. Uses agreed schemas and does not change scoring formulas.

### Agent C — Harness and model adapter
Owns the model adapter, agent loop, context handling and integration with MCP. Must implement approval and verification through trusted application logic, not prompt-only instructions.

### Agent D — Testing and evaluation
Owns test strategy, evaluation cases, test runner and results reporting. May identify defects but should coordinate code changes with the owning agent.

### Agent E — Documentation and integration support
Maintains setup instructions, architecture/module docs and integration checklist. Documentation must reflect actual implemented behaviour, not planned behaviour.

For a small team or limited agent capacity, combine roles. Do not create agents just to increase the count.

## Multi-agent coordination rules

1. Read `PROJECT.md`, `ARCHITECTURE.md`, `MODULES.md` and `AGENT_HANDOFF.md` before editing.
2. Agree on shared data schemas and function signatures before parallel implementation.
3. Assign clear file ownership. Avoid two agents editing the same file at once.
4. Agents must not change scoring formulas, approval rules, MCP tool names or scope without explicit project-owner approval.
5. Each code change must include or update tests.
6. Agents must report changed files, design decisions, commands run and test results.
7. Integrate changes in small steps. Run the full test suite after integration.
8. Never report tests as passing unless they were actually run.
9. Do not commit `.env`, API keys, tokens or real personal decision data.
10. The integration owner resolves conflicts and checks that the implementation matches the source project document.

## Definition of done for a module

A module is complete only when:
- Its responsibility and public interface are documented.
- Inputs and outputs are clear.
- Expected errors are handled.
- Relevant tests pass.
- It does not violate project-wide rules.
- The integration owner has reviewed it.

## If the schedule slips

Cut saved-decision extras and frontend polish first. Preserve:
- User approval before scoring.
- Input validation.
- Verification against tool output.
- Evaluation and test reporting.
