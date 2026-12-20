# ADR-0002 — Persistence layout: `app/persistence/` for ORM, `app/models/` for the model gateway

- **Status:** Accepted
- **Date:** 2026-12-12
- **Deciders:** QueryBOT engineering (Phase 01)
- **Related:** master plan §3 (proposed package boundaries), `task01.md`, `task02.md`

## Context

The master plan's proposed package layout names `backend/app/models/` for the **model gateway**
(`gateway, adapters, capabilities, usage`). It also requires SQLAlchemy ORM models for
workspaces, sources, catalog, runs, results and memory, starting with migration M1.

Using `app/models/` for database models would collide with the gateway package and make imports
ambiguous (`from app.models import Source` vs `from app.models import ModelGateway`). The plan does
not name a home for ORM models; the decision is therefore ours and must be recorded before M1 is
written, because every later migration depends on it.

## Decision

- `backend/app/persistence/` owns SQLAlchemy declarative models and repositories:
  - `persistence/models.py` — `Base`, naming convention, M1…M7 tables.
  - `persistence/repositories.py` — scoped queries (`SourceRepository`, `CatalogRepository`, …).
- `backend/app/models/` is reserved for the LLM gateway (Phase 05): `gateway.py`, `adapters/`,
  `capabilities.py`, `usage.py`.
- `backend/app/contracts/` holds Pydantic transport/decision types only — no ORM imports.
- Services own transactions; route handlers never construct queries.

## Consequences

- Import paths are unambiguous: `app.persistence.*` is storage, `app.models.*` is provider access.
- Repository functions take an explicit `Session` plus an authorized scope value; they never read
  ambient request state, which keeps them testable and prevents workspace leakage.
- If the project later adopts a different ORM or splits storage into a package, the move is
  mechanical: `app.persistence` is imported by services and tests only.

## Implementation amendment, 2026-12-17

`app.persistence` contains ORM models and shared scoped queries. The active
model adapters, tool registry and context assembly live under `app.agent`.
Domain services own source, catalog, grouping, document and result
authorization. API handlers coordinate transactions through the common
database helper, with scoped reads for their response models.

## What would reopen this decision

- A second data store (e.g. object storage for results) needing a first-class package.
- Adoption of a migration/ORM tool that mandates a different layout.
- Evidence that repositories are becoming an anaemic pass-through for a large share of queries;
  in that case, move query logic into the owning service and keep repositories for scoped access.

## Alternatives considered

| Alternative | Why not |
|---|---|
| `app/models/` for ORM | Collides with the plan's gateway package; ambiguous imports. |
| `app/db/models.py` | Hides a growing module under a single file name and blurs engine wiring with schema. |
| Split per domain (`sources/models.py`, `runs/models.py`) | Premature for M1; adds cross-package imports before there is a second consumer. Revisit if `persistence/models.py` exceeds ~600 lines. |
