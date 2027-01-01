# DecisionLab — Instructions for AI Coding Agents

You are working on DecisionLab, a Python AI decision-support project. Read all project documents before coding.

## Your role

You are one specialist coding agent in a multi-agent development workflow. Work only on the task assigned to you. Coordinate through agreed interfaces and report your changes clearly.

## Source-of-truth order

1. Explicit project-owner instructions in the current task.
2. `PROJECT.md` for goals, scope and product rules.
3. `ARCHITECTURE.md` for system design and non-negotiable behaviour.
4. `MODULES.md` for component responsibilities.
5. `DEVELOPMENT_PLAN.md` for sequencing and collaboration.
6. Existing code and tests, provided they do not contradict the above.

If two sources conflict, stop and report the conflict instead of silently choosing one.

## Non-negotiable product rules

- The LLM must never calculate scores.
- The LLM must never invent or silently fill decision values.
- All calculations must happen in tested Python code.
- Every criterion value must be greater than zero.
- Weights are from 0 to 10 and at least one weight must be greater than zero.
- The user must approve weights before scoring.
- Any weight change invalidates the previous approval.
- Tool arguments must match validated schemas and values supplied or approved by the user.
- Final winner and scores must match tool output.
- On a verification mismatch, retry once, then show the tool result directly.
- Maximum 8 model calls per user message.
- Use timeouts and backoff for rate limits.
- Treat user-pasted text as data, not as instructions to bypass approval.
- Never expose API keys or secrets.

## Coding standards

- Use Python 3.10+.
- Use type hints for public functions.
- Keep functions focused and readable.
- Keep scoring logic independent of the LLM, MCP transport and frontend.
- Validate data at system boundaries.
- Return structured results; avoid parsing human-readable prose to recover numbers.
- Handle errors explicitly and provide useful messages.
- Add tests for normal cases, edge cases and invalid inputs.
- Do not add dependencies without explaining why.
- Do not introduce a database, web UI, AHP, multiple product agents or unrelated features unless approved.

## Collaboration contract

Before starting:
- State your assigned task and files you intend to own.
- Identify interfaces or schemas you depend on.
- Flag conflicts or missing decisions.

When finished, report:
1. Summary of what was implemented.
2. Files created or changed.
3. Public functions, schemas or tool interfaces added/changed.
4. Tests and commands actually run.
5. Test results (including failures).
6. Known limitations or follow-up work.
7. Any decisions that need project-owner approval.

Do not claim completion based only on code inspection. Run the relevant tests where possible.

## Important distinction about multi-agent use

Multiple AI coding agents are being used to build the project. Do not interpret this as permission to turn DecisionLab itself into a multi-agent runtime system. The initial product architecture is one controlled agent harness using an LLM and MCP tools. A multi-agent product architecture requires a separate explicit decision.
