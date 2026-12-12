# QueryBOT

A model-independent conversational analyst for structured data. Users connect an authorized
Oracle schema or import CSV/XLSX, then work in a chat session where the agent discovers the
catalog, writes safe SQL, verifies its claims and returns inspectable, downloadable results.

The authoritative specification is [`QueryBOT_MVP_Implementation_Plan.md`](QueryBOT_MVP_Implementation_Plan.md)
(v4.0, six-phase MVP delivery plan). Superseded v3.0 planning documents are kept under
[`archive/`](archive/). Work is executed from the numbered task files in the repository root
(`task01.md`, `task02.md`, …). Each task file carries its own tracker; a step is only marked
done when its verification passes.

## Repository layout

```
backend/            FastAPI application, Alembic migrations, pytest suite
frontend/           React + TypeScript + Vite shell
fixtures/           Deterministic, independently verified test data
research/           Phase 00 reuse register (no copied code)
docs/adr/           Architecture decision records
tools/oracle_probe/ Standalone Oracle feasibility probe (no writes)
scripts/            Local CI
archive/            Superseded v3.0 master plan and old unimplemented task specs
docker-compose.dev.yml
```

## Prerequisites

- Python 3.12 (managed with [uv](https://docs.astral.sh/uv/))
- Node 22+ and npm
- PostgreSQL 16 — **either** Docker (`docker-compose.dev.yml`) **or** the embedded
  `pgserver` wheel used by the test suite (no admin rights required)
- Oracle client is **not** required for development; live Oracle work is gated behind
  explicit credentials

## Quick start

```powershell
# 1. Configuration
Copy-Item .env.example .env

# 2a. PostgreSQL via Docker
docker compose -f docker-compose.dev.yml up -d

# 2b. ...or embedded PostgreSQL 16.2 (no Docker, no admin)
#     Prints a URL such as postgresql://postgres:@127.0.0.1:PORT/postgres and keeps
#     running until Ctrl+C. Set QB_DATABASE_URL to the printed postgresql+psycopg:// URL.
cd backend
uv run python scripts/dev_pg.py

# 3. Backend
uv sync --locked
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000

# 4. Frontend (separate shell)
cd frontend
npm ci
npm run dev
```

Health checks: `GET /api/healthz` (liveness, no database) and `GET /api/readyz`
(database + worker isolation).

## Tests

```powershell
# Backend — starts an embedded PostgreSQL 16.2 automatically
cd backend
uv sync --locked
uv run pytest -q

# Frontend
cd frontend
npm ci
npm run build
npx vitest run

# Everything
./scripts/ci.ps1        # Windows PowerShell
./scripts/ci.sh         # POSIX / Git Bash
```

Database tests use `QB_TEST_DATABASE_URL` when set. Otherwise the suite starts a
session-scoped embedded server (`pgserver`, PostgreSQL 16.2) and creates disposable
databases per test. Tests that need a capability the host cannot provide (POSIX process
isolation on Windows, live Oracle) are reported as `SKIPPED` or `BLOCKED` — never as passed.

## Local CI

`scripts/ci.ps1` (Windows) and `scripts/ci.sh` (POSIX) run the same gate from the repository
root and stop at the first failure:

1. `backend`: `uv sync --locked` then `uv run pytest -q` (real PostgreSQL 16).
2. `fixtures/alerts`: `uv run python verify.py` — independent recomputation of the eleven
   fixture values from the CSV.
3. `frontend`: `npm ci`, `npm run build`, `npx vitest run`.

Exit code `0` means the gate passed. `backend/uv.lock`, `fixtures/alerts/uv.lock`,
`tools/oracle_probe/uv.lock` and `frontend/package-lock.json` are committed, so `--locked`
and `npm ci` fail instead of silently resolving new dependency versions.

## Fixtures

`fixtures/alerts/` contains the synthetic alert dataset used by the acceptance cases
(E01–E27). It is generated deterministically and verified by an independent script:

```powershell
cd fixtures/alerts
uv run python generate.py
uv run python verify.py
```

The CSV, the XLSX (with a related `alert_events` sheet) and the Oracle setup SQL all derive
from one table of fixed rows. Expected values are computed independently of application code.

## Environment notes

- The development host is Windows. DuckDB work isolation (`setrlimit`, process-group kill
  semantics) is POSIX-only. Locally `/api/readyz` reports `worker_isolated=false` and still
  returns 200; in `staging`/`prod` readiness fails closed (503) until `task02` enforces the
  full isolation policy at startup.
- Node 24 is used on the current development host; the plan targets Node 22. Both build the
  Vite app; CI should pin Node 22.
- Docker is optional on hosts where it is unavailable; `pgserver` provides the same
  PostgreSQL 16 major version for tests.

## Task roadmap

| File | MVP-plan phase | Status |
|---|---|---|
| `task01.md` | Phase 1 — Foundation (feasibility artefacts, app skeleton, identity, M1) | Complete (2026-12-12) |
| `task02.md` | Phase 2 (1/3) — Grant integrity M2, connectors, DuckDB isolation, Oracle mock | Planned |
| `task03.md` | Phase 2 (2/3) — Dataset ingestion, catalog discovery M3, source registration | Planned |
| `task04.md` | Phase 2 (3/3) — SQL validation, execution, result storage M4, pagination, Excel export | Planned |
| `task05.md`+ | Phases 3–6 (Agent, Chat UI, Intelligence, Hardening) | Not yet written (derive after Phase 2 verification) |
