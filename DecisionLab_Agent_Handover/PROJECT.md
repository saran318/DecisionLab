# DecisionLab — Project Brief

**Status:** Initial development handover  
**Source of truth:** `DecisionLab Project Development Document.pdf` (Draft 1, 25 December 2026), plus the explicit decisions recorded in this handover pack.

## 1. What we are building

DecisionLab is an AI assistant that helps a person compare options and understand why one option ranks ahead of another.

Example: a user compares laptops using criteria such as performance, price, battery life and display quality. The user supplies the options and values, reviews the importance weights, approves them, and then receives a ranking with an explanation of the trade-offs.

### Core design rule

**The language model must never calculate scores or invent decision values.**

- The user owns the decision and approves the criteria weights.
- The LLM handles conversation, asks for missing information and explains results.
- Tested Python code performs all calculations.
- The harness enforces the rules around tool use, approval and verification.

## 2. Project goals

This is a placement portfolio project intended to demonstrate:

- Tool design using MCP.
- Agent harness engineering and controlled tool execution.
- Reliable, tested decision calculations.
- Evaluation using written test cases and measurable targets.
- Clear documentation and a demonstrable working application.

## 3. Initial scope

### In scope

- Command-line chat for the first working version.
- Weighted scoring and flip-point analysis.
- MCP server exposing three tools.
- Agent harness with approval, validation, verification and logs.
- 20 written agent evaluation cases.
- JSON-based logs and saved decisions.
- A frontend/web interface after the backend is stable.

### Out of scope for the initial version

- Web interface during the initial backend milestone.
- AHP pairwise comparison.
- User accounts and database.
- Multiple autonomous agents inside the DecisionLab product.
- Training a model.

> Important distinction: the development team will use a **multi-agent AI coding workflow** (multiple coding agents with separate responsibilities). That does not automatically mean the DecisionLab application itself will contain multiple autonomous agents. The product architecture remains the single controlled agent harness described in the source document unless the project owner explicitly approves a change.

## 4. Technology choices

| Area | Initial choice |
|---|---|
| Language | Python 3.10 or later |
| MCP | Official MCP Python SDK, version 2 |
| Model | Gemini API recommended; confirm before implementation |
| Input validation | Pydantic |
| Tests | pytest |
| Logs and saved decisions | JSON files |
| Frontend API | FastAPI may be added later if needed; it is not part of the original initial CLI scope |

Keep provider-specific API code inside the model adapter so the provider can be changed without rewriting the harness.

## 5. Main user flow

1. User describes a decision in plain language.
2. Assistant asks for missing options, criteria or values.
3. Assistant proposes importance weights from 0 to 10 and marks each criterion as higher-is-better or lower-is-better.
4. User approves or edits the proposed weights.
5. Scoring tools run only after approval.
6. Assistant explains the winner, trade-offs and what could change the result.

## 6. Success targets

These are targets, not achieved results:

- Correct winner and scores: 100% of completed evaluation cases.
- Scoring without approval: 0 cases.
- Missing information correctly requested: at least 90%.
- Invented values: 0 cases.

## 7. Delivery approach

Build and test the backend first. Start with the scoring core, then data models and validation, MCP, model integration, harness controls, logging and evaluation. Build the frontend only after the backend has a stable interface and passes its core tests.

The project plan in the source document is 14 days. If time becomes limited, cut saved-decision extras and visual polish before cutting approval, verification or evaluation.
