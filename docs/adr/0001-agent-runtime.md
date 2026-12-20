# ADR-0001 — Agent runtime: bounded custom decision loop (LangGraph deferred)

- **Status:** Accepted
- **Date:** 2026-12-12
- **Deciders:** QueryBOT engineering (Phase 00)
- **Related:** master plan §4 (execution contract, pseudocode), §6 Phase 00 (runtime comparison), `research/reuse-register.md`

## Context

The pilot needs one model-driven loop with deterministic transitions: accept turn → assemble
context → ask the model for a decision (tool call / clarify / finish / respond) → validate →
execute a tool → persist evidence → repeat within budget → verify claims → publish one terminal
state.

Two candidate implementations were considered:

1. **Custom bounded loop** in `backend/app/agent/`, owning its run state in PostgreSQL and
   emitting a persisted, sequence-numbered event log.
2. **LangGraph**, using its checkpointer/store for thread state and its graph execution for the
   loop.

The master plan requires one canonical owner of run state and events, bounded steps
(6 model decisions / 8 tool calls / 4 source executions), exactly one terminal transition via
compare-and-swap, cancellation that never rewrites a committed answer, and replay of an event
stream after a client disconnect. Any framework used must not create a second source of truth for
state.

No sandbox experiment has been run yet (`EXP-05` in the reuse register is `NOT RUN`); the plan
explicitly says to compare both loops on identical mocked contracts before adopting a framework.

## Decision

Implement the **bounded custom loop** as the default and ship the pilot on it.

- Runtime lives in `backend/app/agent/runtime.py`; it has no database or HTTP implementation
  details — tools call services, the coordinator owns persistence.
- Canonical state = rows in `threads`, `runs`, `run_events`, `tool_calls` (migrations M4/M5).
  The runtime receives a snapshot and returns decisions/step results; it never writes storage.
- One owner of the event sequence (`runs` coordinator). SSE is a projection of persisted events.
- The model contract is a discriminated union (`Decision = ToolCall | Clarify | Finish | Respond`)
  so a provider adapter or a fixture adapter is interchangeable.

LangGraph is **deferred, not rejected**. It may replace the loop only if `EXP-05` shows a
measurable benefit in durability, cancellation or maintenance, and the comparison is recorded
here as an amendment.

## Consequences

- We own the loop, budgets, retries and terminal semantics explicitly. This is more code than a
  framework graph, but it is inspectable and testable with a scripted model.
- No LangGraph dependency in R1, so no checkpointer schema competing with our migrations.
- If the loop grows beyond roughly one screen of control flow, or if we need branching/durable
  mid-graph resume across processes, revisit this decision with the experiment evidence.
- Provider portability is unaffected: adapters normalise to our decision contract regardless of
  the runtime.

## Implementation amendment, 2026-12-17

The canonical persisted records are `conversations`, `conversation_messages`,
`investigation_runs`, `investigation_events`, `query_artifacts`, and
`analysis_artifacts`. The coordinator commits results and the terminal event
together. The gateway normalizes native provider replies as `ModelResponse`
and `ToolCall`. The tool registry validates requests and enforces scope before
execution. A saved objective can be retried under current grants after an
interruption. Within-turn provider work remains bounded by its run deadline.

DB-GPT's context estimator, skill loader and streamed tool-fragment handling
are adapted in QueryBOT's runtime. The source hashes and attribution are
recorded in [the migration map](../../research/querybot-migration-map.md).

## What would reopen this decision

- `EXP-05` demonstrating lower defect rate or materially less integration code with LangGraph.
- A product requirement for conversation branching that our state model cannot express cheaply.
- A measured need for multi-worker resumption mid-run that a tested claim/lease protocol cannot
  satisfy.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| LangGraph graph + checkpointer | Unmeasured; risks a second state owner; plan requires a comparison first. |
| Third-party agent framework (DB-GPT/Databao style) | Not reviewed at a pinned revision; licence and isolation unresolved. |
| Multi-agent orchestration | Explicitly out of scope for R1. |
