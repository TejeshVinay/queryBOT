# TASK-03 — Metadata catalog and dataset ingestion (Master Plan Phase 03)

**Master plan reference:** §3 (storage contract, migrations M2/M3, config baseline), §5.1 (source registration, import lifecycle, metadata refresh), §5.3 (types), §6 Phase 03, §7 cases E01/E02/E11/E19/E25/E27
**Task file status:** Planned — not implemented
**Created:** 2026-12-12
**Depends on:** `task01.md` (M1, scope, settings, fixtures), `task02.md` (connector contract, isolated worker, `GET /api/sources`, registry)
**Unblocks:** `task04.md` (query service consumes catalog for SQL validation), `task05.md` (`search_catalog`/`describe_object` tools)

---

## 1. Goal

Publish an **authorized, versioned catalog** and a **safe import pipeline**:

1. Migration **M2**: `catalog_revisions`, `catalog_objects`, `catalog_columns`, `relationships`; one current revision per source, previous revisions immutable.
2. Migration **M3**: `imports` (staging record, preview document, state machine).
3. Discovery adapters that normalize DuckDB and Oracle metadata (`ALL_*` dictionaries restricted to configured schemas) into the `ObjectMeta` contract from `task02.md`.
4. Catalog publication service: candidate revision → fingerprint → atomic publish; unchanged fingerprint = no-op; failure preserves the current revision.
5. Catalog retrieval + API: exact/alias ranking, stable tie-break, bounded results, full object describe.
6. Upload staging with size/checksum/TTL, preview of CSV/XLSX in an isolated worker with ZIP and formula protections, explicit type overrides, duplicate-header rejection.
7. Confirm → typed DuckDB tables in the isolated worker → discover → publish source + catalog in one transaction; idempotent retry.
8. Oracle source registration/refresh wired to the same catalog semantics, with live execution gated.

**Exit criterion (plan §6, Phase 03):** CSV/XLSX preview and confirmation, transactional catalog revision, deterministic schema retrieval and correct permissions; live Oracle metadata gate tracked separately.

---

## 2. Scope

### In scope
- `backend/alembic/versions/0002_m2_catalog.py`, `0003_m3_imports.py`.
- `backend/app/catalog/` — `service.py` (publish/refresh), `retrieval.py` (search/describe), `adapters.py` (ObjectMeta ↔ rows).
- `backend/app/ingestion/` — `staging.py`, `preview.py`, `confirm.py`, `worker.py` (isolated parse/build process), `archive_guard.py`.
- `backend/app/isolation/protocol.py` (shared frame codec; `connectors/duckdb_worker/protocol.py` becomes a one-line re-export).
- `backend/app/routes/{catalog,imports}.py`; extend `routes/sources.py`.
- `backend/app/persistence/models.py` additions + `repositories.py` additions.
- Tests for all of the above.

### Out of scope
- SQL policy, query execution, results, artifacts → `task04.md`.
- Relationship *suggestions* (type/overlap probing) → R2, `task10.md`. M2 stores `origin` so suggestions can arrive later without migration.
- Profile stats → R2.
- Frontend import dialog / catalog explorer → `task09.md`.
- Live Oracle acceptance (Phase 11) — code + mock tests only here.

### Constraints carried from the master plan
- Import states: `received → staged → previewed → confirmed/materializing → published`, or `failed/expired`. **A preview never creates a queryable source.**
- “Reject invalid data atomically.” “A repeat confirmation should return the existing published source or a clear conflict, not create duplicates.”
- “Keep leading zeros and exact decimals as text when necessary.” “Never evaluate formulas.” “Label cached values.”
- “Collect a complete candidate revision … publish atomically. On unchanged fingerprint, retain current revision or record a no-op refresh. On failure, previous revision remains available.”
- “When a column or relationship changes, quarantine dependent memory definitions and examples until reviewed” — no memory exists yet; the dependency check is a no-op returning `pending_review=[]`.
- `catalog_revision` and `source.grant_epoch` must be available for every later result record.

---

## 3. Assumptions

| ID | Assumption | Basis |
|---|---|---|
| A-01 | `ObjectMeta`, `ColumnMeta`, `ForeignKeyMeta`, `RowBatch` come from `task02.md` unchanged. | Contract |
| A-02 | Imported sources store data in a per-source DuckDB file at `data/sources/{source_id}/data.duckdb` (configurable root). | Plan §3 “read-only source mount” |
| A-03 | `imports.id` is the opaque staging identifier; the client never learns a filesystem path. | Plan §5.1 “opaque staging ID” |
| A-04 | Import TTL defaults to 24h (`import_staging_ttl_seconds=86400`); the plan fixes 24h for results, not staging, so this is a documented default. | Plan §5.1 “expiry” |
| A-05 | XLSX support covers `.xlsx` only; `.xls` and `.xlsm` are rejected (macros/legacy). | Plan §3 “openpyxl or equivalent safe XLSX reader” |
| A-06 | Oracle registration is performed by an operator with role `owner` or `data_owner`; the alias must already exist in `config/sources.yaml`. | Plan §5.1 “Only the service can resolve credentials” |
| A-07 | `sqlglot` is installed now because catalog canonicalisation and later SQL policy both need it; policy itself is `task04.md`. | Plan §3 stack |

---

## 4. Relevant files

| # | Path | Status | Responsibility |
|---|---|---|---|
| 1 | `backend/alembic/versions/0002_m2_catalog.py` | Create | M2 tables + `sources.current_catalog_revision_id` |
| 2 | `backend/alembic/versions/0003_m3_imports.py` | Create | M3 `imports` table |
| 3 | `backend/app/persistence/models.py` | Modify | `CatalogRevision`, `CatalogObject`, `CatalogColumn`, `Relationship`, `ImportRecord` |
| 4 | `backend/app/persistence/repositories.py` | Modify | `CatalogRepository`, `ImportRepository` |
| 5 | `backend/app/isolation/protocol.py` | Create | Shared 4-byte length + JSON frame codec (moved from `duckdb_worker/protocol.py`) |
| 6 | `backend/app/connectors/duckdb_worker/protocol.py` | Modify | `from app.isolation.protocol import *` shim |
| 7 | `backend/app/catalog/__init__.py` | Create | Package marker |
| 8 | `backend/app/catalog/adapters.py` | Create | `object_meta_to_rows()`, `rows_to_object_meta()` |
| 9 | `backend/app/catalog/fingerprint.py` | Create | `compute_fingerprint(objects: list[ObjectMeta]) -> str` |
| 10 | `backend/app/catalog/service.py` | Create | `CatalogService.refresh(source_id) -> RefreshResult`, `publish(candidate)` |
| 11 | `backend/app/catalog/retrieval.py` | Create | `search_objects(...)`, `describe_object(...)` |
| 12 | `backend/app/ingestion/__init__.py` | Create | Package marker |
| 13 | `backend/app/ingestion/archive_guard.py` | Create | ZIP entry/size/path checks, magic-byte sniffing |
| 14 | `backend/app/ingestion/staging.py` | Create | Stream upload to opaque staging, checksum, TTL sweep |
| 15 | `backend/app/ingestion/preview.py` | Create | Orchestrate isolated preview, normalize to `PreviewDocument` |
| 16 | `backend/app/ingestion/worker.py` | Create | Isolated process: CSV/XLSX parse + DuckDB materialize |
| 17 | `backend/app/ingestion/confirm.py` | Create | Type overrides, materialize, publish source+catalog transactionally |
| 18 | `backend/app/contracts/ingestion.py` | Create | `PreviewDocument`, `SheetPreview`, `ColumnPreview`, `TypeOverride` |
| 19 | `backend/app/routes/catalog.py` | Create | `GET /api/sources/{id}/catalog`, `GET /api/catalog/objects/{id}` |
| 20 | `backend/app/routes/imports.py` | Create | `POST /api/imports`, `GET /api/imports/{id}`, `POST /api/imports/{id}/confirm` |
| 21 | `backend/app/routes/sources.py` | Modify | `POST /api/sources/oracle`, `POST /api/sources/{id}/refresh` |
| 22 | `backend/app/settings.py` | Modify | staging root, TTL, XLSX guard limits, import worker limits |
| 23 | `backend/tests/test_migrations_m2_m3.py` | Create | up/down/up, constraints, one-current-revision |
| 24 | `backend/tests/catalog/test_fingerprint.py` | Create | Stable hash, no-op on equal, change on column order/type |
| 25 | `backend/tests/catalog/test_publish.py` | Create | Atomic publish, failure preserves current |
| 26 | `backend/tests/catalog/test_retrieval.py` | Create | Ranking, quoted identifiers, pagination, scope |
| 27 | `backend/tests/catalog/test_catalog_api.py` | Create | Endpoint contracts |
| 28 | `backend/tests/ingestion/test_archive_guard.py` | Create | Zip bomb, traversal, macro, encrypted |
| 29 | `backend/tests/ingestion/test_preview.py` | Create | Headers, types, formulas, limits, leading zeros |
| 30 | `backend/tests/ingestion/test_confirm.py` | Create | Atomicity, idempotent retry, failed sheet |
| 31 | `backend/tests/ingestion/test_imports_api.py` | Create | Multipart contract, 25 MiB, cross-user 404 |
| 32 | `backend/tests/catalog/test_oracle_registration.py` | Create | Role gate, alias gate, mocked refresh |

---

## 5. File-by-file / function-by-function audit

### M2 schema (exact)
| Table | Columns / constraints |
|---|---|
| `catalog_revisions` | `id UUID pk`; `source_id fk sources on delete cascade`; `workspace_id fk workspaces`; `rev int not null check (rev >= 1)`; `status text check in ('candidate','published','failed')`; `fingerprint text not null`; `failure_code text null`; `published_at timestamptz null`; `created_at timestamptz`; **uq(source_id, rev)**; index `(source_id, status)` |
| `catalog_objects` | `id`; `revision_id fk catalog_revisions on delete cascade`; `workspace_id`; `source_id`; `object_kind text check in ('table','view')`; `schema_name text`; `object_name text`; `qualified_name text`; `display_name text`; `comment text null`; `ordinal int`; **uq(revision_id, schema_name, object_name)**; index `(revision_id, qualified_name)` |
| `catalog_columns` | `id`; `object_id fk catalog_objects on delete cascade`; `revision_id`; `ordinal int`; `name text`; `canonical_name text`; `logical_type text check in (…)`; `native_type text`; `nullable bool`; `is_primary_key bool`; `comment text null`; **uq(object_id, name)**, **uq(object_id, canonical_name)** |
| `relationships` | `id`; `revision_id`; `name text`; `from_object_id`; `to_object_id`; `key_pairs jsonb not null` (ordered `[["col","ref_col"], …]`); `cardinality text check in ('one_to_one','one_to_many','many_to_one','many_to_many','unknown')`; `origin text check in ('declared','suggested','approved')`; `evidence jsonb null`; `approved_by UUID null`; `approved_at timestamptz null`; **uq(revision_id, name)** |
| `sources` (alter) | add `current_catalog_revision_id UUID null` + FK to `catalog_revisions(id)` via `use_alter=True` (circular); add `catalog_rev int null` mirroring the current revision number for cheap joins |

**One current revision invariant:** enforced by the service (`UPDATE sources SET current_catalog_revision_id=…` in the publish transaction) plus a test that two published revisions for one source leaves exactly one pointer. A partial unique index is deliberately *not* used because previous revisions remain `published` by design.

### M3 schema
`imports`: `id UUID pk`; `workspace_id`; `owner_user_id fk users`; `filename text`; `content_type text`; `size_bytes bigint`; `checksum_sha256 text`; `state text check in ('staged','previewed','confirmed','published','failed','expired')`; `preview jsonb null`; `source_id UUID null fk sources`; `failure_code text null`; `expires_at timestamptz not null`; `created_at`, `updated_at`; index `(workspace_id, owner_user_id, state)`.

### `catalog/fingerprint.py`
```python
def compute_fingerprint(objects: Sequence[ObjectMeta]) -> str
```
Canonical JSON: objects sorted by `(schema_name, object_name)`; columns by `ordinal`; keys ordered; every field except comments included (comment-only changes must **not** create a revision — assert it). `json.dumps(..., sort_keys=True, separators=(",",":"))` → SHA-256 hex.

### `catalog/service.py`
```python
@dataclass(frozen=True)
class RefreshResult:
    source_id: UUID
    revision_id: UUID
    rev: int
    no_op: bool
    fingerprint: str
    object_count: int
    pending_review: list[UUID]   # memory quarantine hook; empty until task08

class CatalogService:
    def __init__(self, session: Session, registry: ConnectorRegistry) -> None
    def refresh(self, scope: RequestScope, source_id: UUID) -> RefreshResult
    def _publish(self, source, candidate_objects, fingerprint) -> RefreshResult
```
`refresh` order (exact):
1. `registry.resolve(scope, source_id, session)` (authorization + alias + kind) → connector.
2. `connector.discover()` → `list[ObjectMeta]`; empty list is a valid empty catalog (record, do not fail).
3. `fingerprint = compute_fingerprint(objects)`.
4. Current published revision exists and fingerprint equal → insert nothing, return `no_op=True`.
5. Else create `catalog_revisions(status='candidate', rev=current_rev+1)`, bulk insert objects/columns/relationships, then in the **same transaction** set `status='published'`, `published_at`, and `sources.current_catalog_revision_id`/`catalog_rev`.
6. Any exception → transaction rollback; previous revision untouched; log `event="catalog.refresh_failed"` with `source_id`, `error_code`.

### `catalog/retrieval.py`
```python
@dataclass(frozen=True)
class CatalogHit:
    object_id: UUID; qualified_name: str; display_name: str; object_kind: str; score: int; comment: str | None

def search_objects(session, *, workspace_id, source_id, revision_id, query: str,
                   object_kind: str | None, limit: int, offset: int) -> tuple[list[CatalogHit], int]
def describe_object(session, *, workspace_id, object_id) -> ObjectDescription
```
Ranking (deterministic, testable): exact `qualified_name` match (100) > exact `object_name` (90) > case-insensitive exact (85) > `canonical_name`/alias startswith (70) > token-prefix (60) > substring in comment (40). Tie-break: `qualified_name` ascending. `limit` default 20, max 50 (`INVALID_ARGS` above).
`describe_object` returns object + ordered columns + declared/approved relationships with `origin` labels. Suggested relationships are returned but flagged; nothing consumes them yet.

### `ingestion/archive_guard.py`
```python
def inspect_xlsx(path: Path, *, max_entries: int, max_uncompressed_bytes: int) -> None
def sniff_upload(filename: str, head: bytes) -> Literal["csv","xlsx"]
```
Checks (each raises `AppError(INVALID_ARGS)` with a column/file-level reason, never raw cell content):
- extension in `{.csv,.xlsx}` (case-insensitive); `.xls/.xlsm/.zip` rejected
- XLSX magic `PK\x03\x04`; OLE/encrypted header `\xD0\xCF\x11\xE0` → reject
- entry count, per-entry size, total uncompressed size, no absolute paths, no `..`, no symlink entries
- CSV: valid UTF-8 (BOM allowed and stripped), header present, ≤ `import_max_rows` after parse

### `ingestion/worker.py`
Reuses `isolation/protocol.py`. Ops:
- `{"op":"preview_workbook","path":…,"max_rows":…,"max_sheets":…}` → `PreviewDocument` JSON
- `{"op":"preview_csv","path":…,"max_rows":…}` → `PreviewDocument`
- `{"op":"materialize","path":…,"target":…,"sheets":[…],"overrides":[…]}` → `{"tables":[…],"rows":[…]}`
- `{"op":"close"}`
Must set `openpyxl.load_workbook(read_only=True, data_only=False)` for the *formula scan* pass and `data_only=True` for the *value* pass. A formula cell with no cached value → `INVALID_ARGS` with `sheet`/`cell_ref` only (no formula text). A formula cell with a cached value → included with `cached_value=true` in `ColumnPreview.warnings`.

### `ingestion/staging.py`
```python
class ImportStaging:
    def __init__(self, root: Path, settings: Settings) -> None
    def create(self, scope: RequestScope, upload: UploadFile) -> ImportRecord      # streams, caps, hashes
    def path_for(self, import_id: UUID) -> Path
    def sweep_expired(self, now: datetime) -> int                                  # bounded batch, e.g. 100
```
Streaming cap: accumulate `size_bytes`; on exceed → `INVALID_ARGS` (“file exceeds 25 MiB”) and delete the partial file. Checksum computed while streaming. Staging path: `{root}/{import_id}/upload.bin`; never derived from the client filename.

### `ingestion/preview.py`
`preview_import(scope, import_id) -> PreviewDocument`, spawns the ingestion worker (same client pattern as `DuckDBWorkerClient`, factored into a shared `IsolatedProcess` helper — see Step 4), stores `preview` JSON and moves state `staged → previewed`.

`PreviewDocument` (contract, also used by the UI in `task09.md`):
```python
class SheetPreview(BaseModel):
    name: str
    row_count: int
    columns: list[ColumnPreview]
    warnings: list[str]

class ColumnPreview(BaseModel):
    header: str                 # original, exactly as in the file
    canonical_name: str         # unique SQL-safe identifier
    inferred_type: str          # logical type
    override_allowed: bool
    cached_value: bool
    warnings: list[str]         # e.g. "leading_zeros_preserved_as_text", "date_format_ambiguous"

class PreviewDocument(BaseModel):
    import_id: UUID
    kind: Literal["csv","xlsx"]
    sheets: list[SheetPreview]
    duplicate_headers: list[str]      # non-empty → confirm blocked
    expires_at: datetime
```

### `ingestion/confirm.py`
```python
def confirm_import(scope, import_id, request: ConfirmRequest) -> PublishImportResult
```
Order (exact):
1. Load import for `(workspace_id, owner_user_id)`; absent → `404`; `expired` → `410`.
2. State `published` → return existing `source_id` (idempotent, `200` semantics).
3. Re-verify: checksum matches file, expiry not passed, selected sheets ⊆ preview sheets, overrides only on preview columns, no duplicate canonical names after override.
4. Create source-bound DuckDB file at `{data_root}/{source_id}/data.duckdb`, then worker `materialize` (typed tables, text for leading-zero IDs, DECIMAL for exact decimals).
5. `catalog_service.refresh` inside the same DB transaction as the `sources` insert; file publication happens **before** the transaction makes the source discoverable (write to temp name, `os.replace` after commit; orphan sweep on startup).
6. Set import state `published`, `source_id`.
On any failure: delete the temp file, leave the import in `failed` with `failure_code`, publish nothing.

### `routes/imports.py`
| Method | Path | Behaviour |
|---|---|---|
| POST | `/api/imports` | multipart `file` → `201 {import_id, kind, sheets:[name], expires_at}`; 25 MiB cap; no source created |
| GET | `/api/imports/{id}` | owner-scoped `PreviewDocument`; `404` otherwise; `410` if expired |
| POST | `/api/imports/{id}/confirm` | `{selected_sheets:[str], overrides:[{sheet,header,canonical_name,type}], expected_checksum}` → `201 {source_id, catalog_revision, rev}`; `409` on duplicate canonical names; `410` expired |

### `routes/catalog.py`
| Method | Path | Behaviour |
|---|---|---|
| GET | `/api/sources/{id}/catalog` | `q`, `object_kind`, `limit` (≤50), `offset` → `{revision, rev, total, items:[CatalogHit]}`; `404` unauthorised; `409` if no published revision |
| GET | `/api/catalog/objects/{object_id}` | full describe; `404` if object belongs to another workspace/source |

### `routes/sources.py` additions
| Method | Path | Behaviour |
|---|---|---|
| POST | `/api/sources/oracle` | `{alias, display_name}`; role `owner`/`data_owner`; alias must exist in `config/sources.yaml` with `kind=oracle`; creates source (`connection_ref=alias`, `grant_epoch=1`, grant row for workspace) then calls `CatalogService.refresh`; returns `201 {source_id, rev}`; live failure → source stays inactive, `202` with `refresh_failed`, never a fake catalog |
| POST | `/api/sources/{id}/refresh` | operator-only; `200 {rev, no_op, object_count}` or `202 {revision_id}` for long refresh; failure preserves current revision |

### `settings.py` additions
`staging_root: str = "data/staging"`, `data_root: str = "data/sources"`, `import_staging_ttl_seconds: int = 86_400`, `xlsx_max_entries: int = 512`, `xlsx_max_entry_uncompressed_bytes: int = 20_971_520`, `preview_sample_rows: int = 20`, `catalog_search_default_limit: int = 20`, `catalog_search_max_limit: int = 50`, `ingestion_worker_memory_limit: str = "512MB"`, `ingestion_worker_timeout_seconds: int = 60`.

---

## 6. Backend dataflow

```
POST /api/imports (multipart)
  └─ get_scope → ImportStaging.create (stream, 25 MiB cap, sha256, TTL)
       → imports(state='staged') → 201 {import_id}

GET /api/imports/{id}
  └─ owner check → IsolatedProcess(ingestion.worker) preview_* 
       → PreviewDocument stored on imports(preview), state='previewed'

POST /api/imports/{id}/confirm
  └─ validate state/checksum/expiry/overrides
       → IsolatedProcess materialize → data/sources/{id}/data.duckdb (temp → replace)
       → INSERT sources (transaction)
       → CatalogService.refresh(connector=DuckDBConnector)
            → discover() → fingerprint → catalog_revisions(candidate)
            → objects/columns/relationships → publish + sources.current_catalog_revision_id
       → imports.state='published'
       → 201 {source_id, catalog_revision, rev}

GET /api/sources/{id}/catalog
  └─ require_source_access → retrieval.search_objects (ranked, bounded) → JSON

POST /api/sources/{id}/refresh
  └─ operator role → CatalogService.refresh → no_op | new revision
```

---

## 7. Database impact

- **M2**: four tables + two `sources` columns (see §5). Previous revisions remain `published` and immutable; only the pointer moves. Deleting a source cascades revisions → objects → columns (relationships first via explicit ordering in the migration).
- **M3**: `imports` table; `source_id` nullable until published.
- Atomicity rule: catalog publish and `sources.current_catalog_revision_id` update share one transaction. A failed refresh leaves zero orphan `candidate` rows (rolled back) or, for a long-running refresh that stages in a separate transaction, a `candidate` row that is periodically cleaned (documented sweep).
- Fresh + upgrade tests required (M1→M2→M3 and downgrade M3→M2→M1).

---

## 8. Neo4j impact

**None.** Catalog objects and relationships live in PostgreSQL exactly as the plan specifies (“PostgreSQL search first”, no graph database in R1). `relationships` is a relational adjacency table, not a graph store.

---

## 9. Frontend impact

**No UI in this task.** The contracts below are frozen here because the import dialog and catalog explorer (`task09.md`) bind to them:
- `PreviewDocument` / `SheetPreview` / `ColumnPreview` shapes (§5).
- `GET /api/sources/{id}/catalog` item shape (`CatalogHit`).
- Error codes surfaced to the dialog: `INVALID_ARGS`, `CONFLICT`, `NOT_FOUND`, `REQUEST_EXPIRED` (410).

No file under `frontend/` changes.

---

## 10. API endpoints involved

| Method | Path | Auth | Success | Errors |
|---|---|---|---|---|
| POST | `/api/imports` | Bearer + member | `201 {import_id,kind,sheets,expires_at}` | `401`,`413`→`422 INVALID_ARGS` (cap) |
| GET | `/api/imports/{id}` | Bearer + owner | `200 PreviewDocument` | `404`,`410` |
| POST | `/api/imports/{id}/confirm` | Bearer + owner | `201 {source_id,catalog_revision,rev}` | `404`,`409`,`410`,`422` |
| GET | `/api/sources/{id}/catalog` | Bearer + source access | `200 {revision,rev,total,items}` | `404`,`409` |
| GET | `/api/catalog/objects/{id}` | Bearer + source access | `200 ObjectDescription` | `404` |
| POST | `/api/sources/oracle` | `owner`/`data_owner` | `201 {source_id,rev}` | `403`,`404`,`422` |
| POST | `/api/sources/{id}/refresh` | `owner`/`data_owner` | `200 {rev,no_op,object_count}` / `202` | `403`,`404`,`409` |

Note: the 25 MiB cap is a client error (`INVALID_ARGS`, 422) rather than 413, to match the plan’s envelope vocabulary; document this in the OpenAPI description.

---

## 11. Implementation plan (small steps)

**Step 1 — M2 migration.**
- Create `0002_m2_catalog.py`, extend `persistence/models.py`.
- Verify: up/down/up; `uq(catalog_revisions.source_id, rev)`; deleting a revision cascades; `sources.current_catalog_revision_id` FK exists after `use_alter`.

**Step 2 — Shared frame codec + ingestion worker skeleton.**
- Create `isolation/protocol.py`; replace `duckdb_worker/protocol.py` with a re-export; add `ingestion/worker.py` with `close` op only; factor `IsolatedProcess` out of `DuckDBWorkerClient`.
- Verify: `task02` connector tests still pass unchanged; worker starts, answers `close`, exits 0.

**Step 3 — Archive guard.**
- Create `ingestion/archive_guard.py`; tests for zip bomb, traversal, macro, encrypted, oversized entry.
- Verify: each case raises `INVALID_ARGS` and leaves no temp file.

**Step 4 — CSV/XLSX preview.**
- Create `contracts/ingestion.py`, `ingestion/preview.py`, worker `preview_*` ops, type inference (integer/decimal/string/date/timestamp/boolean).
- Verify: `fixtures/alerts/alerts.csv` → 5 columns, `Alert ID` inferred as **string** because of leading zeros, `row_count=10`; `alerts.xlsx` → sheets `alerts` + `alert_events`; month names/ambiguous dates produce `date_format_ambiguous`; formula-like literal `=SUM(A1:A2)` stays a string and is **not** evaluated.

**Step 5 — Staging + `POST /api/imports`.**
- Create `ingestion/staging.py`, `routes/imports.py` (create/get), M3 migration.
- Verify: 25 MiB + 1 byte rejected and file removed; checksum stored; cross-user `GET` → 404; expired → 410 (time-travel via injected clock).

**Step 6 — Catalog fingerprint + publish service.**
- Create `catalog/{fingerprint,adapters,service}.py`.
- Verify: two identical `discover()` results → `no_op=True`, one revision total; a column type change → new rev; a comment-only change → `no_op=True`; simulated insert failure → current pointer unchanged.

**Step 7 — Catalog discovery adapter.**
- Reuse `DuckDBConnector.discover()` delivered in `task02.md` (Step 7 there); add `catalog/adapters.py` (`object_meta_to_rows` / `rows_to_object_meta`) and qualified-name canonicalisation. Do not reimplement discovery.
- Verify: fixture objects, column order, PK order; `qualified_name` preserves quoted case (e.g., `"Alert ID"`); `rows_to_object_meta(object_meta_to_rows(x)) == x` round-trips for the fixture.

**Step 8 — Confirm + materialize.**
- Create `ingestion/confirm.py`, worker `materialize` op; wire `POST /api/imports/{id}/confirm`.
- Verify: CSV confirmed → source + revision published, `SELECT COUNT(*)` = 10; selected-sheet failure publishes nothing (no source row, no DuckDB file); retry returns the same `source_id`; override `Alert ID → string` preserved; override to `integer` rejected because of leading zeros unless named explicitly (documented rule).

**Step 9 — Catalog retrieval + APIs.**
- Create `catalog/retrieval.py`, `routes/catalog.py`.
- Verify: E11 “list tables” returns objects without any query execution (assert connector `execute_readonly` call count = 0); ranking ties broken by `qualified_name`; `limit=51` → `INVALID_ARGS`; revoked source → 404; quoted identifiers round-trip.

**Step 10 — Oracle registration/refresh wiring.**
- Reuse `OracleConnector.discover()` delivered in `task02.md` (Step 8 there, mock-verified); add `allowed_schemas` filtering in `catalog/adapters.py` and the two routes.
- Verify: non-operator → 403; unknown alias → 422; alias of wrong kind → 422; mocked refresh publishes a revision; objects outside `allowed_schemas` are dropped with a warning; mocked failure leaves `active=false` and no catalog; repeated refresh with identical mock rows → `no_op`.

**Step 11 — Startup sweep + docs.**
- Orphan temp DuckDB file sweep, expired import sweep on lifespan; document in `README.md`.
- Verify: a temp file older than the TTL is removed once; sweep is bounded (≤100 rows/tick).

---

## 12. Test plan

| ID | File | Test | Asserts |
|---|---|---|---|
| T-01 | `test_migrations_m2_m3.py` | `test_upgrade_downgrade_upgrade` | identical schema snapshot |
| T-02 | `test_migrations_m2_m3.py` | `test_revision_unique_per_source` | duplicate `rev` rejected |
| T-03 | `test_migrations_m2_m3.py` | `test_delete_source_cascades_catalog` | no orphan rows |
| T-04 | `test_fingerprint.py` | `test_identical_objects_no_new_revision` | `no_op=True` |
| T-05 | `test_fingerprint.py` | `test_comment_only_change_is_noop` | no revision |
| T-06 | `test_fingerprint.py` | `test_type_or_order_change_new_revision` | `no_op=False` |
| T-07 | `test_publish.py` | `test_failed_publish_preserves_current` | pointer + row counts unchanged |
| T-08 | `test_publish.py` | `test_one_current_pointer` | exactly one |
| T-09 | `test_retrieval.py` | `test_exact_beats_prefix` | ordering stable |
| T-10 | `test_retrieval.py` | `test_quoted_identifier_preserved` | `"Alert ID"` intact |
| T-11 | `test_retrieval.py` | `test_pagination_total` | total independent of offset |
| T-12 | `test_catalog_api.py` | `test_list_tables_no_execution` | connector execute count 0 |
| T-13 | `test_catalog_api.py` | `test_limit_over_max_422` | `INVALID_ARGS` |
| T-14 | `test_catalog_api.py` | `test_revoked_source_404` | envelope, no name |
| T-15 | `test_archive_guard.py` | `test_zip_bomb_rejected` | entry/size caps |
| T-16 | `test_archive_guard.py` | `test_path_traversal_rejected` | `../` entry |
| T-17 | `test_archive_guard.py` | `test_encrypted_and_macro_rejected` | OLE magic, `.xlsm` |
| T-18 | `test_preview.py` | `test_leading_zero_inferred_as_text` | `0001` string, warning |
| T-19 | `test_preview.py` | `test_uncached_formula_rejected` | `INVALID_ARGS`, no formula text |
| T-20 | `test_preview.py` | `test_cached_formula_labelled` | `cached_value=True` |
| T-21 | `test_preview.py` | `test_duplicate_headers_blocked` | `duplicate_headers` non-empty |
| T-22 | `test_preview.py` | `test_ten_sheet_limit` | 11th sheet rejected |
| T-23 | `test_confirm.py` | `test_csv_publish` | 10 rows, source+rev |
| T-24 | `test_confirm.py` | `test_failed_sheet_publishes_nothing` | no source, no file |
| T-25 | `test_confirm.py` | `test_retry_idempotent` | same `source_id`, one revision |
| T-26 | `test_confirm.py` | `test_expired_import_410` | no publish |
| T-27 | `test_imports_api.py` | `test_25_mib_cap` | 422, temp removed |
| T-28 | `test_imports_api.py` | `test_cross_user_404` | no existence leak |
| T-29 | `test_oracle_registration.py` | `test_member_cannot_register` | 403 |
| T-30 | `test_oracle_registration.py` | `test_unknown_alias_422` | alias not echoed |
| T-31 | `test_oracle_registration.py` | `test_refresh_failure_keeps_previous` | old rev still current |

### Database validation
- After T-23, query directly: `SELECT count(*) FROM catalog_objects WHERE revision_id = <rev>` = 2 (`alerts`, `alert_events`) and `SELECT count(*) FROM catalog_columns …` = 8 (5 + 3); confirm `sources.catalog_rev` equals `catalog_revisions.rev`.
- Confirm no `candidate` rows remain after a successful or failed refresh.

### End-to-end (this task)
1. Upload `fixtures/alerts/alerts.csv` → preview → confirm → `GET /api/sources/{id}/catalog?q=alerts` → 1 hit → `GET /api/catalog/objects/{id}` → 5 columns with logical types.
2. Repeat confirm → same `source_id`, `rev` unchanged.
3. Upload `alerts.xlsx` → select `alerts` + `alert_events` → confirm → both discoverable.
4. Revocation: flip source `active=false` → catalog 404.
5. Live Oracle: `BLOCKED` unless credentials exist; record separately.

---

## 13. Logging / debugging notes

- `event="import.staged"` `{import_id, size_bytes, checksum_prefix}` (8 chars), no filename.
- `event="import.previewed"` `{import_id, kind, sheet_count, row_counts}` — never cell values.
- `event="import.confirmed"` `{import_id, source_id, revision_id, rev, table_count}`.
- `event="catalog.refresh"` `{source_id, rev, no_op, object_count, duration_ms, error_code}`.
- `event="catalog.published"` `{source_id, revision_id, fingerprint_prefix}`.
- Debug: if confirm returns 409, check `preview.duplicate_headers`; if catalog search misses a table, check the fingerprint no-op path first (a stale pointer is more common than a ranking bug).

---

## 14. Tracker

Legend — `T1` unit/service, `T2` DB/migration, `T3` API contract, `T4` integration (worker/driver), `T5` end-to-end/manual. `—` = not applicable.

| # | Step | Code | T1 | T2 | T3 | T4 | T5 | Done |
|---|---|---|---|---|---|---|---|---|
| 1 | M2 catalog migration | [ ] | — | [ ] | — | — | — | |
| 2 | Shared frame codec + ingestion worker skeleton | [ ] | [ ] | — | — | [ ] | — | |
| 3 | Archive/ZIP guard | [ ] | [ ] | — | — | [ ] | — | |
| 4 | CSV/XLSX preview + type inference | [ ] | [ ] | — | — | [ ] | — | |
| 5 | Staging + M3 + `POST/GET /api/imports` | [ ] | [ ] | [ ] | [ ] | — | — | |
| 6 | Fingerprint + catalog publish service | [ ] | [ ] | [ ] | — | — | — | |
| 7 | DuckDB discovery adapter | [ ] | [ ] | — | — | [ ] | — | |
| 8 | Confirm + materialize + publish source | [ ] | [ ] | [ ] | [ ] | [ ] | — | |
| 9 | Retrieval + catalog APIs | [ ] | [ ] | — | [ ] | — | [ ] | |
| 10 | Oracle discovery + registration/refresh | [ ] | [ ] | — | [ ] | [ ] | — | |
| 11 | Startup sweeps + docs | [ ] | [ ] | [ ] | — | — | [ ] | |

---

## 15. Open questions / risks

| ID | Type | Item | Handling |
|---|---|---|---|
| R-01 | Risk | Preview and materialize run in a subprocess that must read the upload; on Windows this cannot be truly isolated. | Same gate as `task02`; staging root is outside the repo data dir and deleted after materialize. |
| R-02 | Risk | XLSX formula policy: openpyxl cannot distinguish “cached empty” from “no cache”. | Treat `data_only` value `None` with a formula present as **uncached** → reject; document the false-negative case and let the user re-save with values. |
| R-03 | Risk | Date inference for ambiguous values (`01/02/2026`). | Never guess: infer only ISO-8601 and unambiguous `dd-Mon-yyyy`; otherwise string + `date_format_ambiguous` warning + explicit override. |
| R-04 | Risk | Materialize could exceed the 100k row cap after overrides. | Re-check row count during materialize; abort with `INVALID_ARGS` before writing any table. |
| R-05 | Risk | `os.replace` across filesystems (temp on another volume) fails. | Create the temp file in the same directory as the target; assert in T-23. |
| R-06 | Risk | Comment-only fingerprint no-op may hide a genuinely new comment needed for retrieval. | Accepted for R1: retrieval reads the current revision's comment from the DB, and a separate explicit “refresh comments” action can force a revision later. Document it. |
| R-07 | Question | Should `alert_events` become a view or a table on import? | Table (immutable snapshot); views only when Oracle discovery reports them. |
| R-08 | Question | Oracle `ALL_*` visibility vs DBA-approved object list. | Compare discovered objects against a configured allowlist per alias (`allowed_schemas`); extra objects are dropped with a warning, never published. |
| R-09 | Blocked | Live Oracle catalog readiness (version, composite keys, date binds, decimal fidelity, pool lifecycle). | `BLOCKED` until credentials; never converted to pass. |
| R-10 | Risk | `imports.preview` JSON could grow with 10 sheets × many columns. | Cap stored preview to `preview_sample_rows` per column and column metadata only; assert payload < 1 MiB in T-21. |
