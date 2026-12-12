# TASK-01 — Foundation: feasibility register + application foundation & identity (Master Plan Phase 00 + Phase 01)

**Master plan reference:** `QueryBOT_Master_Implementation_Plan.md` §3 (architecture, storage, API, config baseline), §6 Phase 00 and Phase 01, §7 (fixtures, cases E01–E30), §8 (delivery policy)
**Task file status:** Implemented — Phase 01 gate passed 2026-12-12
**Created:** 2026-12-12
**Depends on:** nothing (this is the first task file)
**Unblocks:** `task02.md` (Phase 02 connectivity), `task03.md` (Phase 03 catalog & ingestion), `task04.md`+ (run loop / artifacts / model gateway)

---

## 1. Goal

Produce the first *executable* milestone of QueryBOT:

1. A reproducible modular-monolith skeleton (Python 3.12 + FastAPI backend, React/TypeScript/Vite frontend, PostgreSQL 16 dev container, locked dependencies, local CI script).
2. Typed, fail-fast configuration carrying every numeric limit fixed by the master plan.
3. Migration **M1** (workspace / user / membership / source / source_grant / grant epoch) with same-workspace integrity enforced by the database, not by application code.
4. Deny-by-default authorization: `RequestScope`, OIDC verification (+ local/test-only fixture identity), `require_workspace_member`, `require_source_access`, `require_data_owner`.
5. Independently verified, deterministic alert fixtures (CSV, XLSX with a related one-to-many sheet, Oracle setup SQL, expected JSON, hashes) that later tasks (E01–E27) assert against.
6. The Phase 00 artefacts that do not require external network/credentials: reuse register, runtime ADR, Oracle probe tool that reports `BLOCKED` without crashing.

**Exit criterion (from plan §6, Phase 01):** clean dependency install, health/readiness checks, initial migration forward/back/forward, deny-by-default scope tests, independently calculated fixtures, frontend builds.

---

## 2. Scope

### In scope
- Repo initialisation (`git init`, ignore rules, README, editor env).
- `backend/` scaffold with settings, logging, error envelope, DB session/transaction helper, health/readiness.
- Alembic + migration M1 only.
- `RequestScope`, OIDC verification, fixture identity guard, scope guards, source repository.
- Minimal `GET /api/me` used to prove scope resolution end to end.
- Minimal `frontend/` scaffold that builds and smoke-renders a shell.
- Fixture generation + verification tooling under `fixtures/alerts/`.
- `research/reuse-register.md`, `docs/adr/0001-agent-runtime.md`, `docs/adr/0002-persistence-layout.md`, `tools/oracle_probe/`.

### Out of scope (later task files)
- Connector protocol, DuckDB worker isolation, Oracle connector → `task02.md`.
- Catalog M2, imports M3, preview/confirm → `task03.md`.
- Threads/runs/events M4, SQL policy, query service, results/artifacts M5 → later.
- Model gateway, tools, agent loop, SSE → later.
- Any UI beyond the scaffold shell.

### Hard constraints carried from the master plan
- One active source per thread; source identifiers immutable per thread (not exercised yet, but schema must not preclude it).
- No secrets in DB, prompts, logs or browser state. `sources` stores a server-side **alias reference**, never a DSN/password.
- Deny by default; out-of-scope IDs return **404**, never 403 with existence disclosure.
- Migrations are strictly serialized: M1 → M2 → … → M7. Never edit a published migration.
- Local fixture identity is legal only in `local`/`test`.

---

## 3. Assumptions

| ID | Assumption | Basis |
|---|---|---|
| A-01 | No application code exists; every file below is **Create**, none is **Modify**. | Verified: repo root contains only `QueryBOT_Master_Implementation_Plan.md` and `.opencode/agents/*.md` |
| A-02 | Python 3.12 and Node 22 are the pinned runtimes. | Plan §3 stack |
| A-03 | Backend dependency management uses **uv** (`uv sync --locked`, `uv run …`). | Plan §7 test commands |
| A-04 | PostgreSQL 16 is available through `docker-compose.dev.yml` locally; tests may also use a `QB_TEST_DATABASE_URL` override. | Plan §6 Phase 01 |
| A-05 | ORM models live in `backend/app/persistence/` — **not** `backend/app/models/`, because the master plan reserves `app/models/` for the model gateway (Phase 05). Recorded as ADR-0002. | Plan §3 package boundaries |
| A-06 | Authentication transport is `Authorization: Bearer <jwt>`; workspace selection is an optional `X-Workspace-Id` header that is *authorised*, never trusted. | Plan §3 “Never trust client supplied workspace identity; authorize requested workspace” |
| A-07 | Development host is Windows (win32); production isolation requirements assume Linux. All OS-isolation behaviour is therefore gated and will be proven in `task02.md`. | Environment; plan §6 Phase 02 |
| A-08 | Grid library choice (TanStack Table vs AG Grid) is deferred to the frontend feature task; the Phase 01 shell installs neither. | Plan §3 “choose one after spike” |
| A-09 | Fixture timestamps are Asia/Kolkata local, stored UTC, half-open periods. November = `[2026-11-01T00:00, 2026-12-01T00:00)`. | Plan §7 |

---

## 4. Relevant files

Nothing exists yet. The table below is the **file contract** this task creates. Names are exact and are consumed by `task02.md`/`task03.md`; do not rename without updating those files.

| # | Path | Status | Responsibility |
|---|---|---|---|
| 1 | `.gitignore` | Create | Ignore `.venv`, `node_modules`, `.env`, `*.duckdb`, staging dirs; **do not** ignore `.opencode/` or `fixtures/` |
| 2 | `.gitattributes` | Create | `* text=auto` (repo sits on OneDrive/Windows) |
| 3 | `.editorconfig` | Create | LF for code, UTF-8, 4-space Python / 2-space TS |
| 4 | `.env.example` | Create | Every `QB_*` setting with safe local defaults, no real secrets |
| 5 | `README.md` | Create | Install/run/test commands, fixture-only deployment note, task-file roadmap |
| 6 | `docker-compose.dev.yml` | Create | `postgres:16` service, healthcheck, volume, port 5432 |
| 7 | `scripts/ci.ps1` | Create | Local CI: backend tests + frontend build (Windows primary) |
| 8 | `scripts/ci.sh` | Create | Same for POSIX shells |
| 9 | `research/reuse-register.md` | Create | Phase 00 adopt/adapt/reference/reject register with evidence + gates |
| 10 | `docs/adr/0001-agent-runtime.md` | Create | Bounded custom loop as default; LangGraph deferred pending measured benefit |
| 11 | `docs/adr/0002-persistence-layout.md` | Create | `persistence/` for ORM, `models/` reserved for LLM gateway |
| 12 | `tools/oracle_probe/pyproject.toml` | Create | Isolated locked env for the probe |
| 13 | `tools/oracle_probe/probe.py` | Create | Standalone Oracle feasibility probe; returns `PASS`/`FAIL`/`BLOCKED` |
| 14 | `tools/oracle_probe/README.md` | Create | How to run, what it records, what it must never do (no writes) |
| 15 | `tools/oracle_probe/tests/test_probe_blocked.py` | Create | No-credentials path exits 0 with `BLOCKED`, no traceback, no secret echo |
| 16 | `backend/pyproject.toml` | Create | uv project, Python 3.12, deps + dev deps, pytest config |
| 17 | `backend/alembic.ini` | Create | Alembic config; URL read from settings/env, not hardcoded |
| 18 | `backend/alembic/env.py` | Create | Offline/online migration env wired to `Settings.database_url` |
| 19 | `backend/alembic/versions/0001_m1_identity_source.py` | Create | Migration **M1** |
| 20 | `backend/app/__init__.py` | Create | Package marker |
| 21 | `backend/app/main.py` | Create | `create_app()`, lifespan, router mounting, exception handlers |
| 22 | `backend/app/settings.py` | Create | `Settings`, `get_settings()`, validators, all plan limits |
| 23 | `backend/app/db.py` | Create | `create_engine()`, `get_session()`, `transaction()` helper |
| 24 | `backend/app/telemetry.py` | Create | `configure_logging()`, `request_id_var`, `RequestIdMiddleware` |
| 25 | `backend/app/contracts/__init__.py` | Create | Re-exports |
| 26 | `backend/app/contracts/enums.py` | Create | `Role`, `SourceKind`, `CatalogRevisionStatus`, `AuthKind` |
| 27 | `backend/app/contracts/errors.py` | Create | `ErrorCode`, `AppError`, `error_response()` envelope |
| 28 | `backend/app/contracts/scope.py` | Create | Frozen `RequestScope` |
| 29 | `backend/app/auth.py` | Create | `TokenClaims`, `TokenVerifier` protocol, `OIDCVerifier`, `FixtureVerifier`, `get_scope()`, guards |
| 30 | `backend/app/persistence/__init__.py` | Create | Package marker |
| 31 | `backend/app/persistence/models.py` | Create | `Base` + M1 ORM models, naming convention |
| 32 | `backend/app/persistence/repositories.py` | Create | `UserRepository`, `MembershipRepository`, `SourceRepository` |
| 33 | `backend/app/routes/__init__.py` | Create | Router aggregation |
| 34 | `backend/app/routes/health.py` | Create | `GET /api/healthz`, `GET /api/readyz` |
| 35 | `backend/app/routes/me.py` | Create | `GET /api/me` |
| 36 | `backend/tests/conftest.py` | Create | Test app factory, DB fixtures, token factories, workspace seeds |
| 37 | `backend/tests/test_settings.py` | Create | Config validation tests |
| 38 | `backend/tests/test_health.py` | Create | Liveness/readiness + envelope + request id |
| 39 | `backend/tests/test_migrations.py` | Create | up/down/up + M1 constraint tests |
| 40 | `backend/tests/test_auth.py` | Create | OIDC/fixture token tests |
| 41 | `backend/tests/test_scope_guards.py` | Create | Cross-workspace/revoked/role tests |
| 42 | `backend/tests/test_fixtures.py` | Create | Fixture expectation tests |
| 43 | `fixtures/alerts/generate.py` | Create | Deterministic CSV/XLSX/SQL/expected-JSON generator |
| 44 | `fixtures/alerts/verify.py` | Create | Independent recomputation of expected numbers |
| 45 | `fixtures/alerts/alerts.csv` | Generated | 10 alert rows, leading-zero IDs as text |
| 46 | `fixtures/alerts/alerts.xlsx` | Generated | Sheets `alerts` + `alert_events` (one-to-many) |
| 47 | `fixtures/alerts/oracle_setup.sql` | Generated | Read-only reporting schema matching the CSV |
| 48 | `fixtures/alerts/expected.json` | Generated | Independently calculated assertions |
| 49 | `fixtures/alerts/manifest.json` | Generated | SHA-256 of CSV and canonical JSON |
| 50 | `frontend/package.json` | Create | Vite + React + TS + Vitest scripts |
| 51 | `frontend/vite.config.ts` | Create | Dev proxy `/api` → `http://127.0.0.1:8000` |
| 52 | `frontend/tsconfig.json`, `tsconfig.node.json` | Create | Strict TS config |
| 53 | `frontend/index.html` | Create | App mount point |
| 54 | `frontend/src/main.tsx` | Create | React bootstrap |
| 55 | `frontend/src/App.tsx` | Create | Shell only: product name, backend status placeholder |
| 56 | `frontend/src/App.test.tsx` | Create | Vitest smoke test |
| 57 | `frontend/src/setupTests.ts` | Create | jsdom matchers |

---

## 5. File-by-file / function-by-function audit

Because the repo is greenfield, this section pins **signatures and invariants** instead of describing existing bodies. Anything not listed here is not needed by this task.

### `backend/app/settings.py`
```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QB_", env_file=".env", extra="forbid")

    env: Literal["local", "test", "staging", "prod"] = "local"
    database_url: str                      # postgresql+psycopg://...
    fixture_auth_enabled: bool = True
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_algorithms: list[str] = ["RS256"]
    allow_unisolated_worker: bool = False   # consumed by task02

    # numeric limits — exact master-plan values
    upload_max_bytes: int = 26_214_400
    xlsx_uncompressed_max_bytes: int = 104_857_600
    import_max_sheets: int = 10
    import_max_rows: int = 100_000
    result_max_rows: int = 10_000
    result_max_bytes: int = 10_485_760
    result_ttl_seconds: int = 86_400
    grid_default_limit: int = 100
    grid_max_limit: int = 500
    source_executions_per_turn: int = 4
    sql_repair_limit: int = 1
    query_timeout_seconds: int = 15
    turn_timeout_seconds: int = 60
    active_runs_per_workspace: int = 2
    max_tool_calls: int = 8
    max_model_decisions: int = 6
    metadata_expansions_per_call: int = 2
    model_context_max_objects: int = 20
    model_context_max_columns: int = 200
    max_clarifications_per_turn: int = 1
    tool_output_max_bytes: int = 2_097_152
    tool_summary_max_bytes: int = 8_192
```
Validators (exact behaviours to test):
1. `env not in {"local","test"}` **and** `fixture_auth_enabled` → `ValueError("fixture auth is local/test only")`.
2. `env not in {"local","test"}` **and** `allow_unisolated_worker` → `ValueError`.
3. `env not in {"local","test"}` requires `oidc_issuer`, `oidc_audience`, `oidc_jwks_url`.
4. `grid_default_limit > grid_max_limit` → error.
5. Every limit `> 0`; `sql_repair_limit >= 0`; `result_max_rows <= import_max_rows`.
6. `get_settings()` is `functools.lru_cache`d and used via `Depends`.

### `backend/app/main.py`
- `create_app(settings: Settings | None = None) -> FastAPI` — allows tests to inject settings.
- Lifespan: configure logging, create engine, dispose on shutdown. **No DB connection at import time.**
- Mounts `routes.health.router` and `routes.me.router` under `/api`.
- Registers handlers: `AppError` → `error_response`, `RequestValidationError` → 422 envelope, unhandled → 500 envelope with request id only.

### `backend/app/telemetry.py`
- `request_id_var: ContextVar[str]`.
- `RequestIdMiddleware`: honours inbound `X-Request-Id` only if it matches `^[A-Za-z0-9._-]{8,64}$`, else generates `uuid4().hex`; always echoes header.
- `configure_logging(level)` → JSON lines: `ts, level, logger, msg, request_id`. No payload/row values.
- `log_event(event: str, **safe_fields)` helper; rejects keys named `password|token|secret|sql|rows|bind`.

### `backend/app/contracts/errors.py`
```python
class ErrorCode(StrEnum):
    INVALID_ARGS="INVALID_ARGS"; FORBIDDEN="FORBIDDEN"; NOT_FOUND="NOT_FOUND"
    STALE_CATALOG="STALE_CATALOG"; AMBIGUOUS="AMBIGUOUS"; CONFLICT="CONFLICT"
    UNAUTHENTICATED="UNAUTHENTICATED"; INTERNAL="INTERNAL"
    # later phases: SQL_POLICY, SQL_SYNTAX, SQL_TIMEOUT, QUERY_CAP, SOURCE_UNAVAILABLE,
    # RESULT_EXPIRED, MODEL_INVALID, BUDGET, CANCELLED
```
- `AppError(code, message, status_code)`; `error_response(request, code, message, status)` returns `{"error": {"code","message","request_id"}}`.
- Status mapping used now: 401 `UNAUTHENTICATED`, 404 `NOT_FOUND`, 409 `CONFLICT`, 422 `INVALID_ARGS`, 500 `INTERNAL`.

### `backend/app/contracts/scope.py`
```python
class RequestScope(BaseModel):
    model_config = ConfigDict(frozen=True)
    user_id: UUID
    workspace_id: UUID
    roles: frozenset[Role]
    auth_kind: AuthKind            # "oidc" | "fixture"
    grant_epoch: int | None = None # per-source, filled by require_source_access
```
Immutable; no provider-supplied ID may construct it (guards only).

### `backend/app/auth.py`
```python
class TokenClaims(BaseModel): issuer: str; subject: str; email: str | None; raw_exp: int

class TokenVerifier(Protocol):
    def verify(self, token: str) -> TokenClaims: ...

class OIDCVerifier:      # PyJWT + PyJWKClient
    def __init__(self, issuer, audience, jwks_url, algorithms, *, leeway_seconds=30) -> None
    def verify(self, token: str) -> TokenClaims   # signature, iss, aud, exp, nbf

class FixtureVerifier:   # token format: "fixture:<issuer>:<subject>"
    def verify(self, token: str) -> TokenClaims

def get_verifier(settings: Settings = Depends(get_settings)) -> TokenVerifier
def get_scope(
    request: Request,
    authorization: str | None = Header(default=None),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> RequestScope
```
`get_scope` behaviour (exact):
1. Missing/malformed `Authorization` → `401 UNAUTHENTICATED`, no detail about token.
2. Verify token → upsert `users` by `(issuer, subject)` → resolve memberships.
3. `X-Workspace-Id` present → must be a membership; else `404 NOT_FOUND`.
4. Header absent and exactly one membership → use it. Absent and zero → `404`. Absent and >1 → `409 CONFLICT` with message `workspace selection required`.
5. Returns `RequestScope` with `roles` from membership.

Guards:
- `require_workspace_member(scope, *allowed: Role)` → `403 FORBIDDEN` if role missing (`FORBIDDEN` is legitimate here: the caller already proved membership of a *visible* workspace).
- `require_data_owner(scope)` → `403` unless role ∈ {`owner`, `data_owner`}.
- `require_source_access(scope, source_id, session)` → loads `sources` joined to `source_grants` for `(workspace_id, source_id)`; inactive/revoked/absent → `404 NOT_FOUND`; returns `RequestScope` copy with `grant_epoch`.

### `backend/app/db.py`
- `create_engine(settings)` — `pool_pre_ping=True`, `pool_size=5`, no autocommit.
- `get_session()` — FastAPI dependency yielding a session, rollback on exception.
- `@contextmanager transaction(session)` — commits, rolls back, re-raises.

### `backend/app/persistence/models.py`
`Base` with `metadata = MetaData(naming_convention=NAMING_CONVENTION)` (`ix_%(column_0_label)s`, `uq_%(table_name)s_%(column_0_name)s`, `ck_%(table_name)s_%(constraint_name)s`, `fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`, `pk_%(table_name)s`).

| Model | Table | Key columns / constraints |
|---|---|---|
| `Workspace` | `workspaces` | `id UUID pk`, `name text not null`, `created_at timestamptz not null default now()` |
| `User` | `users` | `id UUID pk`, `issuer text not null`, `subject text not null`, `email text null`, `display_name text null`, `created_at`; **uq(issuer, subject)** |
| `Membership` | `memberships` | `id`, `workspace_id fk workspaces on delete cascade`, `user_id fk users`, `role text not null check in ('owner','member','viewer','data_owner')`, `created_at`; **uq(workspace_id, user_id)**; index `(user_id)` |
| `Source` | `sources` | `id`, `workspace_id fk`, `kind text check in ('oracle','duckdb')`, `alias text not null`, `display_name text`, `active bool not null default true`, `grant_epoch int not null default 1 check (grant_epoch >= 1)`, `connection_ref text not null` (**alias name only — never a DSN**), `created_by fk users`, `created_at`; **uq(workspace_id, alias)**; **uq(id, workspace_id)** (referenced by composite FK) |
| `SourceGrant` | `source_grants` | `id`, `source_id`, `workspace_id`, `subject_kind text check in ('user','workspace')`, `subject_id UUID null`, `grant_epoch int not null`, `created_at`; **composite fk (source_id, workspace_id) → sources(id, workspace_id)**; **uq(source_id, subject_kind, subject_id, grant_epoch)** |

### `backend/app/persistence/repositories.py`
- `UserRepository.upsert_from_claims(session, claims) -> User` — idempotent on `(issuer, subject)`; uses `SELECT … FOR UPDATE`-free upsert via `INSERT … ON CONFLICT DO UPDATE`.
- `MembershipRepository.list_for_user(session, user_id) -> list[tuple[Membership, Workspace]]`; `get_role(session, workspace_id, user_id) -> Role | None`.
- `SourceRepository.list_authorized(session, workspace_id, user_id) -> list[Source]` — active sources joined to a valid grant for the user or the workspace; `get_authorized(...) -> Source | None`; `bump_grant_epoch(session, source_id, workspace_id) -> int` (used by tests now, by revocation later).

### `backend/app/routes/health.py`
- `GET /api/healthz` → `200 {"status":"ok"}` — **liveness only, no DB**.
- `GET /api/readyz` → checks DB with `SELECT 1` under a 2s timeout → `200 {"status":"ready","db":"ok"}` or `503 {"status":"unavailable","db":"error"}`; never echoes the DSN/credentials.

### `backend/app/routes/me.py`
- `GET /api/me` → `{"user_id","workspace_id","roles","auth_kind"}` from `RequestScope`. Proves the dependency chain.

### `tools/oracle_probe/probe.py`
```
main() -> int    # 0 on PASS, 1 on FAIL (configured but unusable), 2 on BLOCKED (no creds)
```
Reads `ORACLE_PROBE_*` env vars; when absent prints `{"status":"BLOCKED","reason":"missing_credentials"}` and returns 2. When present: connects thin-mode read-only, records `version`, `visible_schemas`, `granted_objects`, never writes, sanitizes errors to ORA code + message class only.

### Fixtures
- `generate.py` — no randomness; timestamps fixed; writes `alerts.csv` (UTF-8, header `Alert ID,Application,Severity,Status,Alert Time` — matches the plan §7 fixture columns `id, date/time, app, severity, status`), `alerts.xlsx` (sheets `alerts`, `alert_events` with 1..3 child rows for alert 0004/0006), `oracle_setup.sql` (`ALERT_APP` schema, table `ALERTS`, quoted identifiers preserved, read-only grants for a separate `QB_REPORT` user), `expected.json`, `manifest.json`.
- `verify.py` — recomputes counts with plain `csv`/`datetime`, independent of any app code; prints and asserts the same values.
- Expected values (must appear verbatim in `expected.json`): `november_total=6`, `november_critical=4`, `november_critical_by_app={"Payments":2,"Auth":1,"Unknown":1}`, `october_total=3`, `delta_total=3`, `delta_pct=100.0`, `november_by_app={"Payments":3,"Auth":2,"Unknown":1}`, `october_by_app={"Payments":2,"Auth":1,"Unknown":0}`, `contribution_per_app={"Payments":1,"Auth":1,"Unknown":1}`, `november_active=5`, `november_closed=1`, row `0010` excluded from November.

---

## 6. Backend dataflow (this task)

```
HTTP request
  │
  ├─ RequestIdMiddleware          → request_id_var, X-Request-Id echoed
  ├─ FastAPI validation           → RequestValidationError → 422 envelope
  ├─ get_scope dependency
  │    ├─ Authorization header → TokenVerifier (OIDC | Fixture)
  │    ├─ users UPSERT (issuer, subject)
  │    ├─ memberships lookup     → workspace + role
  │    └─ RequestScope (frozen)
  ├─ route handler (/api/me, /api/healthz, /api/readyz)
  │    └─ service/repository → Session → transaction() → PostgreSQL
  └─ response JSON (or AppError → error envelope, request_id attached)
```

No model, connector, queue or cache is involved in this task.

---

## 7. Database impact

**Migration M1 only** — `backend/alembic/versions/0001_m1_identity_source.py`, `down_revision = None`.

Objects: `workspaces`, `users`, `memberships`, `sources`, `source_grants` exactly as specified in §5.

Invariants the DB must enforce (test them in SQL, not only via ORM):
1. Duplicate `(issuer, subject)` rejected.
2. Duplicate `(workspace_id, user_id)` rejected.
3. Duplicate `(workspace_id, alias)` rejected.
4. A `source_grants` row whose `(source_id, workspace_id)` does not match a real source row is rejected by the composite FK — this is the “separate workspaces cannot share a source” gate.
5. `grant_epoch >= 1`; role and kind values restricted by CHECK.
6. Downgrade drops in reverse FK order; re-upgrade succeeds with identical schema.

No seed data ships in the migration. Tests seed via fixtures/factories.

---

## 8. Neo4j impact

**None — by design.** The master plan (§1 scope, §3) explicitly excludes a graph database from R1 and proposes PostgreSQL search first. There is no Neo4j driver, node, edge or Cypher in this system. Every future task file must state the same; if a later, evidence-based decision introduces a graph store (plan §12), it must arrive with its own migration and task file.

---

## 9. Frontend impact

Scaffold only — no product UI in this task.

- `frontend/` builds with `npm ci && npm run build`.
- `App.tsx` renders the product name and a “backend not connected” placeholder; it performs **no** API call yet (avoids a false sense of integration).
- `App.test.tsx` asserts the shell renders (Vitest + jsdom) — this is the only frontend test.
- No router, no state manager, no chat components (those arrive in the Phase 06/09 task files).

---

## 10. API endpoints involved

| Method | Path | Auth | Success | Errors |
|---|---|---|---|---|
| GET | `/api/healthz` | none | `200 {"status":"ok"}` | – |
| GET | `/api/readyz` | none | `200 {"status":"ready","db":"ok"}` | `503` |
| GET | `/api/me` | Bearer | `200 {"user_id","workspace_id","roles","auth_kind"}` | `401`, `404`, `409` |

All non-health responses use the `{"error":{"code","message","request_id"}}` envelope. Out-of-scope workspace/source identifiers return `404`, never `403` with existence disclosure.

---

## 11. Implementation plan (small steps)

Each step is independently verifiable. Do not start step *n+1* until step *n*’s verification passes.

### Phase A — repo + feasibility artefacts

**Step 1 — Initialise the repository and dev container.**
- Create: `.gitignore`, `.gitattributes`, `.editorconfig`, `.env.example`, `README.md`, `docker-compose.dev.yml`.
- Run `git init`, commit the existing master plan and `.opencode/` (they are the source of truth).
- Verify: `docker compose -f docker-compose.dev.yml up -d postgres` → `pg_isready` OK; `git status` shows only intended files; `.opencode/` is tracked.

**Step 2 — Reuse register.**
- Create `research/reuse-register.md` with one row per candidate from plan §2 (DB-GPT, Databao, LibreChat, Wren, Vanna, Data Formulator, LangGraph, SQLcl) and columns: candidate, pinned SHA (or `NOT PINNED`), licence, decision `adopt|adapt|reference|reject|BLOCKED`, evidence, gate.
- Verify: every candidate appears; no code copied; `BLOCKED` recorded where repositories cannot be cloned (no network) — do not upgrade a blocked row to adopt.

**Step 3 — Runtime and layout ADRs.**
- Create `docs/adr/0001-agent-runtime.md`: decision = bounded custom loop; LangGraph deferred until the Phase 00 spike measures a durability/maintenance benefit; single owner of canonical state + events.
- Create `docs/adr/0002-persistence-layout.md`: `app/persistence/` for ORM/repositories; `app/models/` reserved for the model gateway.
- Verify: each ADR states context, decision, consequences, and what would reopen the decision.

**Step 4 — Oracle probe (blocked-path first).**
- Create `tools/oracle_probe/{pyproject.toml,probe.py,README.md,tests/test_probe_blocked.py}`.
- Verify: `uv run pytest -q` in `tools/oracle_probe` passes; running with no env vars prints `{"status":"BLOCKED","reason":"missing_credentials"}` and exits 2; output contains no secrets; README states “no write tests against production”.

### Phase B — backend foundation

**Step 5 — Backend scaffold and liveness.**
- Create `backend/pyproject.toml` (deps: `fastapi`, `uvicorn[standard]`, `pydantic-settings`, `sqlalchemy>=2`, `psycopg[binary]`, `alembic`, `pyjwt[crypto]`; dev: `pytest`, `pytest-asyncio`, `httpx`), `app/main.py`, `app/__init__.py`.
- Verify: `uv sync --locked`, `uv run pytest -q` green for `test_health.py::test_healthz_returns_ok`.

**Step 6 — Typed settings.**
- Create `app/settings.py` per §5, plus `tests/test_settings.py`.
- Verify: all six validator behaviours in §5 fail/pass as specified (fixture auth rejected in `prod`, grid default > max rejected, `env=prod` without OIDC rejected, etc.).

**Step 7 — Logging, request id, error envelope.**
- Create `app/telemetry.py`, `app/contracts/errors.py`, wire handlers in `create_app`.
- Verify: response carries `X-Request-Id`; a route raising `AppError("NOT_FOUND")` and an invalid body both return the envelope; log line is single-line JSON containing `request_id` and no `sql`/`rows` keys.

**Step 8 — DB module and readiness.**
- Create `app/db.py`, `routes/health.py`.
- Verify: `/api/readyz` = 200 with Postgres up, 503 with it stopped; no DSN substring appears in response or logs.

**Step 9 — Alembic and M1.**
- Create `alembic.ini`, `alembic/env.py`, `alembic/versions/0001_m1_identity_source.py`, `app/persistence/{__init__,models}.py`, `tests/test_migrations.py`.
- Verify: fresh `alembic upgrade head`; `downgrade -1`; `upgrade head` again → identical schema (compare `information_schema` snapshot); each DB invariant 1–6 in §7 raises `IntegrityError`.

**Step 10 — Auth, scope and guards.**
- Create `app/contracts/{enums,scope}.py`, `app/auth.py`, `app/persistence/repositories.py`, `routes/me.py`, `tests/{conftest,test_auth,test_scope_guards}.py`.
- Verify: `/api/me` returns the seeded scope for a valid fixture token; expired/forged/wrong-audience OIDC tokens → 401; fixture token in `prod` settings → 401 (verifier never constructed); two memberships without `X-Workspace-Id` → 409; `X-Workspace-Id` for a foreign workspace → 404; revoked/inactive source → 404 from `require_source_access`; `viewer` performing a write-guarded call → 403.

**Step 11 — Fixtures.**
- Create `fixtures/alerts/{generate.py,verify.py}`; run generator to emit CSV/XLSX/SQL/JSON/manifest.
- Verify: `verify.py` exits 0 and prints the eleven expected values from §5; running `generate.py` twice produces byte-identical CSV and identical canonical JSON (XLSX may differ in zip timestamps — hash logical rows instead, and say so in `manifest.json`); ID `0001` is text not integer in the CSV preview contract.

**Step 12 — Frontend scaffold.**
- Create the `frontend/` files listed in §4.
- Verify: `npm ci`, `npm run build`, `npx vitest run` all pass; `npm run dev` serves the shell.

**Step 13 — Local CI + README.**
- Create `scripts/ci.ps1`, `scripts/ci.sh`; document them in `README.md` together with the task-file roadmap.
- Verify: `scripts/ci.ps1` runs backend tests + frontend build from a clean tree and exits 0 on Windows.

---

## 12. Test plan

### Targeted backend tests
| ID | File | Test | Asserts |
|---|---|---|---|
| T-01 | `test_settings.py` | `test_fixture_auth_rejected_outside_local` | `Settings(env="prod", fixture_auth_enabled=True, …)` raises; message names the field, not the value |
| T-02 | `test_settings.py` | `test_grid_limits_ordered` | `grid_default_limit(600) > grid_max_limit(500)` raises |
| T-03 | `test_settings.py` | `test_all_plan_limits_present` | every default in §5 matches the master-plan baseline exactly |
| T-04 | `test_health.py` | `test_healthz_no_db` | passes with Postgres stopped |
| T-05 | `test_health.py` | `test_readyz_reports_db_state` | 200 then 503 when engine points at a dead port |
| T-06 | `test_health.py` | `test_error_envelope_and_request_id` | 422 body has `error.code == "INVALID_ARGS"` and same `request_id` as header |
| T-07 | `test_migrations.py` | `test_upgrade_downgrade_upgrade` | schema snapshots equal |
| T-08 | `test_migrations.py` | `test_issuer_subject_unique` | duplicate insert → `IntegrityError` |
| T-09 | `test_migrations.py` | `test_grant_cannot_cross_workspace` | grant with mismatched `(source_id, workspace_id)` → `IntegrityError` |
| T-10 | `test_migrations.py` | `test_grant_epoch_and_checks` | `grant_epoch=0`, bad role, bad kind all rejected |
| T-11 | `test_auth.py` | `test_missing_token_401` | no body detail leakage |
| T-12 | `test_auth.py` | `test_expired_and_forged_oidc_401` | both rejected before DB access |
| T-13 | `test_auth.py` | `test_fixture_token_local_only` | works in `local`, refused when verifier selection sees `prod` |
| T-14 | `test_auth.py` | `test_me_returns_scope` | ids/roles/auth_kind match seed |
| T-15 | `test_scope_guards.py` | `test_cross_workspace_is_404` | foreign workspace id → 404, message does not name it |
| T-16 | `test_scope_guards.py` | `test_multi_membership_requires_header` | 409 then 200 with header |
| T-17 | `test_scope_guards.py` | `test_revoked_source_hidden` | `active=false` or epoch bump → 404 |
| T-18 | `test_scope_guards.py` | `test_viewer_cannot_write` | 403 from `require_data_owner` |
| T-19 | `test_fixtures.py` | `test_expected_values` | eleven values from §5 |
| T-20 | `test_fixtures.py` | `test_generate_is_deterministic` | CSV bytes + canonical JSON stable across two runs |
| T-21 | `test_fixtures.py` | `test_leading_zero_preserved` | `0001` read as string from CSV |
| T-22 | `tools/oracle_probe/tests/test_probe_blocked.py` | `test_probe_blocked_exit_code` | exit 2, JSON body, no traceback |

### Database validation
- Run T-07…T-10 against a real PostgreSQL 16 instance (`QB_TEST_DATABASE_URL`), not SQLite.
- After `alembic upgrade head`, assert `\d+ sources` shows `uq_sources_id_workspace_id` and `uq_sources_workspace_id_alias`.

### API tests
- All three endpoints exercised through `httpx.ASGITransport` with real middleware and dependencies (no dependency overrides for auth, except injected `Settings`).

### Frontend integration
- `App.test.tsx` renders the shell (no backend call).
- Manual: `npm run dev` + Chrome DevTools → `/api/healthz` reachable through the Vite proxy.

### End-to-end validation for this task
1. `docker compose -f docker-compose.dev.yml up -d`
2. `cd backend && uv sync --locked && uv run alembic upgrade head && uv run pytest -q`
3. `cd frontend && npm ci && npm run build && npx vitest run`
4. Start `uvicorn app.main:app`, call `/api/healthz`, `/api/readyz`, `/api/me` with a fixture token; confirm request ids in logs match responses.
5. `cd fixtures/alerts && uv run python verify.py` → exits 0 with the eleven values.

Not part of this task’s gate (external): live Oracle probe PASS, live provider tests. Record those as `BLOCKED`, never as pass.

---

## 13. Logging / debugging notes

- One JSON log line per request: `event="http.request"`, `request_id`, `method`, `path_template` (not raw path with IDs), `status`, `duration_ms`, `auth_kind`. Never log the Authorization header, DSN, SQL, or row data.
- `event="auth.scope_resolved"` with `user_id`, `workspace_id`, `roles`, `auth_kind` — no email/token.
- `event="db.migration"` at Alembic start/finish with revision id.
- `event="fixture.generated"` with file names, canonical hash, row counts.
- Debugging tips: `QB_ENV=test QB_FIXTURE_AUTH_ENABLED=true` for local runs; if `/api/readyz` is 503, check `docker compose ps` before reading code; if `/api/me` 409, the test seeded two memberships — pass `X-Workspace-Id`.
- Error envelope always includes `request_id`; correlate with logs by that value only.

---

## 14. Tracker

Legend — `T1` unit/service, `T2` DB/migration, `T3` API contract, `T4` integration (external/worker), `T5` end-to-end/manual. `—` = not applicable.
`[x]` may only be set after the step’s own verification command passes.

| # | Step | Code | T1 | T2 | T3 | T4 | T5 | Done |
|---|---|---|---|---|---|---|---|---|
| 1 | Repo init, ignore rules, dev Postgres container | [x] | — | — | — | — | [x] | [x] |
| 2 | Reuse register (`research/reuse-register.md`) | [x] | — | — | — | [x] | — | [x] |
| 3 | ADR-0001 runtime, ADR-0002 persistence layout | [x] | — | — | — | — | — | [x] |
| 4 | Oracle probe with BLOCKED path | [x] | [x] | — | — | [x] | — | [x] |
| 5 | Backend scaffold + `/api/healthz` | [x] | [x] | — | [x] | — | — | [x] |
| 6 | Typed settings + validators | [x] | [x] | — | — | — | — | [x] |
| 7 | JSON logging, request id, error envelope | [x] | [x] | — | [x] | — | — | [x] |
| 8 | DB session/transaction + `/api/readyz` | [x] | [x] | [x] | [x] | — | — | [x] |
| 9 | Alembic + migration M1 | [x] | — | [x] | — | — | — | [x] |
| 10 | Auth, `RequestScope`, scope guards, `/api/me` | [x] | [x] | [x] | [x] | — | — | [x] |
| 11 | Alert fixtures + independent verifier | [x] | [x] | [x] | — | — | [x] | [x] |
| 12 | Frontend scaffold + smoke test + build | [x] | [x] | — | — | — | [x] | [x] |
| 13 | Local CI scripts + README | [x] | — | — | — | — | [x] | [x] |

**Execution notes (environment deviations, recorded as executed):**
- 2026-12-12 — Docker is not installed on the development host. `docker-compose.dev.yml` is created and validated (YAML parse, `postgres:16` image asserted) but the container could not be started here. The database-health verification for Step 1 was satisfied with `pgserver` 0.1.4 (embedded **PostgreSQL 16.2**, win_amd64 wheel): `select version()` returned `PostgreSQL 16.2 ... x86_64-pc-mingw64`. The Docker path remains documented in `README.md` for hosts that have it.
- The same embedded server is used by the test suite (`QB_TEST_DATABASE_URL` overrides it), so migration and constraint tests run against real PostgreSQL 16 rather than SQLite.
- 2026-12-12 — The alert `Application` column stores the plan's codes `A`/`B`/`X`. `expected.json` carries the `A→Payments`, `B→Auth` mapping and the `Unknown` bucket so the stored fixture keeps the plan's LEFT JOIN/unknown-bucket semantics (`X` has no lookup row in `oracle_setup.sql`). Consumers that only read the CSV must apply that mapping; the file is not self-describing about display names.
- 2026-12-12 — Post-review hardening: the request transaction helper now tracks its own nesting depth, so a service that reads before writing still commits (an autobegun SELECT previously made `transaction()` a no-op). `Settings` hides input values in validation errors (a mistyped DSN could otherwise print its password), and `staging`/`prod` reject the bundled local-DSN default. `/api/readyz` returns 503 outside `local`/`test` when worker isolation is unavailable, instead of advertising readiness. `backend/scripts/dev_pg.py` provides the documented no-Docker database path (smoke-run with `--no-hold`).

---

## 15. Open questions / risks

| ID | Type | Item | Handling |
|---|---|---|---|
| R-01 | Risk | Dev host is Windows; Postgres runs in Docker, tests need a reachable DB. | Default to `docker-compose.dev.yml`; allow `QB_TEST_DATABASE_URL` override; document both. |
| R-02 | Risk | `openpyxl` XLSX output is not byte-reproducible (zip timestamps). | Hash the CSV and canonical JSON; hash XLSX *logical rows*, and label that in `manifest.json`. |
| R-03 | Risk | OIDC provider not chosen yet. | Implement against a generic issuer/audience/JWKS contract with `PyJWT`; test with self-signed keys in `test_auth.py`; real issuer is an external gate. |
| R-04 | Risk | Role vocabulary not finalised by the plan (it names `owner`, `member`, data owner). | M1 accepts `owner`, `member`, `viewer`, `data_owner`; adding a role later requires a new M-series migration, not an edit to M1. |
| R-05 | Risk | `connection_ref` could drift into storing a DSN. | Column comment + test asserting no `://` in the value; a later task stores Oracle alias config server-side only. |
| R-06 | Assumption | `X-Workspace-Id` is acceptable workspace selection. | If product wants no such header, replace with a session cookie during auth integration; the guard code is unchanged. |
| R-07 | Blocked | Live Oracle probe PASS. | Report `BLOCKED` until credentials exist; never mark as pass. |
| R-08 | Risk | Scope creep into connector/UI work. | Explicit non-goals in §2; later tasks own them. |
| R-09 | Question | Should `.opencode/` be tracked in git? | Default: yes (it defines the agent workflow); revisit if the team prefers local-only tooling. |
| R-10 | Question | Result/row caps are duplicated in `Settings` and later in SQL/worker layers. | Single source: `Settings`; later tasks must read from `Settings`, not re-declare constants. |

---

## 16. Task-file roadmap (created incrementally)

| File | Master-plan phase | Status |
|---|---|---|
| `task01.md` (this file) | Phase 00 + Phase 01 | Completed |
| `task02.md` | Phase 02 — connector contracts, DuckDB worker isolation, DuckDB + Oracle connectors | Planned |
| `task03.md` | Phase 03 — catalog M2, imports M3, preview/confirm, catalog API | Planned |
| `task04.md` | Phase 04 — threads/runs/events M4, SQL policy, query service, results/artifacts M5 | Not yet written |
| `task05.md` | Phase 05 — decision contracts, model gateway, tool registry | Not yet written |
| `task06.md` | Phase 06 — agent loop, verification, SSE, first vertical slice | Not yet written |
| `task07.md` | Phase 07 — analytical state M6, context assembly | Not yet written |
| `task08.md` | Phase 08 — memory/feedback M7 | Not yet written |
| `task09.md` | Phase 09 — chat workspace and artifact UX | Not yet written |
| `task10.md` | Phase 10 — multi-query, profiling, charts, second provider | Not yet written |
| `task11.md` | Phase 11 — telemetry, recovery, evaluation harness, deployment | Not yet written |
| `task12.md` | Phase 12 — expanded evaluation and roadmap decision | Not yet written |
