# TASK-04 — Safe SQL Execution, Result Persistence, Pagination & Excel Export (MVP Phase 2, Part 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan step-by-step. Check boxes only after each step's verification command passes.

**Goal:** Implement SQLGlot-based SQL validation against the published catalog, the controlled `QueryService` used by all backend callers, immutable typed result persistence in PostgreSQL (M4), offset/limit grid pagination (`GET /api/results/{id}`), identical XlsxWriter Excel export (`GET /api/results/{id}/xlsx`), and the end-to-end Phase 2 data-engine verification without an LLM.

**Architecture:** `query/policy.py` parses a single read-only SQL statement in the source's dialect via `sqlglot`, resolves every physical table/view reference against the active published `CatalogSnapshot`, rejects unsafe AST nodes/functions/statements, quotes physical identifiers safely, and enforces bound parameters. `query/service.py` rechecks authorization, catalog revision, and grant epoch before calling `ConnectorRegistry.resolve` + `execute_readonly`, saving bounded typed rows into `query_results` only on success. `artifacts/` serves paginated JSON slices and literal-safe XlsxWriter downloads from that same saved `query_results` row with zero source re-execution.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, PostgreSQL 16 (`JSONB`), `sqlglot`, `xlsxwriter`, `openpyxl` (test verification), `pytest`.

**Spec:** [`QueryBOT_MVP_Implementation_Plan.md`](QueryBOT_MVP_Implementation_Plan.md) §1.1, §3.1, §5.4, §5.5, §7.2, §10, §11, §12.

---

## Global Constraints

- Preserve `task01.md`, `task02.md`, and `task03.md` contracts (`ConnectorRegistry`, `CatalogSnapshot`, `QueryRequest`, `QueryResult`, `ErrorCode`).
- Migration M4 (`0004_m4_query_results.py`) appends to M3 (`down_revision = "0003_m3_catalog_and_imports"`).
- **Do not expose a raw arbitrary SQL HTTP endpoint (`POST /api/query`) in MVP.** `QueryService.execute(...)` is called only by verified tests, the Phase 2 smoke CLI, and Phase 3 agent tools.
- **Zero source re-execution on pagination or Excel export:** `GET /api/results/{id}` and `GET /api/results/{id}/xlsx` read strictly from the persisted `query_results` row.
- **Authorization & revocation on every read/export:** Check workspace scope, active source access, and matching `grant_epoch` on every `GET /api/results/{id}` and `GET /api/results/{id}/xlsx` call (`404 NOT_FOUND` on out-of-scope or revoked source).
- **No silent precision loss or formula injection in Excel:** Disable `strings_to_formulas`, `strings_to_urls`, and `strings_to_numbers` in XlsxWriter; keep leading-zero IDs (`0001`), formula-like text (`=SUM(A1:A2)`), exact `decimal` strings, and large integers (`abs > 10**15 - 1`) as literal text.
- **Never leak protected SQL/rows/identifiers into logs or unhandled errors.**

## Review Focus

1. **CTE / subquery / alias table resolution vs ungranted tables:** `WITH cte AS (SELECT * FROM alerts) SELECT * FROM cte JOIN secret_table ...` must recognize `cte` as a local CTE (not a missing catalog table) while catching `secret_table` inside any CTE, subquery, `EXISTS`, or `UNION` branch and rejecting with `422 SQL_POLICY` / `409 STALE_CATALOG`.
2. **Duplicate SQL column aliases & positional identity:** `SELECT a."Alert ID" AS id, b."Event ID" AS id ...` must persist both columns cleanly in `query_results.columns` using 0-based `ordinal` and export both columns intact in Excel without dropping or overwriting the second column.
3. **Exact boundary (`max_rows` vs `max_rows + 1`) and `more_rows_status`:** Returning exactly 10,000 rows (or 6 rows when `max_rows=6`) must persist `truncated=False, more_rows_status="exact_complete"`; returning 10,001st row sets `truncated=True, truncation_reason="row_cap", more_rows_status="truncated_more_rows"`.
4. **Precision parity between Grid JSON and Excel export:** `Decimal("123456789012345678.99")` and `9007199254740993` (`> 2^53 - 1`) stay exact strings in `query_results.rows` (no JS precision loss) and write as literal strings in `.xlsx` (no 15-digit Excel float rounding).
5. **Expired result & revoked grant handling:** After `expires_at` passes, `GET /api/results/{id}` and `GET /api/results/{id}/xlsx` return `410 RESULT_EXPIRED` (never auto-rerun); after `grant_epoch` bumps or source deactivates, both return `404 NOT_FOUND`.

---

## 1. Objective & Expected Outcome

Complete the Phase 2 data engine milestone:

1. **Migration M4 (`0004_m4_query_results.py`):** `query_results` table storing immutable bounded query snapshots in PostgreSQL.
2. **SQLGlot SQL Validation Policy (`backend/app/query/policy.py`):** Dialect-aware (`duckdb`, `oracle`) AST validation, physical object resolution against `CatalogSnapshot`, safe identifier quoting, bind validation, and negative SQL corpus coverage.
3. **Controlled `QueryService` (`backend/app/query/service.py`):** Scope + catalog revision + grant epoch validation, bounded execution (`query_timeout_seconds=15`, `result_max_rows=10_000`, `result_max_bytes=10_485_760`), failure-means-no-row persistence.
4. **Result Pagination & Excel Export (`backend/app/artifacts/` + `routes/results.py`):** `GET /api/results/{id}` (`offset`/`limit`, default 100, max 500) and `GET /api/results/{id}/xlsx` via `XlsxWriter`.
5. **Phase 2 End-to-End Verification:** Automated test + internal smoke CLI demonstrating import (`alerts.csv` / `alerts.xlsx`) → catalog discovery → SQL validation & execution (November count = `6`) → result persistence → paginated read → identical XLSX export without an LLM.

**Expected outcome:** QueryBOT has a verified, secure, LLM-independent data engine ready for Phase 3's AI agent tools to call directly without refactoring.

---

## 2. Existing Implementation Relevant to This Task

- `backend/app/settings.py`: Already defines `result_max_rows = 10_000`, `result_max_bytes = 10_485_760`, `result_ttl_seconds = 86_400`, `grid_default_limit = 100`, `grid_max_limit = 500`, `query_timeout_seconds = 15`.
- `backend/app/connectors/`: Provides `Dialect`, `ConnectorRegistry.resolve`, `QueryRequest`, `QueryResult`, `ColumnMeta`, `encode_cell`, `decode_cell`, `ConnectorError` (`task02.md`).
- `backend/app/catalog/retrieval.py`: Provides `load_catalog_snapshot(session, *, workspace_id, source_id, revision_id)` (`task03.md`).
- `backend/app/ingestion/`: Provides CSV/XLSX staging, preview, and confirm (`task03.md`).
- `fixtures/alerts/`: Provides `alerts.csv`, `alerts.xlsx`, and `expected.json` (`november_total=6`, `november_critical=4`, `0001`..`0010`, `=SUM(A1:A2)` literal note).

---

## 3. Dependencies

- **Depends on:** `task01.md` (complete), `task02.md` (connectors & isolation), `task03.md` (catalog & ingestion).
- **Unblocks:** Phase 3 (`task05.md`+ — model adapter, typed agent tools calling `QueryService`, `search_objects`, `describe_object`, and `ArtifactService`).
- **New runtime dependency in `backend/pyproject.toml`:**
  - `xlsxwriter>=3.2`
  (Run `uv lock && uv sync --locked`.)

---

## 4. In-Scope and Out-of-Scope Functionality

### In Scope
- Migration **M4** (`0004_m4_query_results.py`) + `QueryResultRecord` ORM model + `QueryResultRepository`.
- `ErrorCode.RESULT_EXPIRED = "RESULT_EXPIRED"` (`410`).
- `backend/app/contracts/results.py`: Pydantic contracts for `SavedResultSummary`, `ResultPageResponse`, `ResultColumn`, `BindParamMeta`.
- `backend/app/query/`: `policy.py`, `service.py`.
- `backend/app/artifacts/`: `service.py` (get/paginate + expiry check), `export.py` (XlsxWriter).
- `backend/app/routes/results.py`: `GET /api/results/{id}`, `GET /api/results/{id}/xlsx`.
- `backend/scripts/phase2_smoke.py`: internal CLI demonstrating the full Phase 2 flow on `fixtures/alerts` (no public SQL endpoint).

### Out of Scope
- Public HTTP endpoint for arbitrary SQL submission (Plan §5.4 forbids this in MVP).
- LLM/model integration, thread/message/run tables, tool dispatch loop → Phase 3.
- Chart rendering, multi-query comparison, or UI grid → Phases 4–5.
- Scheduled background purge daemon (result expiry is enforced on read/export; bounded cleanup can be invoked via repository helper / Phase 6 ops).

---

## 5. Files & Functions to Create or Modify

### File Map & Interfaces

| Path | Action | Responsibility |
|---|---|---|
| `backend/pyproject.toml` & `backend/uv.lock` | Modify | Add `xlsxwriter>=3.2` |
| `backend/alembic/versions/0004_m4_query_results.py` | Create | M4 `query_results` table (`down_revision = "0003_m3_catalog_and_imports"`) |
| `backend/app/persistence/models.py` | Modify | Add `QueryResultRecord` ORM model |
| `backend/app/persistence/repositories.py` | Modify | Add `QueryResultRepository` (`create`, `get_for_workspace`, `delete_expired`) |
| `backend/app/contracts/errors.py` | Modify | Add `RESULT_EXPIRED = "RESULT_EXPIRED"` (`410`) |
| `backend/app/contracts/results.py` | Create | `ResultColumn`, `BindParamMeta`, `SavedResultSummary`, `ResultPageResponse` |
| `backend/app/query/__init__.py` | Create | Re-exports `QueryService`, `validate_and_rewrite_sql` |
| `backend/app/query/policy.py` | Create | `ValidatedQuery`, `validate_and_rewrite_sql(sql, *, dialect, catalog, binds)` |
| `backend/app/query/service.py` | Create | `QueryService.execute(scope, *, source_id, sql, binds, session, expected_catalog_rev=None, expected_grant_epoch=None, now=None) -> SavedResultSummary` |
| `backend/app/artifacts/__init__.py` | Create | Package marker |
| `backend/app/artifacts/service.py` | Create | `get_authorized_result(scope, result_id, session, *, now=None)`, `get_result_page(scope, result_id, session, *, offset=0, limit=100, now=None)` |
| `backend/app/artifacts/export.py` | Create | `export_result_xlsx(scope, result_id, session, *, now=None) -> tuple[bytes, str]` |
| `backend/app/routes/results.py` | Create | `GET /api/results/{result_id}`, `GET /api/results/{result_id}/xlsx` |
| `backend/app/routes/__init__.py` & `main.py` | Modify | Mount `results_router` under `/api` |
| `backend/scripts/phase2_smoke.py` | Create | Internal Phase 2 verification CLI using `fixtures/alerts` |

### Cross-Task Interfaces

- **Consumes from `task02.md` & `task03.md`:**
  - `ConnectorRegistry.resolve`, `QueryRequest`, `QueryResult`, `Dialect`, `ErrorCode`
  - `load_catalog_snapshot`, `CatalogSnapshot`, `ObjectDescription`
  - `ImportStaging`, `preview_import`, `confirm_import` (for E2E & smoke CLI)
- **Produces for Phase 3 (`task05.md`+):**
  - `QueryService.execute(...) -> SavedResultSummary`
  - `get_result_page(...) -> ResultPageResponse`
  - `export_result_xlsx(...) -> tuple[bytes, str]`
  - `QueryResultRecord` (`query_results.id` referenced by assistant messages and `inspect_result`/`reference_result` tools)

---

## 6. Detailed Implementation Behavior

### Step 1: Migration M4 (`0004_m4_query_results.py`)
`query_results` columns:
- `id UUID pk`
- `workspace_id UUID NOT NULL FK workspaces(id) ON DELETE CASCADE`
- `source_id UUID NOT NULL`
- Composite FK `(source_id, workspace_id) -> sources(id, workspace_id) ON DELETE CASCADE` (same cross-workspace guarantee as `source_grants`)
- `created_by_user_id UUID NULL FK users(id) ON DELETE SET NULL`
- `catalog_revision_id UUID NOT NULL FK catalog_revisions(id) ON DELETE CASCADE`
- `catalog_rev INTEGER NOT NULL CHECK (catalog_rev >= 1)`
- `grant_epoch INTEGER NOT NULL CHECK (grant_epoch >= 1)`
- `dialect TEXT NOT NULL CHECK (dialect IN ('duckdb', 'oracle'))`
- `executed_sql TEXT NOT NULL`
- `bind_metadata JSONB NOT NULL` (`{param_name: {"logical_type": ..., "value": ...}}`)
- `columns JSONB NOT NULL` (ordered list of `ResultColumn` dicts with `ordinal`, `name`, `logical_type`, `native_type`, `nullable`, `precision`, `scale`)
- `rows JSONB NOT NULL` (ordered list of JSON-encoded cell lists)
- `saved_row_count INTEGER NOT NULL CHECK (saved_row_count >= 0)`
- `saved_byte_count INTEGER NOT NULL CHECK (saved_byte_count >= 0)`
- `truncated BOOLEAN NOT NULL`
- `truncation_reason TEXT NULL CHECK (truncation_reason IN ('row_cap', 'byte_cap'))`
- `more_rows_status TEXT NOT NULL CHECK (more_rows_status IN ('exact_complete', 'truncated_more_rows', 'limit_reached_unknown'))`
- `duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0)`
- `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`
- `expires_at TIMESTAMPTZ NOT NULL`
- Indexes: `(workspace_id, source_id, created_at)`, `(expires_at)`.

### Step 2: SQLGlot Policy (`backend/app/query/policy.py`)
1. Parse with `sqlglot.parse(sql, read=dialect.value)`. Empty string or `len(statements) != 1` → `SQL_POLICY` / `SQL_SYNTAX`.
2. Root AST node must be `exp.Select` or `exp.Union` / `exp.Intersect` / `exp.Except` whose leaves are `exp.Select` (including `With` CTEs). Any `Insert`, `Update`, `Delete`, `Merge`, `Create`, `Drop`, `Alter`, `Truncate`, `Command`, `Attach`, `Detach`, `Copy`, `Set`, `Pragma`, `Use`, `Transaction`, `Lock`, `Grant`, `Revoke` → `422 SQL_POLICY`.
3. Walk entire AST:
   - Reject `exp.Lock`, `exp.Into`, database links (`table.db` containing `@` or `exp.Table` `catalog` when disallowed / `db_link`), `SELECT ... INTO`.
   - Reject disallowed function / anonymous-call names (case-insensitive): `read_csv`, `read_csv_auto`, `read_parquet`, `read_json`, `read_json_auto`, `read_xlsx`, `read_text`, `read_blob`, `glob`, `http_get`, `sqlite_scan`, `sqlite_attach`, `postgres_scan`, `mysql_scan`, `duckdb_secrets`, `duckdb_settings`, `current_setting` (blocked in user queries), `set_config`, `sleep`, `dbms_lock`, `utl_http`, `utl_file`, `utl_tcp`, `getenv`.
   - Collect CTE alias names in scope (`With.expressions` aliases) and subquery aliases so CTE references are allowed without looking them up in the catalog.
   - For every physical `exp.Table` reference not matching an in-scope CTE:
     - Resolve against `CatalogSnapshot` by `(schema_name, object_name)` (or default schema when unqualified, failing `AMBIGUOUS` / `SQL_POLICY` if ambiguous across schemas).
     - If object does not exist in `CatalogSnapshot` → raise `AppError(ErrorCode.SQL_POLICY, "referenced object is not in authorized catalog")` (or `STALE_CATALOG` if caller passed outdated revision, never naming ungranted objects!).
     - Replace `Table` identifier nodes with exact physical quoted names from `ObjectDescription` so `canonical_name` is never treated as the SQL identifier and SQL keywords/spaces like `"Alert ID"` stay properly quoted.
4. Inspect `exp.Parameter` / `exp.Placeholder` nodes:
   - Extract referenced parameter names (`name`). Reject positional `?` or numeric `:1` anonymous binds to enforce explicit named binds (`$name` in DuckDB or `:name` in Oracle).
   - Verify every SQL placeholder exists in `binds` and no unexpected extra bind keys were supplied (`422 INVALID_ARGS` if mismatch).
   - Normalize placeholder syntax for the target dialect (`$name` for DuckDB, `:name` for Oracle) via AST transform + `stmt.sql(dialect=dialect.value)`.

### Step 3: Controlled `QueryService` (`backend/app/query/service.py`)
1. Call `checked_scope = require_source_access(scope, source_id, session)`.
2. Load `Source` and verify:
   - If `expected_grant_epoch is not None` and `checked_scope.grant_epoch != expected_grant_epoch` → `AppError(ErrorCode.CONFLICT, "source grant changed")`.
   - `source.current_catalog_revision_id` is not None (else `409 STALE_CATALOG`).
   - If `expected_catalog_rev is not None` and `source.catalog_rev != expected_catalog_rev` → `AppError(ErrorCode.STALE_CATALOG, "catalog revision changed")`.
3. Load `CatalogSnapshot` for `source.current_catalog_revision_id`; call `validate_and_rewrite_sql(...)`.
4. Resolve connector via `ConnectorRegistry.resolve(checked_scope, source_id, session, expected_grant_epoch=checked_scope.grant_epoch)`.
5. Execute inside `try ... finally: resolved.connector.close()`:
   - Build `QueryRequest(execution_id=uuid4(), sql=validated.sql, binds=binds, deadline=time.monotonic() + settings.query_timeout_seconds, max_rows=settings.result_max_rows, max_bytes=settings.result_max_bytes)`.
   - Call `result = resolved.connector.execute_readonly(request)`.
   - Re-verify `source` grant epoch hasn't changed while executing (short read before commit).
   - Persist `QueryResultRecord` in PostgreSQL inside `transaction(session)` with `expires_at = now + timedelta(seconds=settings.result_ttl_seconds)`.
   - On any `ConnectorError` → map to `AppError(err.code, err.message)` without persisting any `QueryResultRecord`.
6. Log `log_event("query.executed", source_id=..., result_id=..., catalog_rev=..., saved_row_count=..., truncated=..., duration_ms=...)` — **never log SQL, binds, or rows**.

### Step 4: Pagination & Excel Export (`backend/app/artifacts/`, `routes/results.py`)
1. **Shared authorization helper (`get_authorized_result`):**
   - Query `QueryResultRecord` by `(QueryResultRecord.id == result_id, QueryResultRecord.workspace_id == scope.workspace_id)` → `404 NOT_FOUND` if None.
   - Call `checked = require_source_access(scope, record.source_id, session)` → `404 NOT_FOUND` if source inactive/revoked.
   - If `checked.grant_epoch != record.grant_epoch` → `404 NOT_FOUND` (revoked after epoch bump!).
   - If `record.expires_at <= now` → raise `AppError(ErrorCode.RESULT_EXPIRED, "query result has expired")` (`410`). (Include safe summary fields `result_id`, `saved_row_count`, `expired_at` in `details` on `RESULT_EXPIRED` so the caller/UI knows what expired without auto-rerunning.)
2. **`GET /api/results/{result_id}` (`get_result_page`):**
   - Query params: `offset: int = Query(default=0, ge=0)`, `limit: int = Query(default=settings.grid_default_limit, ge=1, le=settings.grid_max_limit)`. (If `limit > settings.grid_max_limit` → `422 INVALID_ARGS`.)
   - Returns `ResultPageResponse`: `result_id`, `source_id`, `catalog_rev`, `grant_epoch`, `dialect`, `executed_sql`, `bind_metadata`, `columns`, `rows` (`record.rows[offset : offset + limit]`), `offset`, `limit`, `saved_row_count`, `saved_byte_count`, `truncated`, `truncation_reason`, `more_rows_status`, `duration_ms`, `created_at`, `expires_at`.
3. **`GET /api/results/{result_id}/xlsx` (`export_result_xlsx`):**
   - Uses `xlsxwriter.Workbook(buffer, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False, "strings_to_numbers": False})`.
   - Sheet name `"results"`. Header row writes `col["name"]` literally with bold format.
   - Row cells dispatched by `col["logical_type"]`:
     - `None` → `write_blank`
     - `"boolean"` → `write_boolean`
     - `"integer"` → if `isinstance(val, str)` or `abs(int(val)) > 999_999_999_999_999` (15-digit Excel precision cap) → `write_string(str(val))`; else `write_number(int(val))`
     - `"decimal"` → `write_string(str(val))` (preserves exact decimal representation without float rounding)
     - `"float"` → `write_number(float(val))` (unless NaN/Inf → `write_string`)
     - `"date"` → `write_datetime(date.fromisoformat(val), date_fmt)`
     - `"timestamp"` / `"timestamptz"` → `write_datetime(datetime.fromisoformat(val).replace(tzinfo=None), dt_fmt)` (Excel has no native timezone; UTC/offset normalized or documented)
     - `"string"` / fallback → `write_string(str(val))` (preserves `0001` and literal `=SUM(A1:A2)`)
   - Filename: `f"querybot-result-{str(result_id)[:8]}.xlsx"` (no source names, SQL, or secrets in filename).
   - Headers: `Content-Disposition: attachment; filename="..."`, `X-Content-Type-Options: nosniff`.

### Step 5: Phase 2 Milestone Smoke Script & E2E Tests
- `backend/scripts/phase2_smoke.py`: Creates an ephemeral workspace/user/source in PostgreSQL (or configured DB), stages + previews + confirms `fixtures/alerts/alerts.csv`, discovers catalog, runs `QueryService.execute` for November 2026 count (`6`) and ordered alert rows (`0001`..`0010`), reads page 1 via `get_result_page`, exports `.xlsx` via `export_result_xlsx`, verifies workbook cells match saved rows, and prints safe summary JSON.

---

## 7. Integration Requirements

- `routes/__init__.py` and `main.py` mount `results_router` under `/api`.
- Phase 3 (`task05.md`+) will invoke `QueryService.execute`, `get_result_page`, and `export_result_xlsx` directly from agent tools and chat UI without modifying Phase 2 services.

---

## 8. Failure Scenarios

| Failure | Required Behavior |
|---|---|
| `DROP`, `INSERT`, `ATTACH`, `COPY`, `SET`, `PRAGMA`, `read_csv(...)`, `@dblink`, stacked SQL | Rejected by `policy.py` with `422 SQL_POLICY`; connector never called |
| Table not in current published catalog | Rejected with `422 SQL_POLICY` (or `409 STALE_CATALOG` when expected rev mismatched); no ungranted table names echoed |
| Execution timeout, cancellation, or DuckDB error | `504 SQL_TIMEOUT` / `409 CANCELLED` / `422 SQL_SYNTAX`; **zero** `query_results` rows persisted |
| Result > 10,000 rows or > 10 MiB | Bounded rows persisted with `truncated=True`, accurate `truncation_reason` (`"row_cap"` or `"byte_cap"`) and `more_rows_status` |
| Foreign workspace, inactive source, or bumped `grant_epoch` on `/api/results/{id}` or `/xlsx` | `404 NOT_FOUND` |
| Expired `query_results` row (`expires_at <= now`) | `410 RESULT_EXPIRED` with safe summary metadata; zero source SQL re-execution |
| Pagination `limit > 500` or `offset < 0` | `422 INVALID_ARGS` |

---

## 9. Security Considerations

- **No public arbitrary SQL route:** Verified by inspecting `app.routes` in tests (`POST /api/query` does not exist).
- **Catalog-bound AST resolution:** Every non-CTE table is matched against the authorized `CatalogSnapshot` and re-emitted with catalog physical identifiers before reaching any connector.
- **No formula injection in Excel:** `XlsxWriter` is constructed with `strings_to_formulas=False, strings_to_urls=False, strings_to_numbers=False` and string columns call `write_string` explicitly.
- **Grant revocation retroactive on saved results:** Bumping `source.grant_epoch` immediately hides previously saved results (`404 NOT_FOUND`).

---

## 10. Testing Requirements

### Bite-Sized Implementation & TDD Steps

- [ ] **Step 1: Deps + Migration M4 (`query_results`) + `ErrorCode.RESULT_EXPIRED`**
  - Add `xlsxwriter>=3.2` to `backend/pyproject.toml`; run `uv lock && uv sync --locked`.
  - Write failing tests in `backend/tests/test_migrations_m4.py` (`test_m4_upgrade_downgrade_upgrade`, `test_query_results_cross_workspace_fk_rejected`, `test_query_results_checks`).
  - Create `0004_m4_query_results.py`, update `models.py`, `repositories.py`, `contracts/errors.py`, `contracts/results.py`.
  - Run `uv run pytest tests/test_migrations_m4.py -q` → PASS.
  - Commit: `feat(db): add M4 query_results table and result contracts`.

- [ ] **Step 2: SQLGlot SQL Validation Policy (`query/policy.py`)**
  - Write failing tests in `backend/tests/query/test_sql_policy.py`:
    - `test_valid_select_cte_join_and_zero_param_aggregate_allowed`
    - `test_semicolon_inside_string_literal_allowed_while_stacked_statements_denied`
    - `test_dml_ddl_attach_copy_set_pragma_dblink_and_external_reads_denied` (parametrized negative corpus!)
    - `test_ungranted_or_unknown_table_denied_even_inside_cte_or_subquery`
    - `test_quoted_physical_identifiers_preserved_and_canonical_name_rejected_if_not_physical`
    - `test_bind_mismatch_and_positional_placeholders_rejected`
  - Implement `backend/app/query/policy.py`.
  - Run `uv run pytest tests/query/test_sql_policy.py -q` → PASS.
  - Commit: `feat(query): add SQLGlot AST policy and catalog-bound identifier resolution`.

- [ ] **Step 3: Controlled `QueryService` (`query/service.py`)**
  - Write failing tests in `backend/tests/query/test_query_service.py`:
    - `test_execute_fixture_november_count_6_persists_typed_result`
    - `test_execute_failed_or_timed_out_query_persists_no_result`
    - `test_execute_stale_catalog_rev_or_epoch_mismatch_rejected`
    - `test_execute_large_int_and_decimal_tagged_as_strings_and_exact_cap_not_truncated`
    - `test_execute_duplicate_aliases_preserve_distinct_ordinals`
    - `test_no_public_sql_execution_route_exposed`
  - Implement `backend/app/query/service.py`.
  - Run `uv run pytest tests/query/ -q` → PASS.
  - Commit: `feat(query): implement QueryService with bounded execution and result persistence`.

- [ ] **Step 4: Result Pagination & XlsxWriter Export (`artifacts/` + `routes/results.py`)**
  - Write failing tests in `backend/tests/artifacts/test_results_api.py`:
    - `test_pagination_slices_in_fetch_order_with_zero_source_queries` (assert connector `execute_readonly` spy call count == 0!)
    - `test_pagination_limit_over_500_rejected`
    - `test_foreign_workspace_and_revoked_grant_epoch_return_404`
    - `test_expired_result_returns_410_without_rerun`
    - `test_xlsx_export_parity_leading_zeros_literal_formula_and_precision` (reads exported `.xlsx` bytes via `openpyxl` `data_only=False` and verifies `0001` is `str`, `Resolved; literal cell text follows =SUM(A1:A2)` is `str` not formula, exact decimal/large int preserved as text, header & cell values identical to saved rows, 0 source queries!)
  - Implement `artifacts/{service,export}.py`, `routes/results.py`, wire into `routes/__init__.py` and `main.py`.
  - Run `uv run pytest tests/artifacts/ -q` → PASS.
  - Commit: `feat(artifacts): add paginated result retrieval and XlsxWriter Excel export`.

- [ ] **Step 5: End-to-End Phase 2 Milestone & Smoke CLI**
  - Write `backend/tests/test_phase2_e2e.py` exercising the full Phase 2 vertical flow on `fixtures/alerts/alerts.csv` and `alerts.xlsx` (upload → preview → confirm → catalog search/describe → `QueryService.execute` November count = `6` + full rows → `GET /api/results/{id}` pagination → `GET /api/results/{id}/xlsx` parity check, plus mocked Oracle query → result → XLSX parity).
  - Create `backend/scripts/phase2_smoke.py` and run it cleanly.
  - Run full `uv run pytest -q` and `./scripts/ci.ps1` → exit 0.
  - Commit: `test(phase2): add Phase 2 end-to-end data engine verification and smoke script`.

---

## 11. Acceptance Criteria

- End-to-end Phase 2 milestone passes without an LLM: upload `alerts.csv` & `alerts.xlsx` → discover catalog → validate & execute November `COUNT` (`6`) and full rows (`0001`..`0010`) → persist typed result → paginate `GET /api/results/{id}` → export `GET /api/results/{id}/xlsx` with exact cell parity and zero source re-executions.
- Negative SQL corpus (`DROP`, `ATTACH`, `COPY`, `SET`, `PRAGMA`, `read_csv`, `@dblink`, stacked queries, ungranted tables) is blocked before connector execution (`422 SQL_POLICY`).
- Revoked source grants (`active=false` or bumped `grant_epoch`) immediately deny access to previously saved results (`404 NOT_FOUND`); expired results return `410 RESULT_EXPIRED`.
- Mocked Oracle execution → result persistence → XLSX export passes; live Oracle and Linux container sandbox gates remain tracked separately as `BLOCKED` until their environments exist.
- `scripts/ci.ps1` exits `0` with all backend, fixture, probe, and frontend tests green.

---

## 12. Implementation Tracker

Legend: `T1` unit/service, `T2` DB/migration, `T3` API contract, `T4` integration/E2E, `T5` CI/gate. `[x]` only after verification command passes.

| # | Step | Code | T1 | T2 | T3 | T4 | T5 | Done |
|---|---|---|---|---|---|---|---|---|
| 1 | Deps + M4 `query_results` migration + contracts | [ ] | — | [ ] | — | — | — | |
| 2 | SQLGlot AST policy + negative SQL corpus | [ ] | [ ] | — | — | — | — | |
| 3 | Controlled `QueryService` + persistence | [ ] | [ ] | [ ] | — | [ ] | — | |
| 4 | Result pagination + XlsxWriter Excel export APIs | [ ] | [ ] | — | [ ] | [ ] | — | |
| 5 | Phase 2 E2E test + smoke script + CI green | [ ] | [ ] | [ ] | [ ] | [ ] | [ ] | |
