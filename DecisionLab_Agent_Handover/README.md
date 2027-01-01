# DecisionLab — Agent Handover Pack

This folder contains the initial project handover documents for human developers and AI coding agents.

## Read in this order

1. `PROJECT.md` — what DecisionLab is, goals and scope.
2. `ARCHITECTURE.md` — how the product components communicate.
3. `MODULES.md` — what each module owns.
4. `DEVELOPMENT_PLAN.md` — implementation sequence and multi-agent coding workflow.
5. `AGENT_HANDOFF.md` — rules every coding agent must follow.

## Key project decision

Develop the backend first and the frontend later. Use multiple specialist AI coding agents to help implement the project. This is a multi-agent **coding workflow**; the DecisionLab application itself remains a single controlled agent harness in the initial architecture.

## Original project source

The initial project scope and technical requirements are based on the uploaded `DecisionLab Project Development Document.pdf` (Draft 1, 25 December 2026). Where this handover adds decisions, they are identified as development choices rather than claims from the original document.

## Before implementation

Confirm the model provider and exact SDK versions against current official documentation. Create `.env` locally, keep it out of version control, and use `.env.example` for variable names only.
