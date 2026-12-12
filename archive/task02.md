# TASK-02 — Source connectivity and isolation (Master Plan Phase 02)

**Master plan reference:** §3 (architecture, security invariants, storage), §5.1 (source registration/refresh/revocation), §5.3 (types, SQL safety), §6 Phase 02, §7 cases E01/E19/E21/E22/E25
**Task file status:** Planned — not implemented
**Created:** 2026-12-12
**Depends on:** `task01.md` (Settings, M1 `sources`/`source_grants`, `RequestScope`, `SourceRepository`, pytest harness, fixtures)
**Unblocks:** `task03.md` (catalog discovery + imports), `task04.md` (SQL policy + query service)

---

## 1. Goal

Put every data access behind one controlled connector contract, and build the isolation that makes executing generated SQL against untrusted imported data acceptable:

1. `Connector` protocol — `probe`, `discover`, `execute_readonly`, `cancel`, `snapshot`, `close` — with typed dialects, columns, and stable error codes.
2. A connector **registry** that resolves a source from server-side alias configuration. Neither the model nor the browser can supply a DSN, driver, path or worker identity.
3. An **isolated DuckDB worker** process: no network, no secrets, read-only source mount, bounded memory/CPU/PIDs/scratch, hard timeout kill, sanitized IPC.
4. A DuckDB connector that opens only the source-bound database file and returns typed, chunked results.
5. An Oracle connector built on `python-oracledb` with per-call deadline, pool lifecycle, read-only transaction, bind conversion, and full cleanup — tested against a **mock driver** so the suite runs with no live database.
6. `GET /api/sources` returning only authorized sources.

**Exit criterion (plan §6, Phase 02):** connector conformance, effective worker isolation, bound read queries, cancellation, resource cleanup; live Oracle outcome tracked separately as PASS/BLOCKED.

---

## 2. Scope

### In scope
- `backend/app/connectors/` package: `base.py`, `errors.py` (if split), `registry.py`, `duckdb.py`, `oracle.py`, `duckdb_worker/`.
- Server-side source configuration file (aliases only; secrets by environment variable reference).
- `GET /api/sources`.
- Mock Oracle driver for tests; DuckDB fixture built from `fixtures/alerts`.
- Isolation negative tests (file, network, extension, `COPY TO`, `ATTACH`, runaway kill).

### Out of scope
- Catalog storage (M2) and discovery persistence → `task03.md` (this task returns metadata objects but does not publish revisions).
- Import upload/preview/confirm (M3) → `task03.md`.
- SQL structural policy / SQLGlot validation → `task04.md`. **This task is the last line of defence, not the first**: `execute_readonly` still accepts a SQL string, so it is only called from the query service after policy validation.
- Result persistence, artifacts, exports → `task04.md`.
- Live Oracle acceptance run → external gate, executed in Phase 11.

### Constraints carried from the master plan
- “SQL parser is defence in depth, not a security sandbox.” Connector controls are mandatory regardless of parser outcome.
- “DuckDB separate unprivileged worker with no network, no secrets, read-only source mount, bounded scratch, OS limits, no external access/extensions.”
- “Revalidate effective source grants just before execution.”
- “No automatic SQL retry after uncertain execution.”
- “Verify effective controls with negative tests, not only configuration flags.”

---

## 3. Assumptions

| ID | Assumption | Basis |
|---|---|---|
| A-01 | `task01.md` is complete: `Settings`, `db.py`, `RequestScope`, `SourceRepository`, migrations M1, fixtures exist. | Task ordering |
| A-02 | Dev host is Windows; isolation primitives (`setrlimit`, network namespaces) are POSIX-only. | Environment |
| A-03 | Deployment target for isolated execution is a Linux container with a non-root user. | Plan §6 Phase 11 |
| A-04 | Oracle credentials are **not** available; all Oracle behaviour is verified against a mock driver. | Plan §6 Phase 02 “Mock Oracle where credentials are unavailable” |
| A-05 | The DuckDB database file for an imported source is created by `task03.md`; this task tests the connector against a fixture-built file. | Task ordering |
| A-06 | `python-oracledb` runs in Thin mode (no Instant Client) for R1. | Plan §3 stack |
| A-07 | `sources.connection_ref` holds an alias key resolved through `backend/config/sources.yaml`; it never holds a DSN. | `task01.md` A-05/R-05 |

---

## 4. Relevant files

| # | Path | Status | Responsibility |
|---|---|---|---|
| 1 | `backend/app/connectors/__init__.py` | Create | Package marker |
| 2 | `backend/app/connectors/base.py` | Create | `Dialect`, `ColumnMeta`, `ForeignKeyMeta`, `ObjectMeta`, `RowBatch`, `SourceHealth`, `SnapshotToken`, `Connector` protocol |
| 3 | `backend/app/connectors/errors.py` | Create | `ConnectorError(error_code, message, retryable, safe_detail)` + mappers |
| 4 | `backend/app/connectors/registry.py` | Create | `SourceConfig`, `load_source_config()`, `ConnectorRegistry.resolve(scope, source_id)` |
| 5 | `backend/app/connectors/duckdb.py` | Create | `DuckDBConnector` (delegates to worker client) |
| 6 | `backend/app/connectors/oracle.py` | Create | `OracleConnector`, `OracleDriver` protocol |
| 7 | `backend/app/connectors/duckdb_worker/__init__.py` | Create | Package marker |
| 8 | `backend/app/connectors/duckdb_worker/protocol.py` | Create | Frame encode/decode, op names, error frame |
| 9 | `backend/app/connectors/duckdb_worker/worker.py` | Create | Isolated worker entry point (`python -I -m …worker`) |
| 10 | `backend/app/connectors/duckdb_worker/client.py` | Create | `DuckDBWorkerClient` — spawn, RPC, timeout kill, cleanup |
| 11 | `backend/app/connectors/duckdb_worker/limits.py` | Create | POSIX rlimit setup + `is_isolation_available()` |
| 12 | `backend/config/sources.example.yaml` | Create | Documented alias format (no secrets) |
| 13 | `backend/config/sources.yaml` | Create locally (gitignored) | Real alias map for local dev; absent in CI |
| 14 | `backend/app/routes/sources.py` | Create | `GET /api/sources` |
| 15 | `backend/app/settings.py` | Modify | Add `source_config_path`, `worker_*` limits, `duckdb_memory_limit`, `oracle_pool_max` |
| 16 | `backend/.gitignore` (or root) | Modify | Ignore `config/sources.yaml`, worker scratch dir, `*.duckdb` |
| 17 | `backend/tests/connectors/conftest.py` | Create | Fixture DuckDB file, fake Oracle driver, connector factory |
| 18 | `backend/tests/connectors/test_contract.py` | Create | Parameterised conformance suite (DuckDB + Oracle-mock) |
| 19 | `backend/tests/connectors/test_duckdb_isolation.py` | Create | Negative isolation, kill, scratch cleanup |
| 20 | `backend/tests/connectors/test_duckdb_connector.py` | Create | Types, binds, truncation, cancel |
| 21 | `backend/tests/connectors/test_oracle_connector.py` | Create | Pool/bind/timeout/cleanup with mock driver |
| 22 | `backend/tests/connectors/test_registry.py` | Create | Alias resolution, grant recheck, unknown alias |
| 23 | `backend/tests/test_sources_api.py` | Create | `GET /api/sources` auth/scoping |

---

## 5. File-by-file / function-by-function audit

### `connectors/base.py` (contract every later layer codes against)
```python
class Dialect(StrEnum):
    DUCKDB = "duckdb"
    ORACLE = "oracle"

@dataclass(frozen=True)
class ColumnMeta:
    name: str            # physical, quoted-case preserved
    canonical_name: str  # lowercase, underscore-normalised, unique within object
    logical_type: str    # null|boolean|integer|decimal|float|string|date|timestamp|timestamptz
    native_type: str
    nullable: bool
    ordinal: int

@dataclass(frozen=True)
class ForeignKeyMeta:
    name: str
    columns: tuple[str, ...]
    ref_schema: str
    ref_object: str
    ref_columns: tuple[str, ...]

@dataclass(frozen=True)
class ObjectMeta:
    schema_name: str
    object_name: str
    object_kind: Literal["table", "view"]
    comment: str | None
    columns: tuple[ColumnMeta, ...]
    primary_key: tuple[str, ...]
    foreign_keys: tuple[ForeignKeyMeta, ...]

@dataclass(frozen=True)
class RowBatch:
    columns: tuple[ColumnMeta, ...]
    rows: list[list[JsonValue]]      # decimals/large ints as tagged strings
    fetched_rows: int
    truncated: bool
    truncation_reason: Literal["row_cap", "byte_cap"] | None

@dataclass(frozen=True)
class SourceHealth:
    reachable: bool
    dialect: Dialect
    detail_code: str | None          # e.g. "ORA-00942" class only, never raw message

class Connector(Protocol):
    dialect: Dialect
    def probe(self) -> SourceHealth: ...
    def discover(self) -> list[ObjectMeta]: ...
    def execute_readonly(self, sql: str, binds: Mapping[str, object], *,
                         timeout_s: float, max_rows: int, max_bytes: int) -> RowBatch: ...
    def cancel(self, execution_id: UUID) -> bool: ...
    def snapshot(self) -> SnapshotToken | None: ...
    def close(self) -> None: ...
```
Rules encoded in the contract (test them):
- `execute_readonly` never issues more than one statement per call; drivers reject multi-statement strings themselves (Oracle raises `ORA-00933`/`ORA-00911`; DuckDB `Connection.execute` would accept a second statement — the worker therefore calls `duckdb.connect(...).execute(sql)` on a connection that is opened per call and rejects payloads containing the frame terminator). Policy enforcement is `task04.md`.
- No `rows` in errors; `ConnectorError` carries only code + class name.
- `RowBatch.rows` ordering is the fetch order; nothing sorts.

### `connectors/errors.py`
`ConnectorError(code: ErrorCode, retryable: bool, safe_detail: str | None = None)`; helper mappers:
- `map_oracle_error(exc) -> ConnectorError` — `ORA-00942` → `FORBIDDEN` (no leak of object name), `ORA-01013` → `CANCELLED`, `ORA-12170`/`ORA-12541` → `SOURCE_UNAVAILABLE`, else `INTERNAL` with `type(exc).__name__` only.
- `map_duckdb_error(exc) -> ConnectorError` — `Catalog Error` → `SQL_SYNTAX`, `Permission Error`/`IO Error` with external path → `SQL_POLICY`, timeout/interrupt → `SQL_TIMEOUT`, else `INTERNAL`.
(`ErrorCode.QUERY_CAP` is added in `task04.md`; this task only uses `SOURCE_UNAVAILABLE`, `SQL_SYNTAX`, `SQL_TIMEOUT`, `SQL_POLICY`, `FORBIDDEN`, `CANCELLED`, `INTERNAL`.)

### `connectors/registry.py`
```python
@dataclass(frozen=True)
class SourceConfig:
    alias: str
    kind: SourceKind
    # duckdb
    database_path: str | None
    # oracle
    dsn: str | None
    user: str | None
    password_env: str | None
    current_schema: str | None
    session_timezone: str | None

def load_source_config(path: Path) -> dict[str, SourceConfig]      # validates, fails fast on unknown keys
class ConnectorRegistry:
    def __init__(self, configs: Mapping[str, SourceConfig], settings: Settings) -> None
    def resolve(self, scope: RequestScope, source_id: UUID, session: Session) -> Connector
```
`resolve` order (exact):
1. `SourceRepository.get_authorized(session, scope.workspace_id, scope.user_id, source_id)` → `404 NOT_FOUND` if absent/inactive/revoked.
2. `source.connection_ref in configs` else `SOURCE_UNAVAILABLE` (misconfiguration, never echo the ref).
3. `config.kind == source.kind` else `SOURCE_UNAVAILABLE`.
4. Re-read `source.grant_epoch` and attach to scope; caller compares to the epoch captured at run start (`task04.md`).
5. Construct the connector and register it for `close()`.

### `connectors/duckdb_worker/protocol.py`
- Frame = 4-byte big-endian length + UTF-8 JSON object; max frame 8 MiB; reject otherwise.
- Requests: `{"op":"open","path":str}`, `{"op":"discover"}`, `{"op":"execute","sql":str,"binds":{...},"max_rows":int,"max_bytes":int}`, `{"op":"cancel"}`, `{"op":"close"}`.
- Responses: `{"ok":true,"result":{...}}` or `{"ok":false,"code":str,"detail":str|None}`.
- Worker writes protocol frames to **stdout only**; all diagnostics go to stderr as JSON lines.

### `connectors/duckdb_worker/worker.py`
- `main()` loop; opens the database `read_only=True` once per `open`.
- On `open`, executes exactly:
  `SET enable_external_access=false; SET autoinstall_known_extensions=false; SET autoload_known_extensions=false; SET memory_limit=?; SET threads=?; SET temp_directory=<scratch>;`
- `execute` fetches in chunks of 1000; stops on row or byte cap, records `truncation_reason`.
- `cancel` calls `connection.interrupt()`; returns `{"cancelled": true|false}`.
- Any exception → error frame with a mapped code; then continues serving unless the connection is unusable, in which case it exits non-zero.

### `connectors/duckdb_worker/client.py`
```python
class DuckDBWorkerClient:
    def __init__(self, *, python_executable: str, database_path: Path, scratch_dir: Path,
                 memory_limit: str, threads: int, settings: Settings) -> None
    def rpc(self, request: dict, *, timeout_s: float) -> dict      # raises ConnectorError on timeout/kill
    def execute(self, sql: str, binds: Mapping[str, object], *, timeout_s: float,
                max_rows: int, max_bytes: int) -> RowBatch
    def close(self) -> None
```
- Spawn: `subprocess.Popen([python, "-I", "-m", "app.connectors.duckdb_worker.worker"], cwd=backend_root, stdin/stdout=PIPE, stderr=PIPE, start_new_session=True, env=<minimal: PATH, SYSTEMROOT on Windows, QB_WORKER_* only>)`.
- **Environment allowlist**: no `QB_DATABASE_URL`, no provider keys, no `ORACLE_*`.
- Timeout: `select`/reader thread with deadline; on expiry `kill()` the process group (`os.killpg` POSIX / `taskkill /T` Windows) and raise `ConnectorError(SQL_TIMEOUT)`.
- Cleanup: scratch dir removed in `finally`; zombie reaped; stderr drained to a bounded buffer and logged at debug.

### `connectors/duckdb_worker/limits.py`
- `is_isolation_available() -> bool` — `os.name == "posix"` and `resource` importable.
- `apply_limits(memory_bytes, cpu_seconds, max_open_files, max_procs)` — `resource.setrlimit` on `RLIMIT_AS`, `RLIMIT_CPU`, `RLIMIT_NOFILE`, `RLIMIT_NPROC` in `preexec_fn`.
- `assert_worker_policy(settings)` — raises at **app startup** when `env in {"staging","prod"}` and (`not is_isolation_available()` or `allow_unisolated_worker`). Local/test log a warning and record `worker_isolated=false` in `/api/readyz`.

### `connectors/duckdb.py`
`DuckDBConnector(alias, database_path, client)`; `discover()` asks the worker for `duckdb_tables()`, `duckdb_views()`, `duckdb_columns()`, `duckdb_constraints()` and maps to `ObjectMeta` (PK/FK column order preserved from `constraint_column_names`). `snapshot()` returns `None` (file is immutable per imported revision — see `task03.md`).

### `connectors/oracle.py`
```python
class OracleDriver(Protocol):
    def create_pool(self, **kwargs) -> Pool: ...
class OracleConnector:
    def __init__(self, config: SourceConfig, *, driver: OracleDriver | None = None,
                 environ: Mapping[str, str] = os.environ) -> None
```
- Pool created lazily on first use; `min=0, max=settings.oracle_pool_max`; `getmode=POOL_GETMODE_TIMEDWAIT`; `wait_timeout` from settings.
- Per call: `conn.call_timeout = int(timeout_s*1000)`; `conn.current_schema = config.current_schema`; `ALTER SESSION SET TIME_ZONE = :tz` (bound); `SET TRANSACTION READ ONLY` before the first fetch.
- Password read as `environ[config.password_env]`; if missing → `SOURCE_UNAVAILABLE`; never logged, never stored.
- `discover()` queries `ALL_TABLES`, `ALL_VIEWS`, `ALL_TAB_COLUMNS`, `ALL_COL_COMMENTS`, `ALL_TAB_COMMENTS`, `ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS` filtered by `owner IN (:schemas)` — this task only asserts the SQL shape + mapping; persistence is `task03.md`.
- Cleanup: `cursor.close()` then `conn.close()` (returns to pool) in `finally`; pool closed on `close()`.
- `snapshot()` returns `SnapshotToken(kind="oracle_read_only_txn")` when a read-only transaction is active, else `None`.

### `routes/sources.py`
`GET /api/sources` → `require_workspace_member(scope)` then `SourceRepository.list_authorized(...)` →
`[{"id","kind","alias","display_name","active","grant_epoch"}]`. No DSN, no config path, no worker detail. Ordering: `alias` ascending.

### `settings.py` additions
`source_config_path: str = "config/sources.yaml"`, `worker_memory_limit: str = "512MB"`, `worker_threads: int = 2`, `worker_cpu_seconds: int = 30`, `worker_max_open_files: int = 128`, `worker_max_procs: int = 8`, `worker_rpc_timeout_seconds: int = 20`, `oracle_pool_max: int = 4`, `oracle_pool_wait_seconds: int = 5`, `duckdb_chunk_rows: int = 1000`.

---

## 6. Backend dataflow

```
GET /api/sources
  └─ get_scope → require_workspace_member → SourceRepository.list_authorized → JSON

query service (task04) → registry.resolve(scope, source_id, session)
  ├─ SourceRepository.get_authorized            (404 if not authorized)
  ├─ load_source_config(connection_ref)         (alias only)
  ├─ grant_epoch re-read + compared
  └─ Connector
       ├─ Oracle:  oracle.py → python-oracledb pool → read-only txn → rows
       └─ DuckDB:  duckdb.py → DuckDBWorkerClient
                        ├─ spawn isolated process (minimal env)
                        ├─ frame RPC over stdin/stdout
                        ├─ worker.py → DuckDB (read_only, no external access)
                        └─ timeout → kill process group → SQL_TIMEOUT
  └─ RowBatch (typed, ordered, capped) → caller
```

---

## 7. Database impact

**No new migration.** `sources` / `source_grants` from M1 are sufficient; `connection_ref` stores the alias key.
Read-only operations used: `SourceRepository.get_authorized`, `list_authorized`, `bump_grant_epoch` (tests).
Constraint verified here: a source row from workspace A can never be returned for workspace B (M1 composite FK + scoped query).

---

## 8. Neo4j impact

**None.** No graph store exists in R1 (plan §1, §3). Connector metadata stays in PostgreSQL from `task03.md` onward.

---

## 9. Frontend impact

**None in this task.** `GET /api/sources` is consumed later by the source selector (Phase 09 task file). No frontend files change here; the Vite proxy from `task01.md` already forwards `/api`.

---

## 10. API endpoints involved

| Method | Path | Auth | Success | Errors |
|---|---|---|---|---|
| GET | `/api/sources` | Bearer + workspace member | `200 [ {id, kind, alias, display_name, active, grant_epoch} ]` | `401`, `404` (no membership) |

---

## 11. Implementation plan (small steps)

**Step 1 — Connector contract and errors.**
- Create `connectors/{base,errors}.py`; add `ErrorCode` members `SOURCE_UNAVAILABLE`, `CANCELLED`.
- Verify: `test_contract.py::test_dataclasses_frozen`, `test_error_mapping_does_not_leak_names` (mapping `ORA-00942` yields `FORBIDDEN` and no object name).

**Step 2 — Source configuration loader + registry.**
- Create `config/sources.example.yaml`, `connectors/registry.py`, `test_registry.py`.
- Verify: unknown alias → `SOURCE_UNAVAILABLE`; kind mismatch → `SOURCE_UNAVAILABLE`; foreign-workspace source → `404`; config file with an unexpected key fails fast with the key named.

**Step 3 — Worker protocol.**
- Create `duckdb_worker/protocol.py`; unit-test encode/decode, oversize frame rejection, truncated frame rejection.

**Step 4 — Isolated worker process.**
- Create `duckdb_worker/{worker,limits}.py`; build the fixture DuckDB file in `tests/connectors/conftest.py` from `fixtures/alerts/alerts.csv`.
- Verify: `python -I -m app.connectors.duckdb_worker.worker` opens the fixture read-only and answers `discover` with 1 table/5 columns; `SET` statements confirmed via `SELECT current_setting('enable_external_access')` = `false`.

**Step 5 — Worker client with timeouts and cleanup.**
- Create `duckdb_worker/client.py`; `test_duckdb_isolation.py`.
- Verify: `SELECT range(1, 1000000000)` with `timeout_s=1` → process tree killed, `SQL_TIMEOUT`, no orphan process (`psutil` check), scratch dir removed.

**Step 6 — Isolation negative suite.**
- Add tests: `INSTALL httpfs`, `LOAD httpfs`, `ATTACH 'http://example.com/x.db'`, `read_csv('http://…')`, `read_csv('/etc/passwd')`, `COPY (SELECT 1) TO '/tmp/x.csv'`, `CREATE TABLE t(x int)`.
- Verify: each returns `SQL_POLICY`/`FORBIDDEN`/`SQL_SYNTAX` per mapping, **no file created**, **no outbound connection** (assert via absence of `httpfs` ext dir + a socket guard test that patches `socket.socket.connect` inside the worker test harness), worker still serves the next request.

**Step 7 — DuckDB connector.**
- Create `connectors/duckdb.py`; `test_duckdb_connector.py`.
- Verify: bound parameters (`WHERE "Application" = $app`) return the fixture aggregate; decimal and date columns keep logical types; row cap 2 of 6 → `truncated=true`, `truncation_reason="row_cap"`, `fetched_rows=2`; `cancel` mid-execution returns `true` and no partial rows.

**Step 8 — Oracle connector with mock driver.**
- Create `connectors/oracle.py`; fake driver in `conftest.py`; `test_oracle_connector.py`.
- Verify: binds forwarded by name; `call_timeout` set in ms; `SET TRANSACTION READ ONLY` executed once per connection; exception path returns connection to pool exactly once (`close_calls == 1`); missing `password_env` → `SOURCE_UNAVAILABLE` with zero driver calls; unsanitized driver text never appears in the error.

**Step 9 — Conformance suite.**
- Parameterise `test_contract.py` over `[duckdb, oracle_mock]`.
- Verify: both satisfy the protocol (methods exist, signatures match, `RowBatch` shape identical); a deliberately non-conforming stub fails the suite.

**Step 10 — `GET /api/sources`.**
- Create `routes/sources.py`, register in `main.py`; `test_sources_api.py`.
- Verify: only authorized active sources; cross-workspace list empty; payload has no `connection_ref`/DSN; 401 without token.

**Step 11 — Startup isolation policy.**
- Wire `assert_worker_policy(settings)` into lifespan; extend `/api/readyz` with `"worker_isolated": bool`.
- Verify: `QB_ENV=staging` + `QB_ALLOW_UNISOLATED_WORKER=true` → app refuses to start; `local` starts with warning and `worker_isolated=false`.

---

## 12. Test plan

| ID | File | Test | Asserts |
|---|---|---|---|
| T-01 | `test_contract.py` | `test_protocol_conformance[duckdb]` | all methods present, signatures match |
| T-02 | `test_contract.py` | `test_protocol_conformance[oracle_mock]` | same |
| T-03 | `test_contract.py` | `test_nonconforming_stub_rejected` | missing `cancel` fails |
| T-04 | `test_registry.py` | `test_unknown_alias` | `SOURCE_UNAVAILABLE`, alias not echoed |
| T-05 | `test_registry.py` | `test_kind_mismatch` | `SOURCE_UNAVAILABLE` |
| T-06 | `test_registry.py` | `test_foreign_workspace_404` | 404, no name disclosure |
| T-07 | `test_registry.py` | `test_config_rejects_unknown_key` | startup error names the key |
| T-08 | `test_duckdb_isolation.py` | `test_external_access_disabled` | `current_setting('enable_external_access') == 'false'` |
| T-09 | `test_duckdb_isolation.py` | `test_install_extension_denied` | error code, no extension dir created |
| T-10 | `test_duckdb_isolation.py` | `test_attach_and_http_denied` | no network, no file |
| T-11 | `test_duckdb_isolation.py` | `test_copy_to_denied` | `/tmp` target absent |
| T-12 | `test_duckdb_isolation.py` | `test_runaway_killed` | timeout, tree dead, scratch removed |
| T-13 | `test_duckdb_isolation.py` | `test_worker_env_has_no_secrets` | `QB_DATABASE_URL`/`ORACLE_*` absent in child env |
| T-14 | `test_duckdb_connector.py` | `test_bound_aggregate` | November count = 6 |
| T-15 | `test_duckdb_connector.py` | `test_logical_types` | decimal/date/string preserved; `0001` stays text |
| T-16 | `test_duckdb_connector.py` | `test_row_cap_truncation` | `truncated`, reason `row_cap` |
| T-17 | `test_duckdb_connector.py` | `test_cancel` | `cancel()==True`, no partial batch |
| T-18 | `test_oracle_connector.py` | `test_binds_by_name` | cursor receives `{"dt_from":…}` |
| T-19 | `test_oracle_connector.py` | `test_call_timeout_ms` | `15000` for `timeout_s=15` |
| T-20 | `test_oracle_connector.py` | `test_read_only_transaction` | executed once per connection |
| T-21 | `test_oracle_connector.py` | `test_connection_returned_on_error` | close count 1 |
| T-22 | `test_oracle_connector.py` | `test_missing_password_env` | `SOURCE_UNAVAILABLE`, 0 driver calls |
| T-23 | `test_oracle_connector.py` | `test_error_sanitized` | no table name in message |
| T-24 | `test_sources_api.py` | `test_authorized_only` | 1 of 2 sources returned |
| T-25 | `test_sources_api.py` | `test_no_secret_fields` | response keys exact set |
| T-26 | `test_sources_api.py` | `test_unauthenticated_401` | envelope code `UNAUTHENTICATED` |

### Database validation
- `test_foreign_workspace_404` must fail if the repository query drops the `workspace_id` predicate — assert by temporarily seeding a cross-workspace grant and confirming it is not returned.

### Integration / end-to-end (within this task)
1. Build fixture DuckDB file from `fixtures/alerts/alerts.csv`.
2. `GET /api/sources` → resolve the alias → `execute_readonly("SELECT COUNT(*) …")` with November bounds → assert `6`.
3. Kill-on-timeout and cancel behave identically through the connector API (`ConnectorError` codes, not exceptions escaping).
4. Manual (POSIX CI only): confirm worker runs as an unprivileged user inside the container and cannot open a socket.

External gate (record separately, never as pass): live Oracle `probe()` + one read-only aggregate.

---

## 13. Logging / debugging notes

- `event="connector.resolve"`: `source_id`, `kind`, `grant_epoch`, `alias_hash` (first 8 chars of SHA-256 of alias) — never the alias or DSN.
- `event="worker.spawn"` / `worker.exit`: pid, exit code, duration, `isolated` bool.
- `event="connector.execute"`: `source_id`, `dialect`, `duration_ms`, `fetched_rows`, `truncated`, `error_code` — never SQL text or bind values.
- Worker stderr is captured to a bounded buffer (64 KiB) and logged at `debug` only when a failure occurs; it may contain SQL text, so it must never reach production log sinks at `info`.
- Debug recipe: if `SQL_POLICY` appears unexpectedly, run the same statement in a plain `duckdb` shell to see whether it is a real permission error or a policy mapping bug.

---

## 14. Tracker

Legend — `T1` unit/service, `T2` DB/migration, `T3` API contract, `T4` integration (worker/driver), `T5` end-to-end/manual. `—` = not applicable.

| # | Step | Code | T1 | T2 | T3 | T4 | T5 | Done |
|---|---|---|---|---|---|---|---|---|
| 1 | Connector contract + error mapping | [ ] | [ ] | — | — | — | — | |
| 2 | Source config loader + registry | [ ] | [ ] | [ ] | — | — | — | |
| 3 | Worker frame protocol | [ ] | [ ] | — | — | — | — | |
| 4 | Isolated worker process + settings | [ ] | [ ] | — | — | [ ] | — | |
| 5 | Worker client: timeout, kill, cleanup | [ ] | [ ] | — | — | [ ] | — | |
| 6 | Isolation negative suite | [ ] | [ ] | — | — | [ ] | [ ] | |
| 7 | DuckDB connector | [ ] | [ ] | — | — | [ ] | — | |
| 8 | Oracle connector + mock driver | [ ] | [ ] | — | — | [ ] | — | |
| 9 | Conformance suite | [ ] | [ ] | — | — | [ ] | — | |
| 10 | `GET /api/sources` | [ ] | [ ] | — | [ ] | — | [ ] | |
| 11 | Startup isolation policy + readiness field | [ ] | [ ] | — | [ ] | [ ] | — | |

---

## 15. Open questions / risks

| ID | Type | Item | Handling |
|---|---|---|---|
| R-01 | Risk | Windows dev cannot enforce rlimits/network isolation. | Gate isolation to POSIX; refuse staging/prod without it; document that Windows is dev-only and isolation tests are skipped-with-reason (`SKIPPED`, never `PASS`). |
| R-02 | Risk | DuckDB `execute()` accepts multiple statements. | Worker opens a fresh connection per call and rejects a payload containing a statement terminator; policy in `task04.md` remains the primary control. Document that this is defence in depth. |
| R-03 | Risk | Killing a process tree portably (`killpg` vs `taskkill /T`). | Encapsulate in client; assert no orphan via `psutil` in T-12. |
| R-04 | Risk | Oracle Thin-mode type fidelity (NUMBER → Decimal, DATE/TIMESTAMP timezone). | Use `oracledb.defaults.fetch_decimals=True`; map `TIMESTAMP WITH TIME ZONE`; verify with mock rows mirroring fixture precision in T-15. Live confirmation is a separate gate. |
| R-05 | Risk | `password_env` could be misread as storing the password. | Config loader rejects keys named `password`; only `*_env` references allowed; test enforces. |
| R-06 | Question | Should the worker be a container instead of a subprocess for R1? | Subprocess now (portable, testable); container is the documented deployment target and can replace `client.py` without touching the connector contract. |
| R-07 | Question | Pool sizing per source vs per workspace. | Per source (`oracle_pool_max=4`) for R1; revisit with measured concurrency. |
| R-08 | Blocked | Live Oracle probe, real grants, real `ALL_*` visibility. | `BLOCKED` until credentials; no pass claimed. |
| R-09 | Risk | `discover()` output shape may drift from `task03.md` expectations. | `ObjectMeta` here is the contract; `task03.md` persists it and must not redefine it. |
