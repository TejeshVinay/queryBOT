# TASK-02 — Grant Integrity, Connectors & Execution Isolation (MVP Phase 2, Part 1)

> **M2 implementation update 2026-12-16:** Added migration `0002_m2_grant_integrity`
> and matching ORM constraints. It checks existing subjects and memberships before
> safely deduplicating workspace grants, requires a valid subject pairing, enforces
> workspace-grant uniqueness, and cascades user grants when membership is removed.
> PostgreSQL migration and scope tests passed; the other connector and isolation
> work in this task remains open.

> **Connector progress 2026-12-16:** Added shared immutable connector contracts,
> typed value encoding, sanitized errors and locked dependencies. Added internal
> SQLite and DuckDB connectors and a grant-checked registry for explicitly
> configured local fixtures only. SQLite discovery includes primary and foreign
> keys; both connectors support bounded read-only queries. DuckDB runs in a fresh
> subprocess with bounded output and a deadline, but this is **not** an OS sandbox:
> managed/untrusted sources and all production registry resolution remain disabled.
> DuckDB discovery does not yet include keys or views, worker tree-kill and real
> sandbox tests are outstanding. An internal Oracle connector now supports
> read-only transactions, named binds, deadlines and schema-bound column discovery;
> mock-driver tests pass, but key discovery, real numeric fidelity, connection-time
> bounds, cancellation and live Oracle acceptance remain unverified. Oracle is not
> yet enabled in the registry. Focused connector, registry and migration tests pass.
> Next: complete and validate isolation and Oracle behavior, then integrate
> catalog/query services.

> **Execution update 2026-12-16 (partial; task remains open):** Source queries now
> join current `Membership`, and `GET /api/sources` exposes authorized active
> sources without connection references; overlapping grants are deduplicated.
> Verified by `tests/test_scope_guards.py` and `tests/test_sources_api.py`, and
> the full backend suite (113 passed). The endpoint currently returns only
> `id`, `kind`, `alias`, and `display_name`; planned availability, epoch and
> isolation reporting depend on the not-yet-implemented connector registry.
> M2 constraints, connectors, registry, isolation gate and the remaining task
> acceptance criteria are **not complete**. Add SQLite to the shared connector
> interface alongside DuckDB and Oracle when implementing the registry.

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan step-by-step. Check boxes only after each step's verification command passes.

**Goal:** Fix M1's known `source_grants` integrity defects in migration M2, implement the simplified `Connector` contract and `ConnectorRegistry`, build the one-shot JSON-based DuckDB worker with enforced OS isolation boundaries (and explicit `fixture_only` Windows fallback), implement the direct `python-oracledb` Thin connector (verified with a mock driver), and expose `GET /api/sources`.

**Architecture:** One `Connector` protocol serves both `DuckDBConnector` and `OracleConnector` (`discover`, `execute_readonly`, `probe`, `cancel`, `close`), resolved solely through `ConnectorRegistry.resolve(scope, source_id, session)` backed by `SourceRepository`. DuckDB queries run in a fresh one-shot subprocess receiving one bounded JSON request via stdin and returning one bounded JSON response via stdout (no binary RPC framing, no multiplexed daemon, no `SnapshotToken` hierarchy). Oracle queries run through `python-oracledb` with monotonic deadlines, named binds, read-only transactions, and strict cleanup.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, PostgreSQL 16, `duckdb`, `python-oracledb`, `sqlglot`, `pyyaml`, `pytest` + `psutil`.

**Spec:** [`QueryBOT_MVP_Implementation_Plan.md`](QueryBOT_MVP_Implementation_Plan.md) §1.1, §2.2, §3.1, §5.1, §10, §11, §12.

---

## Global Constraints

- Preserve `task01.md`, M1 (`0001_m1_identity_source.py`), `RequestScope`, OIDC/fixture auth, `app/persistence/` ORM layout (ADR-0002), and existing 100 backend tests.
- Never edit published migration `0001_m1_identity_source.py`; all schema changes append to the serialized Alembic chain (`0002_m2_grant_integrity.py`). Do not rename existing indexes cosmetically.
- Out-of-scope/inactive/revoked source IDs always return `404 NOT_FOUND`, never `403` with existence disclosure.
- No secrets, DSNs, passwords, raw SQL, binds, or result rows in HTTP errors, logs (`log_event`), or database columns (`sources.connection_ref` holds a server-side alias key or `"managed"` only).
- **No custom binary RPC framing, no multiplexed daemon, no `SnapshotToken` hierarchy, no plugin registry.**
- SQL parser is defense in depth, not a security sandbox: DuckDB lockdown settings (`enable_external_access=false`, `autoinstall_known_extensions=false`, `autoload_known_extensions=false`, `lock_configuration=true`) and OS/container isolation are independent controls.
- On hosts without POSIX/container isolation (such as Windows dev), `worker_isolated` is explicitly `false`; untrusted uploads/queries are disabled unless `allow_unisolated_worker=true` in `local`/`test`, and POSIX sandbox tests are recorded `SKIPPED`/`BLOCKED`, never `PASS`. Live Oracle tests without credentials are recorded `BLOCKED`.

## Review Focus

1. **Duplicate or malformed `source_grants` rows before M2 upgrade:** Migration M2 must safely deduplicate identical `workspace` grants `(source_id, grant_epoch)` and fail clearly if corrupt `user`/`workspace` rows violate the new pairing before creating constraints.
2. **Semicolons inside string literals vs stacked statements:** DuckDB `connection.execute()` accepts stacked statements (`SELECT 1; DROP TABLE ...`); single-statement enforcement must parse with `sqlglot` (`duckdb` dialect) so `SELECT ';' AS semi` succeeds while stacked statements fail with `SQL_POLICY`.
3. **DuckDB `more_rows_detected` vs `exact_complete`:** Requesting `max_rows + 1` rows lets the worker report `truncated=False` when exactly `max_rows` rows exist (`more_rows_status="exact_complete"`) and `truncated=True, truncation_reason="row_cap"` only when row `max_rows + 1` is actually observed.
4. **Monotonic deadline across acquire + execute + fetch:** Oracle `call_timeout` applies per round trip, not per call; remaining monotonic time must shrink before execute and fetch, and DuckDB parent timeout must kill the entire process tree and remove scratch even when the child hangs in C++.
5. **Typed JSON fidelity without JS precision loss:** Large integers (`abs(v) > 9_007_199_254_740_991`) and `Decimal` values must serialize across worker/connector outputs without silent float truncation, and duplicate SQL aliases (`SELECT 1 AS c, 2 AS c`) must stay distinguishable by column `ordinal`.

---

## 1. Objective & Expected Outcome

Deliver the connectivity and execution isolation foundation of Phase 2:

1. **M2 Grant Integrity (`0002_m2_grant_integrity.py`):** Enforce `(subject_kind='workspace' AND subject_id IS NULL) OR (subject_kind='user' AND subject_id IS NOT NULL)`, prevent duplicate workspace grants per `(source_id, grant_epoch)`, link `subject_id` to `users` and workspace `memberships`, and reinforce `SourceRepository._authorized_query`.
2. **Connector Contract & Registry:** Typed `ObjectMeta`, `ColumnMeta`, `ForeignKeyMeta`, `QueryRequest`, `QueryResult`, `ProbeResult`, `Connector` protocol, sanitized `ConnectorError`, and `ConnectorRegistry.resolve(...)` supporting server-configured Oracle aliases and managed/fixture DuckDB sources.
3. **One-Shot Isolated DuckDB Worker:** Simple JSON stdin/stdout subprocess executing `discover` and `execute` with locked-down read-only DuckDB, `sqlglot` single-statement enforcement, bounded chunks/bytes, out-of-band tree kill on timeout/cancel, and POSIX `setrlimit` / container boundary checks.
4. **Direct Oracle Connector:** `python-oracledb` Thin-mode connector with `OracleDriver` protocol for mocking, read-only transaction, validated session schema/timezone, named binds, monotonic deadline, dictionary discovery (`ALL_*` with discrete `:owner_N` binds), and strict cleanup.
5. **Source Listing API:** `GET /api/sources` returning authorized active sources without leaking `connection_ref` internals, DSNs, or paths.

**Expected outcome:** An authorized caller can list sources via `GET /api/sources`, resolve a DuckDB fixture source or mocked Oracle source via `ConnectorRegistry.resolve`, discover its `ObjectMeta` schema, execute a bound read-only query (`COUNT` of November 2026 alerts = `6`), cancel/timeout cleanly, and enforce isolation/error boundaries.

---

## 2. Existing Implementation Relevant to This Task

Verified in repository at HEAD `e9ac0c7`:
- `backend/pyproject.toml`: Python `>=3.12`, FastAPI, SQLAlchemy `>=2.0.36`, `psycopg[binary]`, Alembic, PyJWT; dev deps include `pytest`, `pgserver`, `psutil`, `openpyxl`. Runtime does **not** yet include `duckdb`, `python-oracledb`, `sqlglot`, or `pyyaml`.
- `backend/app/settings.py`: Already defines `source_config_path = "config/sources.yaml"`, `allow_unisolated_worker = False`, `worker_memory_limit = "512MB"`, `worker_threads = 2`, `worker_cpu_seconds = 30`, `worker_max_open_files = 128`, `worker_max_procs = 8`, `worker_rpc_timeout_seconds = 20`, `oracle_pool_max = 4`, `oracle_pool_wait_seconds = 5`, `duckdb_chunk_rows = 1_000`, `data_root = "data/sources"`, `result_max_rows = 10_000`, `result_max_bytes = 10_485_760`, `query_timeout_seconds = 15`. `staging`/`prod` validator rejects `allow_unisolated_worker=True`.
- `backend/app/persistence/models.py` & `0001_m1_identity_source.py`: Defines `Workspace`, `User`, `Membership`, `Source`, `SourceGrant`. `SourceGrant` currently lacks `subject_kind`/`subject_id` pairing `CHECK`, `subject_id` FK, and partial unique index on workspace grants.
- `backend/app/persistence/repositories.py`: `SourceRepository.list_authorized`, `get_authorized`, `bump_grant_epoch`, `deactivate`. `_authorized_query` checks `Source` + `SourceGrant` without joining `Membership`.
- `backend/app/contracts/errors.py`: `ErrorCode` currently has `UNAUTHENTICATED`, `FORBIDDEN`, `NOT_FOUND`, `INVALID_ARGS`, `CONFLICT`, `AMBIGUOUS`, `STALE_CATALOG`, `INTERNAL`.
- `backend/app/contracts/scope.py`: Frozen `RequestScope` with `user_id`, `workspace_id`, `roles`, `auth_kind`, `grant_epoch`, `with_grant_epoch(...)`.
- `backend/app/auth.py`: `get_scope`, `require_workspace_member`, `require_data_owner`, `require_source_access`.
- `backend/app/routes/health.py`: `worker_isolated(settings)` currently checks `os.name == "posix" and not settings.allow_unisolated_worker`; `/api/readyz` returns `503` outside `local`/`test` when `not isolated`.
- `backend/app/main.py`: `create_app(settings)` mounts `health_router` and `me_router` under `/api`. No lifespan startup/shutdown hooks yet.
- `fixtures/alerts/alerts.csv` & `oracle_setup.sql`: Deterministic 10-row alert dataset (`0001`..`0010`, `0004`..`0009` in November 2026 = `6`) and `ALERT_APP` schema.

---

## 3. Dependencies

- **Depends on:** `task01.md` (complete).
- **Unblocks:** `task03.md` (catalog discovery & CSV/XLSX ingestion), `task04.md` (SQLGlot policy, query execution service, result storage, pagination, Excel export).
- **New runtime dependencies in `backend/pyproject.toml`:**
  - `duckdb>=1.1`
  - `oracledb>=2.5`
  - `sqlglot>=25.0`
  - `pyyaml>=6.0`
  (Run `uv lock && uv sync --locked` after editing `backend/pyproject.toml`.)

---

## 4. In-Scope and Out-of-Scope Functionality

### In Scope
- Migration **M2** (`0002_m2_grant_integrity.py`) fixing `source_grants` pairing, deduplication of identical workspace grants, partial unique index, and user/membership FKs.
- `ErrorCode` additions (`SOURCE_UNAVAILABLE`, `SQL_POLICY`, `SQL_SYNTAX`, `SQL_TIMEOUT`, `QUERY_CAP`, `CANCELLED`).
- `backend/app/connectors/`: `base.py`, `errors.py`, `types.py` (typed value encoding/decoding), `registry.py`, `duckdb.py`, `oracle.py`, `duckdb_worker/` (`limits.py`, `worker.py`, `runner.py`).
- `backend/config/sources.example.yaml` (documented server-side Oracle aliases + optional `fixture_only` DuckDB alias; no secrets).
- `backend/app/routes/sources.py` (`GET /api/sources`), lifespan policy check (`assert_worker_policy`), and `worker_isolated` integration in `routes/health.py`.
- `tests/fixtures` helper building a test DuckDB file from `fixtures/alerts/alerts.csv`, mocked `OracleDriver` for unit/contract tests, and isolation negative suite.

### Out of Scope
- Catalog revision tables (`catalog_revisions`, etc.) and search/refresh endpoints → `task03.md`.
- CSV/XLSX upload staging, preview, confirm, materialization → `task03.md`.
- Full SQLGlot AST table/catalog allowlisting, `query_results` persistence, pagination, XLSX export → `task04.md`.
- Public query execution HTTP endpoint (MVP has no raw SQL endpoint).
- Live Oracle verification (external gate; remains `BLOCKED` until credentials exist).

---

## 5. Files & Functions to Create or Modify

### File Map & Interfaces

| Path | Action | Responsibility |
|---|---|---|
| `backend/pyproject.toml` & `backend/uv.lock` | Modify | Add `duckdb`, `oracledb`, `sqlglot`, `pyyaml` |
| `backend/alembic/versions/0002_m2_grant_integrity.py` | Create | M2 grant integrity migration (`down_revision = "0001_m1_identity_source"`) |
| `backend/app/persistence/models.py` | Modify | Update `SourceGrant` constraints/FKs to match M2 |
| `backend/app/persistence/repositories.py` | Modify | Join `Membership` in `SourceRepository._authorized_query` |
| `backend/app/contracts/errors.py` | Modify | Add `SOURCE_UNAVAILABLE`, `SQL_POLICY`, `SQL_SYNTAX`, `SQL_TIMEOUT`, `QUERY_CAP`, `CANCELLED` + `DEFAULT_STATUS` |
| `backend/app/settings.py` & `.env.example` | Modify | Add `worker_ipc_max_bytes: int = 16_777_216` (16 MiB > 10 MiB result cap), `fixture_only_mode: bool = False` |
| `backend/app/connectors/__init__.py` | Create | Re-exports `Connector`, `ConnectorError`, `ConnectorRegistry`, `Dialect`, `ObjectMeta`, `QueryRequest`, `QueryResult` |
| `backend/app/connectors/base.py` | Create | `Dialect`, `LOGICAL_TYPES`, `ColumnMeta`, `ForeignKeyMeta`, `ObjectMeta`, `QueryRequest`, `QueryResult`, `ProbeResult`, `Connector` protocol |
| `backend/app/connectors/types.py` | Create | `encode_cell(value, logical_type)`, `decode_cell(raw, logical_type)`, `measure_row_bytes(row)`, `normalize_identifier(name)` |
| `backend/app/connectors/errors.py` | Create | `ConnectorError`, `map_oracle_error(exc)`, `map_duckdb_error(exc)` |
| `backend/app/connectors/duckdb_worker/__init__.py` | Create | Package marker |
| `backend/app/connectors/duckdb_worker/limits.py` | Create | `is_isolation_available()`, `apply_posix_limits(...)`, `assert_worker_policy(settings)`, `can_run_untrusted_duckdb(settings)` |
| `backend/app/connectors/duckdb_worker/worker.py` | Create | One-shot isolated DuckDB CLI (`python -I -m app.connectors.duckdb_worker.worker`) |
| `backend/app/connectors/duckdb_worker/runner.py` | Create | `DuckDBJobRunner`: spawns one-shot process, bounded stdin/stdout JSON, monotonic deadline kill, out-of-band `cancel(execution_id)`, scratch cleanup |
| `backend/app/connectors/duckdb.py` | Create | `DuckDBConnector`: `probe`, `discover`, `execute_readonly`, `cancel`, `close` |
| `backend/app/connectors/oracle.py` | Create | `OracleDriver` protocol, `OracleConnector`: Thin mode, `probe`, `discover`, `execute_readonly`, `cancel`, `close` |
| `backend/app/connectors/registry.py` | Create | `OracleAliasConfig`, `FixtureDuckDBConfig`, `SourceConfigSet`, `load_source_config(path)`, `ResolvedSource`, `ConnectorRegistry` |
| `backend/config/sources.example.yaml` | Create | Documented source alias config template (no secrets) |
| `backend/app/routes/sources.py` | Create | `GET /api/sources` |
| `backend/app/routes/__init__.py` | Modify | Export `sources_router` |
| `backend/app/routes/health.py` | Modify | Wire `worker_isolated(settings)` to `limits.is_isolation_available() and not settings.allow_unisolated_worker` |
| `backend/app/main.py` | Modify | Add lifespan running `assert_worker_policy(resolved)` + `dispose_engines()` on shutdown; mount `sources_router` |
| `.gitignore` | Modify | Ignore `backend/config/sources.yaml`, `data/` |

### Cross-Task Interfaces

- **Consumes from `task01.md`:**
  - `RequestScope`, `Role`, `SourceKind`, `AppError`, `ErrorCode`, `Settings`, `SourceRepository`, `require_workspace_member`, `require_source_access`, `log_event`, `transaction`
- **Produces for `task03.md` and `task04.md`:**
  - `Dialect`, `ColumnMeta`, `ForeignKeyMeta`, `ObjectMeta`, `QueryRequest`, `QueryResult`, `ProbeResult`, `Connector` (`app/connectors/base.py`)
  - `ConnectorError` (`app/connectors/errors.py`)
  - `encode_cell`, `decode_cell`, `normalize_identifier` (`app/connectors/types.py`)
  - `ConnectorRegistry.resolve(scope: RequestScope, source_id: UUID, session: Session, *, expected_grant_epoch: int | None = None) -> ResolvedSource` (`app/connectors/registry.py`) where `ResolvedSource` holds `source: Source`, `connector: Connector`, `allowed_schemas: tuple[str, ...] | None`, `grant_epoch: int`
  - `is_isolation_available()`, `can_run_untrusted_duckdb(settings)` (`app/connectors/duckdb_worker/limits.py`)
  - `kill_process_tree(pid: int)` / `run_one_shot_python(...)` helper (reusable by `task03.md`'s ingestion worker without building an RPC protocol)

---

## 6. Detailed Implementation Behavior

### Step 1: Migration M2 — Grant Integrity (`0002_m2_grant_integrity.py`)
1. **Pre-check & deduplication inside `upgrade()`:**
   - First verify no invalid `user` grants have `subject_id IS NULL` and no `workspace` grants have `subject_id IS NOT NULL`; raise `RuntimeError` naming count if corrupt rows exist.
   - Deduplicate identical `workspace` grants per `(source_id, grant_epoch)` keeping the earliest row `(created_at ASC, id ASC)`:
     ```sql
     DELETE FROM source_grants sg
     WHERE sg.subject_kind = 'workspace'
       AND sg.id NOT IN (
         SELECT DISTINCT ON (source_id, grant_epoch) id
         FROM source_grants
         WHERE subject_kind = 'workspace'
         ORDER BY source_id, grant_epoch, created_at ASC, id ASC
       );
     ```
   - Verify no `user` grant points to a nonexistent `users.id` or non-member `(workspace_id, subject_id)`; raise clearly if found.
2. **Constraints added in `upgrade()`:**
   - `ck_source_grants_subject_pairing`: `(subject_kind = 'workspace' AND subject_id IS NULL) OR (subject_kind = 'user' AND subject_id IS NOT NULL)`
   - Partial unique index `uq_source_grants_workspace_epoch` on `source_grants (source_id, grant_epoch)` with `postgresql_where=sa.text("subject_kind = 'workspace'")`
   - `fk_source_grants_subject_id_users`: `subject_id -> users(id)` `ON DELETE CASCADE`
   - `fk_source_grants_workspace_member`: `(workspace_id, subject_id) -> memberships(workspace_id, user_id)` `ON DELETE CASCADE` (PostgreSQL `MATCH SIMPLE` skips check when `subject_id IS NULL`, and enforces valid workspace membership when `subject_kind = 'user'`).
3. **`downgrade()`:** Drop the two FKs, the partial unique index, and `ck_source_grants_subject_pairing`.
4. **`SourceRepository._authorized_query`:** Add `.join(Membership, (Membership.workspace_id == Source.workspace_id) & (Membership.user_id == user_id))` so direct callers also enforce active membership.

### Step 2: Error Vocabulary, Types & Connector Contract
1. **`ErrorCode` additions & status map:**
   - `SOURCE_UNAVAILABLE` → `503`
   - `SQL_POLICY` → `422`
   - `SQL_SYNTAX` → `422`
   - `SQL_TIMEOUT` → `504`
   - `QUERY_CAP` → `422`
   - `CANCELLED` → `409`
2. **Typed values (`connectors/types.py`):**
   - Supported `logical_type` values: `"null"`, `"boolean"`, `"integer"`, `"decimal"`, `"float"`, `"string"`, `"date"`, `"timestamp"`, `"timestamptz"`.
   - `encode_cell(value, logical_type)`:
     - `None` → `None`
     - `Decimal` → `str(value)` (exact, never float)
     - `int` with `abs(value) > 9_007_199_254_740_991` (JS `Number.MAX_SAFE_INTEGER`) → `str(value)` (with `logical_type="integer"`)
     - `date`/`datetime` → `.isoformat()`
     - `bytes`/`bytearray`/`memoryview` → raise `ConnectorError(ErrorCode.INVALID_ARGS, "binary/LOB column value is not supported")`
   - `measure_row_bytes(encoded_row) -> int`: `len(json.dumps(encoded_row, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))` — consistent across worker and query service.
3. **`Connector` contract (`connectors/base.py`):**
   - `ColumnMeta(name, canonical_name, logical_type, native_type, nullable, ordinal, comment=None, precision=None, scale=None)`
   - `QueryRequest(execution_id, sql, binds, deadline, max_rows, max_bytes)` (`deadline` is `float` from `time.monotonic()`).
   - `QueryResult(columns, rows, saved_row_count, saved_byte_count, more_rows_detected, truncated, truncation_reason, more_rows_status, duration_ms)`.
   - Column `ordinal` is 0-based positional index; `canonical_name` is normalized (`re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_") or f"col_{ordinal}"`, deduplicated with `_1`, `_2` suffix within an object), while `name` preserves the exact physical identifier.

### Step 3: One-Shot Isolated DuckDB Worker & Isolation Policy
1. **`limits.py`:**
   - `is_isolation_available() -> bool`: returns `True` iff `os.name == "posix"` and `resource` is importable and either process runs non-root (`os.geteuid() != 0`) or explicit container isolation marker/rlimits apply. Returns `False` on Windows (`win32`).
   - `assert_worker_policy(settings: Settings) -> None`: if `not settings.is_local` and (`not is_isolation_available()` or `settings.allow_unisolated_worker`), raise `RuntimeError("worker isolation is required outside local/test")`.
   - `can_run_untrusted_duckdb(settings: Settings) -> bool`: returns `True` iff `is_isolation_available()` or (`settings.is_local` and `settings.allow_unisolated_worker`).
   - `apply_posix_limits(memory_limit: str, cpu_seconds: int, max_open_files: int, max_procs: int)`: called **inside the child worker process** at startup (not via `preexec_fn` in threaded FastAPI!) using `resource.setrlimit` for `RLIMIT_AS`, `RLIMIT_CPU`, `RLIMIT_NOFILE`, and `RLIMIT_NPROC` when available.
2. **One-shot worker (`worker.py`):**
   - Executed via `python -I -m app.connectors.duckdb_worker.worker`.
   - Applies OS limits immediately on POSIX before opening DuckDB.
   - Reads one JSON request from `sys.stdin` capped at `1 MiB` (`{"op": "discover" | "execute", ...}`).
   - For `"execute"`: parses `sql` with `sqlglot.parse(sql, read="duckdb")`; rejects empty, multi-statement, or non-`Select` (including `Attach`, `Copy`, `Set`, `Pragma`, `Command`, `Create`, `Drop`, `Insert`, `Update`, `Delete`, `Merge`, external table functions `read_csv`/`read_parquet`/`read_json`/`httpfs`/`sqlite_attach`) with `SQL_POLICY` or `SQL_SYNTAX`. Allows valid semicolons inside string literals.
   - Opens `duckdb.connect(database=path, read_only=True)`.
   - Executes DuckDB lockdown statements before any user SQL and verifies `lock_configuration`:
     - `SET enable_external_access = false;`
     - `SET autoinstall_known_extensions = false;`
     - `SET autoload_known_extensions = false;`
     - `SET memory_limit = '<validated_limit>';`
     - `SET threads = <int>;`
     - `SET temp_directory = '<quoted_scratch_dir>';`
     - `SET lock_configuration = true;` (verify exact syntax against pinned `duckdb` version during Step 4!)
   - For `"discover"`: queries `duckdb_tables()`, `duckdb_views()`, `duckdb_columns()`, `duckdb_constraints()` and serializes `ObjectMeta` list as JSON.
   - For `"execute"`: runs parameterized `conn.execute(sql, binds)` (`$param` binds), fetches in chunks of `chunk_rows` up to `max_rows + 1` rows:
     - Tracks `encoded_bytes` row by row against `max_bytes` and `ipc_max_bytes` (`settings.worker_ipc_max_bytes`, default 16 MiB so a 10 MiB result fits comfortably with JSON envelope overhead).
     - If row `max_rows + 1` exists → stops, sets `more_rows_detected=True`, `truncated=True`, `truncation_reason="row_cap"`, `more_rows_status="truncated_more_rows"`.
     - If adding row exceeds `max_bytes` → stops before appending that row, sets `more_rows_detected=True`, `truncated=True`, `truncation_reason="byte_cap"`, `more_rows_status="truncated_more_rows"`.
     - If cursor exhausted at `<= max_rows` → `more_rows_detected=False`, `truncated=False`, `truncation_reason=None`, `more_rows_status="exact_complete"`.
   - Writes one JSON line to `stdout` and exits `0`. Errors write `{"ok": false, "code": ..., "detail": ...}` (sanitized, no SQL/rows/paths) and exit `1`.
3. **Parent runner (`runner.py`):**
   - Creates per-job scratch directory via `tempfile.mkdtemp(prefix="qb-duckdb-")`.
   - Builds minimal environment allowlist: only `PATH`, `SYSTEMROOT` (Windows), `TMP`/`TEMP` (pointing to per-job scratch!), and `PYTHONUTF8=1`. **Never passes `QB_*`, `ORACLE_*`, or provider env vars.**
   - Registers active `execution_id -> Popen` in a thread-safe map so `cancel(execution_id)` kills the process tree out-of-band (`os.killpg` on POSIX, `taskkill /F /T /PID` on Windows) and marks it cancelled.
   - Bounded stdout (`max_ipc_bytes`) and stderr (`64 KiB`) reading enforced against `request.deadline`; on timeout kills process tree, reaps zombie, removes scratch directory in `finally`, distinguishes `CANCELLED` vs `SQL_TIMEOUT`.

### Step 4: Direct Oracle Connector (`oracle.py`)
- Accepts `OracleAliasConfig` + injectable `OracleDriver` (`oracledb` by default, mocked in tests) + `environ` mapping.
- Reads password lazily via `environ.get(config.password_env)` — if missing/empty, raises `ConnectorError(ErrorCode.SOURCE_UNAVAILABLE, "oracle credentials unavailable")` with zero driver calls. Never logs/echoes password or DSN.
- `probe(deadline)` / `discover(deadline)` / `execute_readonly(request)`:
  - Acquires connection (direct `driver.connect(...)` or source-scoped pool if `oracle_pool_max > 1`, closed on `connector.close()`).
  - Computes remaining ms from `deadline - time.monotonic()`; raises `SQL_TIMEOUT` if `<= 0`; sets `conn.call_timeout = max(1, int(remaining * 1000))`.
  - Sets `conn.outputtypehandler` or `fetch_decimals` so Oracle `NUMBER` returns `Decimal` / `int` accurately.
  - Validates `config.current_schema` (strict identifier regex `^[A-Za-z_][A-Za-z0-9_$#]*$`) and `config.session_timezone` (`^[A-Za-z0-9_/+:-]+$`) before issuing `ALTER SESSION SET CURRENT_SCHEMA = ...` / `ALTER SESSION SET TIME_ZONE = '...'` and `SET TRANSACTION READ ONLY`.
  - Tracks active `(execution_id -> conn)` for `cancel(execution_id)` calling `conn.cancel()`.
  - `discover(deadline)`: queries `ALL_TABLES`, `ALL_VIEWS`, `ALL_TAB_COLUMNS`, `ALL_TAB_COMMENTS`, `ALL_COL_COMMENTS`, `ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS` using **separate named bind placeholders** `:owner_0, :owner_1, ...` for `config.allowed_schemas` (never string-interpolated schema names, never single list bind). Preserves composite PK/FK column order by `POSITION`.
  - `execute_readonly(request)`: binds parameters by name (`:param`), fetches in chunks up to `max_rows + 1` checking remaining deadline and `max_bytes` before each chunk, maps Oracle empty string `""` consistently as `None`/documented Oracle semantics, closes cursor and returns/closes connection in `finally` (resets transaction state before pool return).
  - Never retries uncertain executions automatically.

### Step 5: Source Registry & `GET /api/sources`
- `backend/config/sources.example.yaml`: defines schema (`sources: {<alias>: {kind, dsn, user, password_env, allowed_schemas, current_schema, session_timezone}}` for Oracle; optional `{kind: duckdb, database_path, fixture_only: true}` for local synthetic fixture). Loader uses `yaml.safe_load`, rejects unknown keys, rejects raw `password` key, rejects relative/missing `allowed_schemas` on Oracle aliases.
- `ConnectorRegistry.resolve(scope, source_id, session, *, expected_grant_epoch=None)`:
  1. `SourceRepository.get_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id, source_id=source_id)` → `404 NOT_FOUND` if None.
  2. If `expected_grant_epoch is not None` and `source.grant_epoch != expected_grant_epoch` → `AppError(ErrorCode.CONFLICT, "source grant changed")`.
  3. If `source.kind == "oracle"`: look up `source.connection_ref` in loaded aliases (`kind == "oracle"`), else `SOURCE_UNAVAILABLE`.
  4. If `source.kind == "duckdb"`:
     - If `source.connection_ref == "managed"`: compute `(Path(settings.data_root).resolve() / str(source.id) / "data.duckdb")`, verify `is_relative_to(data_root.resolve())` and file exists (not a symlink escaping root), enforce `can_run_untrusted_duckdb(settings)` (else `SOURCE_UNAVAILABLE`).
     - Else look up `source.connection_ref` in loaded `fixture_only` DuckDB aliases (only legal when `settings.is_local`, else `SOURCE_UNAVAILABLE`).
  5. Return `ResolvedSource(source=source, connector=connector, allowed_schemas=..., grant_epoch=source.grant_epoch)`.
- `GET /api/sources`: requires `get_scope` + `require_workspace_member(scope)`. Returns `list[SourceSummary]` (`id`, `kind`, `alias`, `display_name`, `active`, `grant_epoch`, `availability`: `"available" | "isolation_required" | "unconfigured"`). Never exposes `connection_ref`, `dsn`, `password_env`, or filesystem path.

---

## 7. Integration Requirements

- `main.py` lifespan calls `assert_worker_policy(settings)` on startup (fails fast in `staging`/`prod` if isolation missing or `allow_unisolated_worker=True`) and `dispose_engines()` on shutdown.
- `/api/readyz` uses `limits.is_isolation_available() and not settings.allow_unisolated_worker` for `worker_isolated`.
- `task03.md` will reuse `Connector`, `ObjectMeta`, `ConnectorRegistry.resolve`, and the one-shot subprocess runner/tree-killer without changing `Connector` signatures.
- `task04.md` will call `ConnectorRegistry.resolve` + `connector.execute_readonly(QueryRequest(...))` and persist `QueryResult`.

---

## 8. Failure Scenarios

| Failure | Required Behavior |
|---|---|
| Invalid/duplicate M2 grant data during migration | Deduplicate identical workspace grants safely; fail clearly if non-null workspace `subject_id` or missing user/membership exists |
| Foreign/inactive/revoked source ID | `404 NOT_FOUND`, zero existence disclosure |
| Missing Oracle `password_env` or bad alias | `503 SOURCE_UNAVAILABLE`, zero driver calls, never echo alias/env name |
| DuckDB external access / `ATTACH` / `COPY` / `INSTALL` / stacked SQL | Rejected as `422 SQL_POLICY` (and blocked at DuckDB level too); no file created, no network call |
| Runaway DuckDB query past `deadline` | Parent kills worker process tree, reaps child, removes scratch, raises `504 SQL_TIMEOUT` |
| Out-of-band `cancel(execution_id)` | Kills active worker / calls `conn.cancel()`, cleans scratch, raises `409 CANCELLED` |
| Untrusted DuckDB query on non-isolated host (`allow_unisolated_worker=False`) | `503 SOURCE_UNAVAILABLE`; fixture-only DuckDB source still allowed in `local`/`test` |
| Oracle driver exception (`ORA-00942`, `ORA-01013`, `ORA-12170`, etc.) | Mapped to `FORBIDDEN` / `CANCELLED` / `SOURCE_UNAVAILABLE` with sanitized code only; connection closed in `finally` |

---

## 9. Security Considerations

- **No secrets in worker env:** Child DuckDB process receives only `PATH`, `SYSTEMROOT`, isolated `TMP`/`TEMP`, `PYTHONUTF8`. Test explicitly asserts `QB_DATABASE_URL`, `ORACLE_*`, and `OPENAI_*`/`ANTHROPIC_*` are absent from worker `os.environ`.
- **No path traversal / symlink escape:** Managed DuckDB path is constructed strictly from `data_root / str(source.id) / "data.duckdb"` and verified via `Path.resolve().is_relative_to(...)` and `not path.is_symlink()`.
- **No SQL/row leakage in logs or errors:** `ConnectorError` and `log_event` never include SQL text, binds, or rows. Worker stderr is bounded (64 KiB) and logged at `DEBUG` with sanitized summary only.
- **No DDL/DML binds or dynamic identifiers in Oracle:** Session schema/timezone validated by strict allowlist regex; `ALL_*` schema filter uses generated `:owner_0, :owner_1` bind placeholders.

---

## 10. Testing Requirements

### Bite-Sized Implementation & TDD Steps

- [ ] **Step 1: Migration M2 + ORM/Repository fixes**
  - Write failing tests in `backend/tests/test_migrations.py` (`test_m2_rejects_workspace_grant_with_subject_id`, `test_m2_rejects_user_grant_with_null_subject_id`, `test_m2_rejects_duplicate_workspace_grant`, `test_m2_rejects_user_grant_for_non_member`, `test_m2_deduplicates_workspace_grants_on_upgrade`).
  - Run `uv run pytest tests/test_migrations.py -q` → observe FAIL.
  - Create `backend/alembic/versions/0002_m2_grant_integrity.py`, update `SourceGrant` in `models.py` and `SourceRepository._authorized_query` in `repositories.py`.
  - Run `uv run pytest tests/test_migrations.py tests/test_scope_guards.py -q` → PASS (including `upgrade -> downgrade -> upgrade` stability).
  - Commit: `feat(db): add M2 source grant integrity constraints and deduplication`.

- [ ] **Step 2: Add dependencies, ErrorCodes, and Connector contract/types**
  - Add `duckdb`, `oracledb`, `sqlglot`, `pyyaml` to `backend/pyproject.toml`; run `uv lock && uv sync --locked`.
  - Update `contracts/errors.py`, `settings.py`, `.env.example`; create `connectors/base.py`, `connectors/types.py`, `connectors/errors.py`.
  - Write failing tests in `backend/tests/connectors/test_contract.py` (`test_dataclasses_frozen`, `test_large_int_and_decimal_tagged_safely`, `test_binary_value_rejected`, `test_error_mapping_sanitizes_ora_detail`).
  - Implement and run `uv run pytest tests/connectors/test_contract.py tests/test_settings.py -q` → PASS.
  - Commit: `feat(connectors): add connector contract, typed cell encoding and error mapping`.

- [ ] **Step 3: One-shot isolated DuckDB worker (`limits.py`, `worker.py`, `runner.py`)**
  - Write helper in `backend/tests/connectors/conftest.py` to build a test DuckDB file from `fixtures/alerts/alerts.csv` (preserving `"Alert ID"` as `VARCHAR`, `"Alert Time"` as `TIMESTAMPTZ`).
  - Write failing tests in `backend/tests/connectors/test_duckdb_isolation.py`:
    - `test_worker_env_has_no_secrets`
    - `test_external_access_disabled_and_locked`
    - `test_stacked_statements_and_dml_rejected_while_literal_semicolon_allowed`
    - `test_install_extension_attach_http_and_copy_to_denied`
    - `test_runaway_query_killed_and_scratch_cleaned` (`psutil` verifies no orphan worker process)
    - `test_posix_sandbox_blocks_host_file_and_network` (`@pytest.mark.skipif(not is_isolation_available(), reason="BLOCKED: POSIX isolation unavailable on win32")` — tests real unprivileged read of `/etc/passwd` + real `socket.socket().connect(...)` inside worker on Linux!)
  - Implement `limits.py`, `worker.py`, `runner.py`.
  - Run `uv run pytest tests/connectors/test_duckdb_isolation.py -q` → PASS (with POSIX-only sandbox test explicitly `SKIPPED` on Windows).
  - Commit: `feat(connectors): add one-shot JSON DuckDB worker with timeout kill and lockdown`.

- [ ] **Step 4: `DuckDBConnector` + fixture acceptance**
  - Write failing tests in `backend/tests/connectors/test_duckdb_connector.py`:
    - `test_discover_alerts_fixture_schema` (1 table, 5 columns, `"Alert ID"` physical name preserved)
    - `test_november_alerts_count_is_6_with_binds` (half-open `[2026-11-01T00:00:00+05:30, 2026-12-01T00:00:00+05:30)`)
    - `test_duplicate_column_aliases_keep_distinct_ordinals`
    - `test_exact_row_cap_not_marked_truncated` (6 rows with `max_rows=6` → `truncated=False, more_rows_status="exact_complete"`)
    - `test_row_cap_and_byte_cap_truncation` (`max_rows=2` of 6 → `truncated=True, truncation_reason="row_cap", more_rows_detected=True`)
    - `test_cancel_mid_execution_cleans_up`
  - Implement `backend/app/connectors/duckdb.py`.
  - Run `uv run pytest tests/connectors/test_duckdb_connector.py -q` → PASS.
  - Commit: `feat(connectors): implement DuckDBConnector over one-shot worker`.

- [ ] **Step 5: `OracleConnector` + mock driver tests**
  - Add realistic `FakeOracleDriver` in `backend/tests/connectors/conftest.py` (records SQL, binds, `call_timeout`, `current_schema`, `close` count, supports simulated `ORA-00942`/`ORA-01013`/`ORA-12170`, `cancel()`).
  - Write failing tests in `backend/tests/connectors/test_oracle_connector.py`:
    - `test_binds_by_name_and_read_only_transaction`
    - `test_monotonic_deadline_sets_bounded_call_timeout`
    - `test_discover_uses_discrete_owner_binds` (`:owner_0, :owner_1` for `allowed_schemas`, composite PK/FK order preserved)
    - `test_decimal_and_timestamp_fidelity`
    - `test_connection_closed_on_query_exception`
    - `test_missing_password_env_fails_before_driver_call`
    - `test_cancel_invokes_driver_cancel`
    - `test_contract_conformance[duckdb & oracle_mock]` in `test_contract.py`
  - Implement `backend/app/connectors/oracle.py`.
  - Run `uv run pytest tests/connectors/ -q` → PASS.
  - Commit: `feat(connectors): implement direct python-oracledb connector with mock suite`.

- [ ] **Step 6: `ConnectorRegistry`, `GET /api/sources`, and startup isolation gate**
  - Create `backend/config/sources.example.yaml`, `connectors/registry.py`, `routes/sources.py`; update `routes/health.py`, `main.py`, `.gitignore`.
  - Write failing tests in `backend/tests/connectors/test_registry.py` and `backend/tests/test_sources_api.py`:
    - `test_unknown_alias_and_kind_mismatch_return_source_unavailable`
    - `test_foreign_workspace_and_epoch_mismatch_denied`
    - `test_managed_duckdb_prevents_path_traversal`
    - `test_untrusted_duckdb_blocked_without_isolation_while_fixture_only_allowed_locally`
    - `test_sources_api_returns_only_authorized_sources_without_secrets`
    - `test_startup_refuses_prod_without_isolation`
  - Run `uv run pytest -q` (full backend suite) and `./scripts/ci.ps1` → exit 0.
  - Commit: `feat(sources): add ConnectorRegistry, GET /api/sources and isolation policy gate`.

---

## 11. Acceptance Criteria

- All 100 existing Task 01 tests continue to pass without modification to `0001_m1_identity_source.py`.
- Migration M2 upgrades cleanly from M1, downgrades back to M1, and enforces `subject_kind`/`subject_id` pairing, workspace grant uniqueness, and membership integrity.
- DuckDB fixture `COUNT` query for November 2026 returns `6` with binds; `0001` preserved as text; row/byte caps and duplicate column aliases handled accurately.
- Isolation negative tests prove no external file/network/extension access, stacked statements denied (`SQL_POLICY`), runaway query tree killed with zero orphan processes and scratch cleaned.
- Mock Oracle suite passes covering binds, deadline, discovery, decimals, cancellation, cleanup, and error sanitization.
- `GET /api/sources` returns authorized workspace sources only, with zero credential/path leakage.
- Explicit gate tracking:
  - **Linux/Container Sandbox Gate:** `BLOCKED` on Windows dev host (`test_posix_sandbox_blocks_host_file_and_network` skipped with explicit reason); must `PASS` on Linux CI/staging before accepting untrusted uploads.
  - **Live Oracle Gate:** `BLOCKED` until DBA reporting credentials exist.

---

## 12. Implementation Tracker

Legend: `T1` unit/service, `T2` DB/migration, `T3` API contract, `T4` integration/worker, `T5` CI/gate. `[x]` only after verification command passes.

| # | Step | Code | T1 | T2 | T3 | T4 | T5 | Done |
|---|---|---|---|---|---|---|---|---|
| 1 | Migration M2 grant integrity + repository check | [ ] | — | [ ] | — | — | — | |
| 2 | Deps, ErrorCodes, Connector contract & typed values | [ ] | [ ] | — | — | — | — | |
| 3 | One-shot DuckDB worker, runner & isolation policy | [ ] | [ ] | — | — | [ ] | — | |
| 4 | `DuckDBConnector` + fixture query behavior | [ ] | [ ] | — | — | [ ] | — | |
| 5 | `OracleConnector` + mock driver + conformance | [ ] | [ ] | — | — | [ ] | — | |
| 6 | `ConnectorRegistry`, `GET /api/sources`, startup gate | [ ] | [ ] | [ ] | [ ] | — | [ ] | |
