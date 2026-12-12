# TASK-03 — Dataset Ingestion & Catalog Discovery (MVP Phase 2, Part 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan step-by-step. Check boxes only after each step's verification command passes.

**Goal:** Implement the versioned metadata catalog (M3), catalog refresh/search/describe services, safe CSV/XLSX upload staging, preview, atomic DuckDB materialization and publication, and Oracle source registration/refresh routes.

**Architecture:** `catalog/` stores immutable source catalog revisions in PostgreSQL (`catalog_revisions`, `catalog_objects`, `catalog_columns`, `relationships`) and exposes deterministic keyword search and object describe without running `SELECT` on user data tables. `ingestion/` streams uploads to opaque server staging, enforces archive/size/formula guards, runs `preview` and `materialize` in a one-shot JSON subprocess (`ingestion/worker.py`, no binary RPC), and atomically publishes a managed DuckDB source granted to the importing user only alongside its initial catalog revision.

**Tech Stack:** Python 3.12, FastAPI (`UploadFile` + `python-multipart`), SQLAlchemy 2 + Alembic, PostgreSQL 16, `openpyxl` (runtime), `duckdb`, `pytest`.

**Spec:** [`QueryBOT_MVP_Implementation_Plan.md`](QueryBOT_MVP_Implementation_Plan.md) §1.1, §3.1, §5.2, §5.3, §7.2, §10, §11, §12.

---

## Global Constraints

- Preserve `task01.md` and `task02.md` contracts (`Connector`, `ObjectMeta`, `ConnectorRegistry.resolve`, `ErrorCode`).
- Migration M3 (`0003_m3_catalog_and_imports.py`) appends to M2 (`down_revision = "0002_m2_grant_integrity"`).
- **A preview never creates a queryable source.** Only explicit `POST /api/imports/{id}/confirm` publishes a source.
- Imported DuckDB sources are granted to the **importing user** (`subject_kind='user'`, `subject_id=scope.user_id`), never automatically shared with the whole workspace.
- **Never evaluate spreadsheet formulas or fetch external links:** reject uncached XLSX formulas (`INVALID_ARGS` naming sheet/cell ref only), label cached values (`cached_value=True`), reject `.xls`/`.xlsm`/encrypted workbooks, and keep literal CSV text like `=SUM(A1:A2)` as plain string.
- Preserve leading-zero identifiers (`0001`) as `string`; keep ambiguous dates (`01/02/2026`) as `string` with warning unless explicitly typed.
- Untrusted CSV/XLSX preview/confirm requires verified isolation (`can_run_untrusted_duckdb(settings)`); when missing on Windows dev with `allow_unisolated_worker=False`, return `503 SOURCE_UNAVAILABLE` (except explicit local fixture mode / test env with `allow_unisolated_worker=True`).
- Never return filesystem paths, secrets, raw cell values, or unredacted errors in API responses or logs.

## Review Focus

1. **Duplicate headers & conflicting overrides at confirm:** Headers differing only in whitespace/case or two user overrides producing the same `canonical_name` within one table must block confirmation with `409 CONFLICT` before DuckDB materialization begins.
2. **XLSX uncached formula vs CSV formula-like text:** In `alerts.xlsx`, cell notes contain literal text `"Resolved; literal cell text follows =SUM(A1:A2)"` (not a formula), whereas an actual Excel formula `=1+1` without a cached value must fail preview (`422 INVALID_ARGS`), and a cached formula must carry `cached_value=True`.
3. **Cross-device `os.replace` & orphan DuckDB cleanup on commit failure:** Create the temp DuckDB file inside `{data_root}/{source_id}/` (same filesystem as `data.duckdb`) so `os.replace` is atomic; if PostgreSQL commit fails after file placement, unlink the file immediately and sweep any orphaned directories at startup.
4. **Idempotent confirmation retry vs changed payload:** Repeating `POST /api/imports/{id}/confirm` after success with the same `expected_checksum` returns the existing `source_id` and `catalog_revision_id` without creating a second source; repeating with mismatched checksum or after expiry returns `409 CONFLICT` / `410 REQUEST_EXPIRED`.
5. **Oracle `allowed_schemas` filtering & failed refresh preservation:** Objects returned outside an alias's configured `allowed_schemas` are dropped (never persisted); a failed Oracle refresh rolls back cleanly leaving the previous `current_catalog_revision_id` active, or leaves a newly registered unreachable Oracle source `active=False` with no fake catalog.

---

## 1. Objective & Expected Outcome

Deliver dataset ingestion and catalog metadata management:

1. **Migration M3 (`0003_m3_catalog_and_imports.py`):** `catalog_revisions`, `catalog_objects`, `catalog_columns`, `relationships`, `sources.current_catalog_revision_id`/`catalog_rev`, and `imports`.
2. **Catalog Discovery, Refresh & Retrieval (`backend/app/catalog/`):** Deterministic fingerprinting, atomic candidate-to-published refresh, ranked keyword search (`search_objects`), and full object describe (`describe_object`), wired to `GET /api/sources/{id}/catalog`, `GET /api/catalog/objects/{object_id}`, `POST /api/sources/{id}/refresh`, and `POST /api/sources/oracle`.
3. **Upload Staging & Archive Guard (`backend/app/ingestion/`):** Streaming 25 MiB cap, SHA-256 checksum, TTL expiry, ZIP-bomb / path-traversal / symlink / macro / OLE-encrypted workbook rejection.
4. **One-Shot Ingestion Worker (`ingestion/worker.py`):** JSON stdin/stdout subprocess for CSV/XLSX preview (conservative type inference, leading-zero text protection, formula guard, 10-sheet / 100k-row caps) and typed DuckDB materialization.
5. **Atomic Confirm & Lifecycle Cleanup:** Ownership/checksum/expiry/override checks, user-scoped source creation, atomic file + catalog publication, idempotent retry, and bounded startup sweep for expired staging/orphan temp files.

**Expected outcome:** Uploading `fixtures/alerts/alerts.csv` or `alerts.xlsx` previews `"0001"` as `string`, confirms into a managed DuckDB source with 10 `alerts` rows (and 5 `alert_events` rows for XLSX), publishes revision 1 in PostgreSQL, and makes all objects and columns searchable and describable via `/api/sources/{id}/catalog` and `/api/catalog/objects/{id}` with zero source SQL queries.

---

## 2. Existing Implementation Relevant to This Task

- `backend/pyproject.toml`: `openpyxl>=3.1` is currently in `[dependency-groups] dev` — must move to `[project] dependencies` along with `python-multipart`.
- `backend/app/settings.py`: Already has `staging_root`, `data_root`, `import_staging_ttl_seconds = 86_400`, `xlsx_max_entries = 512`, `xlsx_max_entry_uncompressed_bytes = 20_971_520`, `xlsx_uncompressed_max_bytes = 104_857_600`, `upload_max_bytes = 26_214_400`, `import_max_sheets = 10`, `import_max_rows = 100_000`, `preview_sample_rows = 20`, `catalog_search_default_limit = 20`, `catalog_search_max_limit = 50`, `ingestion_worker_memory_limit = "512MB"`, `ingestion_worker_timeout_seconds = 60`.
- `backend/app/contracts/enums.py`: Already defines `CatalogRevisionStatus` (`candidate`, `published`, `failed`) and `SourceKind` (`oracle`, `duckdb`).
- `backend/app/connectors/`: Provides `Connector`, `ObjectMeta`, `ColumnMeta`, `ForeignKeyMeta`, `ConnectorRegistry.resolve`, `can_run_untrusted_duckdb`, `is_isolation_available`, and `normalize_identifier` from `task02.md`.
- `fixtures/alerts/alerts.csv` & `alerts.xlsx`: Deterministic fixture with leading-zero `Alert ID` (`0001`..`0010`), `alerts` + `alert_events` sheets, and literal text `Resolved; literal cell text follows =SUM(A1:A2)` in `alert_events.Notes`.

---

## 3. Dependencies

- **Depends on:** `task01.md` (complete) and `task02.md` (M2, connectors, registry, isolation policy).
- **Unblocks:** `task04.md` (SQLGlot policy resolves physical tables/columns from the published catalog), Phase 3 (`search_schema`/`describe_table` tools).
- **Dependency changes in `backend/pyproject.toml`:**
  - Move `openpyxl>=3.1` from `dev` to runtime `dependencies`.
  - Add `python-multipart>=0.0.12` to runtime `dependencies`.
  (Run `uv lock && uv sync --locked`.)

---

## 4. In-Scope and Out-of-Scope Functionality

### In Scope
- Migration **M3** (`0003_m3_catalog_and_imports.py`) + ORM models (`CatalogRevision`, `CatalogObject`, `CatalogColumn`, `Relationship`, `ImportRecord`) + repositories (`CatalogRepository`, `ImportRepository`).
- `ErrorCode.REQUEST_EXPIRED = "REQUEST_EXPIRED"` (`410`).
- `backend/app/catalog/`: `fingerprint.py`, `service.py`, `retrieval.py`.
- `backend/app/contracts/ingestion.py` & `catalog.py`: Pydantic response/request contracts (`PreviewDocument`, `SheetPreview`, `ColumnPreview`, `ConfirmImportRequest`, `CatalogHit`, `ObjectDescription`, etc.).
- `backend/app/ingestion/`: `archive_guard.py`, `staging.py`, `worker.py`, `preview.py`, `confirm.py`.
- `backend/app/routes/`: `imports.py`, `catalog.py`, and extend `sources.py` (`POST /api/sources/oracle`, `POST /api/sources/{id}/refresh`).
- Lifespan startup bounded sweep (`sweep_expired_imports` & orphan temp file cleanup).

### Out of Scope
- SQL execution, SQLGlot query policy, saved results, pagination, Excel export → `task04.md`.
- Data-cleaning/ETL rules, arbitrary expressions, relationship auto-suggestion/profiling → deferred to Phase 5 if needed.
- Semantic/vector embeddings or graph DB.
- Frontend import dialog or catalog UI → Phase 4.

---

## 5. Files & Functions to Create or Modify

### File Map & Interfaces

| Path | Action | Responsibility |
|---|---|---|
| `backend/pyproject.toml` & `backend/uv.lock` | Modify | Move `openpyxl` to runtime deps; add `python-multipart` |
| `backend/alembic/versions/0003_m3_catalog_and_imports.py` | Create | M3 catalog tables, `sources` revision columns, `imports` table (`down_revision = "0002_m2_grant_integrity"`) |
| `backend/app/persistence/models.py` | Modify | Add `CatalogRevision`, `CatalogObject`, `CatalogColumn`, `Relationship`, `ImportRecord`; add `current_catalog_revision_id` & `catalog_rev` on `Source` |
| `backend/app/persistence/repositories.py` | Modify | Add `CatalogRepository`, `ImportRepository` |
| `backend/app/contracts/errors.py` | Modify | Add `REQUEST_EXPIRED = "REQUEST_EXPIRED"` (`410`) |
| `backend/app/contracts/ingestion.py` | Create | `ColumnPreview`, `SheetPreview`, `PreviewDocument`, `ColumnOverride`, `ConfirmImportRequest`, `PublishImportResult` |
| `backend/app/contracts/catalog.py` | Create | `CatalogHit`, `CatalogSearchResponse`, `ColumnDescription`, `RelationshipDescription`, `ObjectDescription`, `RefreshResult` |
| `backend/app/catalog/__init__.py` | Create | Package marker |
| `backend/app/catalog/fingerprint.py` | Create | `compute_fingerprint(objects: Sequence[ObjectMeta]) -> str` |
| `backend/app/catalog/service.py` | Create | `CatalogService.refresh(scope, source_id, session, *, connector=None, allowed_schemas=None) -> RefreshResult` |
| `backend/app/catalog/retrieval.py` | Create | `search_objects(...)`, `describe_object(...)`, `load_catalog_snapshot(session, *, workspace_id, source_id, revision_id)` |
| `backend/app/ingestion/__init__.py` | Create | Package marker |
| `backend/app/ingestion/archive_guard.py` | Create | `sniff_upload(filename, head)`, `inspect_xlsx(path, ...)`, `validate_csv_header(path, ...)` |
| `backend/app/ingestion/staging.py` | Create | `ImportStaging` (`create`, `path_for`, `sweep_expired`) |
| `backend/app/ingestion/worker.py` | Create | One-shot JSON subprocess: `preview` and `materialize` ops |
| `backend/app/ingestion/runner.py` | Create | Thin subprocess runner invoking `ingestion.worker` with bounded env, deadline, tree kill |
| `backend/app/ingestion/preview.py` | Create | `preview_import(scope, import_id, session, settings) -> PreviewDocument` |
| `backend/app/ingestion/confirm.py` | Create | `confirm_import(scope, import_id, request, session, settings) -> PublishImportResult` |
| `backend/app/routes/imports.py` | Create | `POST /api/imports`, `GET /api/imports/{id}`, `POST /api/imports/{id}/confirm` |
| `backend/app/routes/catalog.py` | Create | `GET /api/sources/{id}/catalog`, `GET /api/catalog/objects/{object_id}` |
| `backend/app/routes/sources.py` | Modify | Add `POST /api/sources/oracle`, `POST /api/sources/{id}/refresh` |
| `backend/app/routes/__init__.py` & `main.py` | Modify | Mount `imports_router`, `catalog_router`; run bounded startup sweep in lifespan |

### Cross-Task Interfaces

- **Consumes from `task02.md`:**
  - `ObjectMeta`, `ColumnMeta`, `ForeignKeyMeta`, `Connector`, `ConnectorRegistry`, `normalize_identifier`, `can_run_untrusted_duckdb`, `ErrorCode`
- **Produces for `task04.md`:**
  - `CatalogSnapshot` (`revision_id: UUID`, `rev: int`, `objects_by_qualified: dict[str, ObjectDescription]`, `lookup_object(schema, name) -> ObjectDescription | None`) via `load_catalog_snapshot(session, *, workspace_id, source_id, revision_id)` (`app/catalog/retrieval.py`)
  - `Source.current_catalog_revision_id` & `Source.catalog_rev` (`app/persistence/models.py`)
  - `CatalogService`, `search_objects`, `describe_object`

---

## 6. Detailed Implementation Behavior

### Step 1: Migration M3 (`0003_m3_catalog_and_imports.py`)
1. **Catalog tables:**
   - `catalog_revisions`: `id UUID pk`, `source_id FK sources(id) ON DELETE CASCADE`, `workspace_id FK workspaces(id) ON DELETE CASCADE`, `rev INTEGER NOT NULL CHECK (rev >= 1)`, `status TEXT NOT NULL CHECK (status IN ('candidate','published','failed'))`, `fingerprint TEXT NOT NULL`, `failure_code TEXT NULL`, `published_at TIMESTAMPTZ NULL`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `uq(source_id, rev)`, index `(source_id, status)`.
   - `catalog_objects`: `id UUID pk`, `revision_id FK catalog_revisions(id) ON DELETE CASCADE`, `workspace_id UUID NOT NULL`, `source_id UUID NOT NULL`, `object_kind TEXT NOT NULL CHECK (object_kind IN ('table','view'))`, `schema_name TEXT NOT NULL`, `object_name TEXT NOT NULL`, `qualified_name TEXT NOT NULL`, `display_name TEXT NOT NULL`, `comment TEXT NULL`, `ordinal INTEGER NOT NULL`, `uq(revision_id, schema_name, object_name)`, index `(revision_id, qualified_name)`.
   - `catalog_columns`: `id UUID pk`, `object_id FK catalog_objects(id) ON DELETE CASCADE`, `revision_id UUID NOT NULL`, `ordinal INTEGER NOT NULL`, `name TEXT NOT NULL`, `canonical_name TEXT NOT NULL`, `logical_type TEXT NOT NULL CHECK (logical_type IN ('null','boolean','integer','decimal','float','string','date','timestamp','timestamptz'))`, `native_type TEXT NOT NULL`, `nullable BOOLEAN NOT NULL`, `is_primary_key BOOLEAN NOT NULL`, `precision INTEGER NULL`, `scale INTEGER NULL`, `comment TEXT NULL`, `uq(object_id, name)`, `uq(object_id, canonical_name)`.
   - `relationships`: `id UUID pk`, `revision_id FK catalog_revisions(id) ON DELETE CASCADE`, `name TEXT NOT NULL`, `from_object_id FK catalog_objects(id) ON DELETE CASCADE`, `to_object_id FK catalog_objects(id) ON DELETE CASCADE`, `key_pairs JSONB NOT NULL`, `cardinality TEXT NOT NULL CHECK (cardinality IN ('one_to_one','one_to_many','many_to_one','many_to_many','unknown'))`, `origin TEXT NOT NULL CHECK (origin IN ('declared','suggested','approved'))`, `approved_by UUID NULL`, `approved_at TIMESTAMPTZ NULL`, `uq(revision_id, name)`.
   - `sources` alteration: add `current_catalog_revision_id UUID NULL` (FK `catalog_revisions(id)` ON DELETE SET NULL via `use_alter=True`) and `catalog_rev INTEGER NULL`.
2. **Import table (`imports`):**
   - `id UUID pk`, `workspace_id FK workspaces(id) ON DELETE CASCADE`, `owner_user_id FK users(id) ON DELETE CASCADE`, `filename TEXT NOT NULL`, `content_type TEXT NULL`, `size_bytes BIGINT NOT NULL`, `checksum_sha256 TEXT NOT NULL`, `state TEXT NOT NULL CHECK (state IN ('staged','previewed','confirmed','published','failed','expired'))`, `preview JSONB NULL`, `source_id UUID NULL FK sources(id) ON DELETE SET NULL`, `failure_code TEXT NULL`, `expires_at TIMESTAMPTZ NOT NULL`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`, index `(workspace_id, owner_user_id, state)`.
3. **`downgrade()`:** Drop `imports`, drop `sources.current_catalog_revision_id` FK & columns, then drop `relationships`, `catalog_columns`, `catalog_objects`, `catalog_revisions`.

### Step 2: Catalog Service, Fingerprinting & Retrieval
1. **`compute_fingerprint(objects)`:** Canonical JSON sorting objects by `(schema_name, object_name)`, columns by `ordinal`, FKs by `(name, ref_schema, ref_object)`, encoding `json.dumps(..., sort_keys=True, separators=(",", ":"))` → SHA-256 hex. Includes comments so comment updates are also captured cleanly on explicit refresh; identical metadata produces identical fingerprint (`no_op=True`).
2. **`CatalogService.refresh(...)`:**
   - Resolves connector via `ConnectorRegistry.resolve(...)` (unless caller passes an in-flight `DuckDBConnector` inside the same `confirm_import` transaction before commit).
   - Filters `discover()` objects by `allowed_schemas` when configured (drops out-of-scope schema objects with a sanitized `log_event("catalog.schema_filtered", dropped_count=...)` warning).
   - Validates FK references point to objects inside the candidate revision (drops dangling external FK targets with warning).
   - Compares fingerprint with current published revision; if identical → returns `RefreshResult(..., no_op=True)`.
   - Otherwise inserts `catalog_revisions(status='candidate', rev=current_rev + 1)`, inserts objects/columns/declared relationships, updates revision to `status='published', published_at=utcnow()`, and updates `sources.current_catalog_revision_id` and `sources.catalog_rev` in the **same** transaction. Any exception rolls back cleanly so previous published revision remains untouched.
3. **`retrieval.py`:**
   - `search_objects(session, *, workspace_id, source_id, revision_id, query, object_kind, limit, offset)`:
     - Validates `1 <= limit <= settings.catalog_search_max_limit` (50) and `offset >= 0` (`422 INVALID_ARGS` otherwise).
     - Ranks hits deterministically in Python/SQL: exact `qualified_name` (100) > exact `object_name` (90) > case-insensitive exact (85) > `canonical_name`/alias startswith (70) > token prefix (60) > comment substring (40); empty query returns all objects (`score=10`) sorted by `(ordinal, qualified_name)`. Tie-break: `qualified_name` ascending.
   - `describe_object(session, *, workspace_id, object_id)`: returns `ObjectDescription` scoped strictly to `workspace_id` + active authorized source (via `SourceRepository.get_authorized`), ordered columns, and declared/approved relationships (`origin` preserved).
   - `load_catalog_snapshot(...)`: loads all objects & columns for a published revision into a fast lookup structure consumed by `task04.md`'s SQL policy.

### Step 3: Archive Guard, Staging & Ingestion Worker
1. **`archive_guard.py`:**
   - `sniff_upload(filename, head)`: case-insensitive extension must be `.csv` or `.xlsx`; `.xls`, `.xlsm`, `.zip` rejected (`INVALID_ARGS`). For `.xlsx`, first 4 bytes must be `PK\x03\x04` and never OLE header `\xD0\xCF\x11\xE0`.
   - `inspect_xlsx(path, *, max_entries, max_entry_uncompressed_bytes, max_total_uncompressed_bytes)`: iterates `zipfile.ZipFile.infolist()`, enforces `len <= max_entries` (512), rejects absolute paths, `..` traversal, symlinks (`external_attr` mode check), per-entry uncompressed size (`20 MiB`), and cumulative uncompressed size (`100 MiB`).
2. **`staging.py` (`ImportStaging`):**
   - `create(scope, upload: UploadFile, session, *, now=None)`: checks `can_run_untrusted_duckdb(settings)` (returns `503 SOURCE_UNAVAILABLE` if isolation missing on host and `allow_unisolated_worker=False`), sniffs extension + magic bytes on first chunk, streams chunks into `{staging_root}/{import_id}/upload.bin` while counting bytes (`> settings.upload_max_bytes` → unlink dir and raise `422 INVALID_ARGS`) and updating `hashlib.sha256()`, inserts `ImportRecord(state='staged', expires_at=now + ttl)`. Client filename is sanitized for display only and never used in any filesystem path.
   - `sweep_expired(session, *, now=None, limit=100)`: marks expired `staged`/`previewed` rows `state='expired'` and removes their staging directories in bounded batches (`<= 100`).
3. **`ingestion/worker.py` (one-shot JSON stdin/stdout):**
   - Reuses minimal isolated env + deadline/tree-kill runner pattern (`ingestion/runner.py`).
   - **`preview` op:**
     - CSV: validates UTF-8 (strips BOM), requires non-empty header row, counts rows (`> import_max_rows` → `INVALID_ARGS`), detects duplicate headers (case/whitespace-normalized collisions recorded in `duplicate_headers`), infers conservative logical types across all rows:
       - Leading-zero digit strings (`len > 1` and starts with `0`, e.g. `"0001"`): always stay `"string"` with warning `"leading_zeros_preserved_as_text"`.
       - ISO-8601 timestamps/dates (`YYYY-MM-DD`, `YYYY-MM-DDTHH:MM:SS...`): `"date"` / `"timestamp"` / `"timestamptz"`. Ambiguous slash/dash dates like `01/02/2026` stay `"string"` with warning `"date_format_ambiguous"`.
       - Booleans (`true`/`false`), exact integers, decimals; mixed types fall back conservatively to `"string"`.
       - Literal `=SUM(...)` text in CSV stays `"string"` (never evaluated).
       - Caps sample rows in `PreviewDocument` to `settings.preview_sample_rows` (20) so JSONB stays compact (`< 1 MiB`).
     - XLSX: first pass `openpyxl.load_workbook(path, read_only=True, data_only=False)` scans sheets (`<= import_max_sheets` = 10) and checks every formula cell (`isinstance(val, str) and val.startswith("=")` or `cell.data_type == "f"`). Second pass `data_only=True` checks cached value: if formula exists and cached value is `None` → fail `INVALID_ARGS` reporting `sheet` and `cell_ref` only (never formula text!); if cached value exists → include value and mark column `cached_value=True` with warning `"cached_formula_value"`.
   - **`materialize` op:**
     - Reads staged file + selected sheets + column overrides (`canonical_name`, `type`).
     - Rejects duplicate `canonical_name`s or unparseable type conversions (reporting safe sheet, 1-based row number, column name only — never raw cell data!).
     - Rejects overriding a leading-zero identifier column to `integer`/`decimal` unless explicitly free of leading zeros (prevents silent `"0001" -> 1` corruption).
     - Writes typed tables (`CREATE TABLE "sheet" (...)` + parameterized inserts) into the target temp DuckDB path, enforcing total imported row cap (`<= import_max_rows`), then closes DuckDB cleanly.

### Step 4: Preview, Confirm & Source Registration Routes
1. **`GET /api/imports/{id}` (`preview_import`):**
   - Loads `ImportRecord` scoped to `(workspace_id, owner_user_id)` → `404 NOT_FOUND` if missing or another user's import!
   - Checks `expires_at <= now` → marks `expired` and raises `410 REQUEST_EXPIRED`.
   - If already `previewed` and `preview` exists → returns cached `PreviewDocument`.
   - Runs one-shot `ingestion/worker.py` `preview` op, persists `preview` JSONB and transitions `staged → previewed`.
2. **`POST /api/imports/{id}/confirm` (`confirm_import`):**
   - Loads `ImportRecord` scoped to `(workspace_id, owner_user_id)` → `404` / `410 REQUEST_EXPIRED`.
   - If `state == 'published'` and `expected_checksum == record.checksum_sha256` and `source_id` exists → idempotently returns existing `PublishImportResult` (status `200` or `201` documented consistently; let's use `200` on idempotent replay or `201` on initial publish).
   - If `state` not in `('staged', 'previewed')` or `expected_checksum != record.checksum_sha256` → `409 CONFLICT`.
   - Ensures preview exists (runs preview if still `staged`), checks `duplicate_headers` is empty (else `409 CONFLICT`), validates `selected_sheets` ⊆ preview sheets and overrides valid with no duplicate `canonical_name`s (else `409 CONFLICT` / `422 INVALID_ARGS`).
   - Allocates `source_id = uuid4()`, creates `{data_root}/{source_id}/`, writes temp DuckDB `{data_root}/{source_id}/.tmp-{uuid4().hex}.duckdb` via `ingestion/worker.py` `materialize`.
   - Atomically: `os.replace(tmp_db, final_db)` (same directory → atomic POSIX/Windows rename before DB commit makes it discoverable), inside one DB transaction inserts `Source(id=source_id, kind='duckdb', alias=..., connection_ref='managed', grant_epoch=1, created_by=scope.user_id)`, inserts `SourceGrant(source_id=source_id, workspace_id=scope.workspace_id, subject_kind='user', subject_id=scope.user_id, grant_epoch=1)`, runs `CatalogService.refresh(..., connector=DuckDBConnector(...))`, and updates `ImportRecord(state='published', source_id=source_id)`.
   - On any exception after `os.replace`: unlinks `final_db` and removes empty source dir, records `ImportRecord(state='failed', failure_code=...)` in a separate short transaction, and re-raises `AppError`.
3. **`POST /api/sources/oracle` & `POST /api/sources/{id}/refresh`:**
   - Both require `require_data_owner(scope)` (`owner` or `data_owner`; `member`/`viewer` → `403 FORBIDDEN`).
   - `POST /api/sources/oracle`: checks alias exists in `sources.yaml` with `kind == "oracle"` (`422 INVALID_ARGS` if unknown/wrong kind, without echoing raw config); inserts `Source` + workspace `SourceGrant`, calls `CatalogService.refresh`. If probe/discovery fails (`SOURCE_UNAVAILABLE`), rolls back or keeps source `active=False` with `503 SOURCE_UNAVAILABLE` (never publishes a fake catalog!).
   - `POST /api/sources/{id}/refresh`: calls `CatalogService.refresh(scope, source_id, session)` → `200 {source_id, revision_id, rev, no_op, object_count}`. Failed refresh leaves previous published revision intact.
4. **`GET /api/sources/{id}/catalog` & `GET /api/catalog/objects/{object_id}`:**
   - Requires `require_source_access(scope, source_id, session)`.
   - Returns `409 CONFLICT` if source has no published `current_catalog_revision_id` yet, `404` if unauthorized/revoked.

---

## 7. Integration Requirements

- `main.py` lifespan calls a bounded startup cleanup (`sweep_expired_imports` + orphan `.tmp-*.duckdb` older than TTL) without blocking startup on huge trees (`<= 100` items per tick).
- `task04.md` consumes `load_catalog_snapshot(...)`, `Source.current_catalog_revision_id`, `Source.catalog_rev`, and published managed DuckDB sources directly.

---

## 8. Failure Scenarios

| Failure | Required Behavior |
|---|---|
| Upload > 25 MiB | Streaming stops immediately, partial staging dir deleted, `422 INVALID_ARGS` |
| Zip bomb / `../` path / symlink / `.xlsm` / encrypted `.xlsx` | Rejected in `archive_guard` with `422 INVALID_ARGS`; zero temp DuckDB files created |
| Uncached formula in XLSX | Rejected with `422 INVALID_ARGS` naming `sheet` and `cell_ref` only (no formula text) |
| Duplicate headers or duplicate canonical names on confirm | `409 CONFLICT`, nothing materialized |
| Foreign user reads or confirms someone else's import | `404 NOT_FOUND` (no existence disclosure) |
| Expired import preview or confirm | `410 REQUEST_EXPIRED` |
| Materialization or DB publish failure during confirm | Temp/final DuckDB removed, no `Source` row committed, import marked `failed` |
| Failed catalog refresh on existing source | Transaction rolled back; previous `current_catalog_revision_id` remains active |

---

## 9. Security Considerations

- **Opaque staging & data paths:** Client never supplies or receives paths; `staging.py` writes strictly to `{staging_root}/{import_id}/upload.bin` and `confirm.py` writes to `{data_root}/{source_id}/data.duckdb`.
- **User-only initial grant:** Imported datasets are granted only to `scope.user_id` (`subject_kind='user'`), not workspace-wide.
- **No formula execution & no log row leaks:** `openpyxl` never evaluates formulas; error messages report sheet/row/column indices only, never cell contents.
- **Isolation enforcement:** Untrusted upload staging/preview/confirm refuses to run when `can_run_untrusted_duckdb(settings)` is `False`.

---

## 10. Testing Requirements

### Bite-Sized Implementation & TDD Steps

- [ ] **Step 1: Deps + Migration M3 + ORM/Repositories**
  - Move `openpyxl` to runtime deps, add `python-multipart` in `backend/pyproject.toml`; run `uv lock && uv sync --locked`.
  - Write failing tests in `backend/tests/test_migrations_m3.py` (`test_m3_upgrade_downgrade_upgrade`, `test_revision_unique_per_source`, `test_delete_source_cascades_catalog`, `test_imports_state_check`).
  - Implement `0003_m3_catalog_and_imports.py`, update `models.py` and `repositories.py`.
  - Run `uv run pytest tests/test_migrations.py tests/test_migrations_m3.py -q` → PASS.
  - Commit: `feat(db): add M3 catalog and imports schema`.

- [ ] **Step 2: Catalog fingerprint, publish/refresh service & retrieval**
  - Write failing tests in `backend/tests/catalog/test_catalog_service.py` and `test_retrieval.py`:
    - `test_identical_discovery_is_noop`
    - `test_schema_change_publishes_new_revision_and_updates_pointer`
    - `test_failed_refresh_preserves_previous_revision`
    - `test_oracle_allowed_schemas_drops_out_of_scope_objects`
    - `test_search_ranking_quoted_names_and_pagination` (`limit=51` → `422 INVALID_ARGS`; tie-break `qualified_name` asc; `describe_object` returns ordered columns + declared FKs)
    - `test_catalog_search_executes_zero_data_queries`
  - Implement `contracts/catalog.py`, `catalog/{fingerprint,service,retrieval}.py`.
  - Run `uv run pytest tests/catalog/ -q` → PASS.
  - Commit: `feat(catalog): add versioned catalog publish, refresh and ranked search`.

- [ ] **Step 3: Archive guard & upload staging**
  - Write failing tests in `backend/tests/ingestion/test_archive_guard.py` and `test_staging.py`:
    - `test_zip_bomb_entry_count_and_uncompressed_caps_rejected`
    - `test_zip_path_traversal_and_symlink_rejected`
    - `test_xlsm_zip_and_ole_encrypted_rejected`
    - `test_streaming_25_mib_cap_deletes_partial_file`
    - `test_expired_staging_swept_in_bounded_batches`
  - Implement `contracts/ingestion.py`, `ingestion/archive_guard.py`, `ingestion/staging.py`.
  - Run `uv run pytest tests/ingestion/test_archive_guard.py tests/ingestion/test_staging.py -q` → PASS.
  - Commit: `feat(ingestion): add archive security guard and streaming staging`.

- [ ] **Step 4: One-shot ingestion worker (`preview` & `materialize`)**
  - Write failing tests in `backend/tests/ingestion/test_worker_preview_materialize.py`:
    - `test_csv_fixture_preview_preserves_0001_as_string_and_10_rows`
    - `test_xlsx_fixture_preview_has_both_sheets_and_literal_sum_text`
    - `test_xlsx_uncached_formula_rejected_without_leaking_formula`
    - `test_xlsx_cached_formula_flagged_as_cached_value`
    - `test_ambiguous_date_kept_as_string_with_warning`
    - `test_duplicate_headers_flagged_and_materialize_rejects_leading_zero_to_int_override`
  - Implement `ingestion/worker.py` and `ingestion/runner.py`.
  - Run `uv run pytest tests/ingestion/test_worker_preview_materialize.py -q` → PASS.
  - Commit: `feat(ingestion): add one-shot JSON CSV/XLSX preview and DuckDB materialize worker`.

- [ ] **Step 5: Preview, confirm orchestration & HTTP routes (`/api/imports`, `/api/catalog`, `/api/sources/oracle`)**
  - Write failing tests in `backend/tests/ingestion/test_imports_api.py` and `backend/tests/catalog/test_catalog_api.py`:
    - `test_preview_never_creates_source`
    - `test_confirm_csv_and_xlsx_publish_user_scoped_source_and_catalog` (verify `COUNT(*)` = 10 via `DuckDBConnector`; workspace peer `bob` gets `404` on `GET /api/sources/{id}/catalog`)
    - `test_confirm_retry_is_idempotent_and_checksum_mismatch_conflicts`
    - `test_confirm_failure_cleans_temp_duckdb_and_publishes_nothing`
    - `test_cross_user_import_404_and_expired_import_410`
    - `test_untrusted_upload_blocked_when_isolation_missing`
    - `test_oracle_registration_and_refresh_role_gates_with_mock` (`member` → `403`, unknown alias → `422`, mock refresh publishes revision, unreachable mock leaves no active source)
  - Implement `ingestion/{preview,confirm}.py`, `routes/{imports,catalog}.py`, update `routes/sources.py`, `routes/__init__.py`, `main.py` lifespan sweep.
  - Run `uv run pytest -q` and `./scripts/ci.ps1` → exit 0.
  - Commit: `feat(ingestion,catalog): wire preview/confirm, catalog API and Oracle registration`.

---

## 11. Acceptance Criteria

- `POST /api/imports` → `GET /api/imports/{id}` → `POST /api/imports/{id}/confirm` on `fixtures/alerts/alerts.csv` and `alerts.xlsx` preserves `"0001"` as `string`, creates 10 `alerts` rows (and 5 `alert_events` rows), grants access only to the importing user, and publishes catalog revision 1.
- `GET /api/sources/{id}/catalog` and `GET /api/catalog/objects/{object_id}` return exact metadata and quoted identifiers (`"Alert ID"`) with zero data queries executed.
- Failed confirms, oversize uploads, zip bombs, traversal entries, uncached formulas, and duplicate headers fail cleanly without creating a source or leaving staging/DuckDB files behind.
- Idempotent confirm retry returns the existing source without duplicating rows or sources; foreign users get `404`; expired imports get `410`.
- Mocked Oracle registration/refresh passes role gates and schema allowlisting; live Oracle gate remains `BLOCKED`.
- On Windows without POSIX/container isolation, untrusted uploads fail closed with `503 SOURCE_UNAVAILABLE` unless `allow_unisolated_worker=True` in `local`/`test`.

---

## 12. Implementation Tracker

Legend: `T1` unit/service, `T2` DB/migration, `T3` API contract, `T4` integration/worker, `T5` CI/gate. `[x]` only after verification command passes.

| # | Step | Code | T1 | T2 | T3 | T4 | T5 | Done |
|---|---|---|---|---|---|---|---|---|
| 1 | Deps + M3 catalog/imports migration + ORM/repos | [ ] | — | [ ] | — | — | — | |
| 2 | Catalog fingerprint, publish/refresh, ranked retrieval | [ ] | [ ] | [ ] | — | — | — | |
| 3 | Archive guard + streaming staging + TTL sweep | [ ] | [ ] | [ ] | — | — | — | |
| 4 | One-shot ingestion worker (`preview` & `materialize`) | [ ] | [ ] | — | — | [ ] | — | |
| 5 | Preview/confirm, HTTP routes & startup sweep | [ ] | [ ] | [ ] | [ ] | [ ] | [ ] | |
