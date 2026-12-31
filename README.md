# QueryBOT

A model-independent conversational analyst for structured data. The local prototype
supports read-only SQLite, DuckDB and Oracle investigations and an Excel-based
workflow for drafting and reviewing deterministic grouping rules.

The supplied QueryBOT Comprehensive Implementation Plan (M00–M13) governs the
active roadmap. The implementation checkpoint describes completed work and
open acceptance gates. Earlier plans, numbered tasks, and ADRs are historical
references. [Implementation checkpoint](docs/sqlite-slice-next-steps.md)

## Repository layout

```
backend/            FastAPI application, Alembic migrations, pytest suite
frontend/           React investigation and grouping interfaces
fixtures/           Deterministic, independently verified test data
research/           DB-GPT investigation and source provenance
docs/adr/           Architecture decision records
tools/oracle_probe/ Standalone Oracle feasibility probe (no writes)
scripts/            Local CI
archive/            Superseded v3.0 master plan and old unimplemented task specs
docker-compose.dev.yml
```

## Prerequisites

- Python 3.12 (managed with [uv](https://docs.astral.sh/uv/))
- Node 22.12+, 24, or 26+ and npm
- PostgreSQL 16 — **either** Docker (`docker-compose.dev.yml`) **or** the embedded
  `pgserver` wheel used by the test suite (no admin rights required)
- Oracle client is **not** required for development; live Oracle work is gated behind
  explicit credentials

## Quick start (local development)

### 1. Configure the app and start PostgreSQL

Run from the repository root in PowerShell:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose -f docker-compose.dev.yml up -d --wait
```

For live chat, set `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` in the root `.env`
to your key and a model that supports tool calling. These are **backend settings**;
do not paste your OpenRouter key into the UI or commit `.env`. Keep `QB_ENV=local`
and `QB_FIXTURE_AUTH_ENABLED=true` for the local demo.

**Without Docker:** Instead of `docker compose`, run the commands below in a
separate terminal from the repository root. Leave it running and copy the
printed `QB_DATABASE_URL=postgresql+psycopg://…` line into the root `.env`, replacing
the previous `QB_DATABASE_URL`. Use the same URL for migrations and the backend.

```powershell
cd backend
uv sync --locked
uv run python scripts/dev_pg.py
```

### 2. Start the backend

In a backend terminal opened at the repository root:

```powershell
cd backend
uv sync --locked
uv run alembic upgrade head
uv run python -m scripts.run_local
```

The launcher creates or reuses the demo workspace, registers the bundled Chinook
database read-only, and listens on `127.0.0.1:8000`. Keep this terminal running.
Use this mode only on your own machine; it uses a development identity.

### 3. Start the frontend

In another terminal opened at the repository root:

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open [http://127.0.0.1:5173](http://127.0.0.1:5173). The development UI opens
the demo workspace automatically: **no access token or workspace ID to enter**.
Select **Chinook** and try “How many artists are in Chinook? Verify with SQL.”
Vite proxies `/api` to port 8000. Open [healthz](http://127.0.0.1:8000/api/healthz)
for liveness or [readyz](http://127.0.0.1:8000/api/readyz) for database and worker readiness.

The local launcher opens the demo workspace on loopback without a login form.
Other deployments use the configured identity provider.

**Data Sources → Connect database** accepts standalone SQLite and DuckDB files.
QueryBOT copies the file to its data directory and reads the copy. For Oracle,
provide a hostname, port, service, credentials and optional schema. Use a
read-only database account. The password stays in process memory. After restarting
the backend, reconnect using the same display name.

**Knowledge → Business glossary** accepts a JSON dictionary for the selected source.
Each object in the array names a table, an optional schema and table definition,
and a map of column names to business definitions. For example

```json
[{"table":"Orders","definition":"One row per order","columns":{"OrderDate":"Date the order was placed"}}]
```

**Quality** is the default chat mode. It selects relevant analytical skills,
searches the catalog, and checks the proposed answer against the question and
executed results. The investigation has a five-minute deadline. Use **View activity**
for the steps and **Evidence** for each answer's result tables, exact SQL and exports.

### Optional: register the alert fixture

From `backend`, use the workspace and **owner user ID** printed by the launcher
(replace the example strings with those UUIDs):

```powershell
$workspaceId = 'your-workspace-uuid'
$ownerId = 'your-owner-user-uuid'
uv run python -m scripts.register_alerts_fixture --workspace $workspaceId --user $ownerId --format csv
```

Reload the UI to refresh the source list. Fixture questions can discover
schema, run bounded read-only queries, and save results for CSV or Excel export.
Use **Business glossary** to review published
definitions for a source and **Business documents** to publish source-scoped
reference material. Use **Grouping workbooks** to import a provisional
configuration. The same chat can interpret a rule and propose a draft for the
**Grouping workbench**. Choose `--format xlsx` to use the bundled synthetic
Excel alert data in DuckDB, or download an example grouping configuration in
the workbook view. Data owners can validate and approve exact, fixed-window,
threshold, and explicit transitive text rules. A rule can group by fields from
a reviewed single-match lookup. Workspace owners can assign distinct reviewers
and approvers per source, with explicit submission and optional separation of
duties. The workbench preserves original and reviewed memberships, coverage,
unmatched records and review history.

Save a result as a private report to refresh its SQL under current source
permissions. Add saved reports to dashboards and export their data and charts.

Investigations interrupted before commit can be retried from their conversation.
Saved query evidence and eligible analysis outputs remain scoped to the owning
user, the current datasource grant and the evidence lifetime. Run
`uv run python -m scripts.cleanup_expired_results --apply` in the backend
to remove one bounded batch of expired results and retry objectives.

## What PostgreSQL stores

PostgreSQL is QueryBOT's **application database**, separate from the data sources
the agent analyzes. It stores:

- Users, workspaces, memberships, data-source registrations, and access grants.
- Chat history, investigation runs and activity, and saved query results and analysis evidence.
- Searchable schema metadata, glossary entries, business documents, and notes.
- Saved reports and dashboards, grouping rules, and review decisions.
- Uploaded dataset metadata; the analytical tables themselves live in DuckDB files.

Chinook's original tables stay in `fixtures/chinook/Chinook.sqlite` and are read
in place. PostgreSQL can hold copies of returned rows as saved evidence, but
registering a source does not copy its entire database. The OpenRouter key is
  backend configuration, not part of the PostgreSQL data model.

Chat history and saved analytical evidence are retrieved separately. Explicit
historical recall searches the original private exchanges without running SQL
against a data source. New recall answers retain links to the cited exchanges
after reopening the chat; a link is shown only while its lineage is still
accessible. Evidence scope checks compare the declared source, table,
population, grain, filters and time window. A matching saved snapshot is not
proof of live values, and older artifacts with missing scope are not treated
as matches. Run the usual Alembic upgrade to apply `0028_historical_citations`
before starting the updated backend. It does not backfill citation links for
answers written before the migration.

Live Oracle and AIaaS acceptance and real container isolation are separate
deployment gates. The Windows local build keeps production sources and
untrusted execution disabled. On a POSIX host with the approved local Docker
runtime, configure `QB_PYTHON_SANDBOX_IMAGE` to a Docker image pinned by digest.
The image needs Python at `/usr/local/bin/python` and `openpyxl` and `defusedxml`
for Excel file imports. **Analytical files** stages a private DuckDB table
called `data` after the parser passes an isolation probe. The default
upload limit is 25 MiB and the worker JSON output limit is 16 MiB. Cells are stored
as text so values such as `0001` remain intact. Saved Python analysis can export JSON.
[Implementation checkpoint](docs/sqlite-slice-next-steps.md)

Build the local worker on the approved POSIX Docker host from `backend` with
`docker build -f sandbox.Dockerfile --build-arg BASE_IMAGE=<approved-python-image@sha256:digest> -t querybot-sandbox .`.
Set `QB_PYTHON_SANDBOX_IMAGE` to the built image ID reported by
`docker image inspect --format '{{.Id}}' querybot-sandbox`.
Use that ID with `QB_TEST_SANDBOX_IMAGE` and `QB_TEST_XLSX_SANDBOX_IMAGE` for the
real-container tests in `tests/test_python_sandbox.py` and `tests/test_managed_datasets.py`.

The root Dockerfile packages the backend and built frontend on one origin.
Build it with approved digest-pinned values for `NODE_IMAGE`, `PYTHON_IMAGE`,
and `UV_IMAGE`. The [staging manifest](deploy/compose.yml) runs migrations before
startup, requires operator-supplied PostgreSQL and OIDC configuration, and
publishes on loopback. Staging stays unready until the production datasource
isolation gate has been verified.

## Tests

See [Agent and memory implementation](AGENT_MEMORY.md) for the chat execution flow, memory storage and permission model, and automated and manual acceptance cases with expected results.

```powershell
# Backend — starts an embedded PostgreSQL 16.2 automatically
cd backend
uv sync --locked
uv run pytest -q

# Opt-in live OpenRouter investigation against the public Chinook fixture
$env:QB_RUN_LIVE_CHINOOK = '1'
uv run pytest tests/test_live_chinook.py -q
Remove-Item Env:QB_RUN_LIVE_CHINOOK

# Opt-in alert analysis against the bundled synthetic workbook
$env:QB_RUN_LIVE_ALERTS = '1'
uv run pytest tests/test_live_alerts.py -q
Remove-Item Env:QB_RUN_LIVE_ALERTS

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

To run the browser acceptance test, build the frontend first and make the
Playwright module and a Chromium installation available. Set
`QB_RUN_BROWSER_FLOW=1` and run `uv run pytest tests/test_backend_startup.py -q`
from `backend`. `QB_PLAYWRIGHT_MODULE` and `QB_CHROMIUM_EXECUTABLE` can identify
existing installations. The test uses local fixture data and a scripted model.

## Local CI

`scripts/ci.ps1` (Windows) and `scripts/ci.sh` (POSIX) run the same gate from the repository
root and stop at the first failure:

1. `backend`: `uv sync --locked` then `uv run pytest -q` (real PostgreSQL 16).
2. `fixtures/alerts`: `uv run python verify.py` — independent recomputation of the eleven
   fixture values from the CSV.
3. `frontend`: `npm ci`, `npm run build`, `npx vitest run`.

Set `QB_AUDIT_DEPENDENCIES=1` to run the locked Python and npm dependency audits
as part of either CI script. This requires advisory service access.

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
