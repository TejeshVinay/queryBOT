# QueryBOT — MVP master implementation plan

**Version:** 4.0 — simplified, six-phase delivery plan  
**Date:** 12 December 2026  
**Status:** Proposed revision; Phase 1 reported complete locally, all later phases planned  
**Purpose:** One authoritative implementation specification for deriving granular task files. This document replaces v3.0 as the immediate delivery roadmap, not as an instruction to rewrite the existing code. It does not assign new task IDs, estimate durations, or mark unverified work complete.

## 1. Product objective and release boundaries

QueryBOT is a conversational AI analyst for structured data. A user selects an authorized Oracle reporting database or imports a CSV/XLSX dataset, asks a natural-language question, and receives an explanation backed by a real SQL execution. They can inspect the executed query, expand its saved data in an Excel-like grid, and download the same data as an XLSX file. Follow-ups preserve the intended source, date range, filters and analytical meaning. The agent can discover any authorized table, inspect relevant schema, select tools, run several queries when necessary, and learn explicitly confirmed business knowledge. The backend owns execution and authorization; the model is replaceable.

The first objective is the working analyst, not a general-purpose agent platform. Build the smallest complete path first and make each later change address a product requirement or an observed failure. Keep the documentation detailed and the code simple. Do not trade security or correctness for shorter code.

### 1.1 Milestones

| Milestone | Must demonstrate | Not required yet |
|---|---|---|
| Data engine (end of Phase 2) | Import, discover metadata, execute a validated query, save typed rows, read a page and export identical XLSX without an LLM | General agent, polished UI |
| Core analyst (end of Phase 3) | Real model chooses schema/query tools, returns grounded results, handles basic follow-ups and ambiguity; scripted provider also passes deterministic tests | Long-term memory, polished UI, generic workflow framework |
| Functional MVP (end of Phase 4) | Full browser journey with source/model selection, conversation persistence, interactive grid, SQL inspection and Excel download | Rich memory management, arbitrary profiling, production-scale deployment |
| Intelligent MVP (end of Phase 5) | Persistent definitions and feedback, verified examples, bounded context over longer chats, multi-query comparison and basic charts; second provider validated if not already | Multiple cooperating agents, unrestricted code execution |
| Deployment-ready MVP (end of Phase 6) | Real Oracle and both approved model providers tested, effective isolation, access controls, retention, recovery and reproducible release checks | Distributed architecture, speculative extensibility |

A workbook-only local demonstration may proceed while Oracle credentials are unavailable. It is not a completed Oracle integration or a deployment-ready MVP. Similarly, local fixtures can be used without the production sandbox only under an explicit fixture-only mode; arbitrary user uploads and model-generated SQL against untrusted sources must remain unavailable until the effective isolation gate passes. Use synthetic data for model trials unless the data owner has approved the provider and data policy.

### 1.2 Scope classification

| Area | Immediate implementation (Phases 2–4) | Later MVP work (Phases 5–6) | Not in this MVP |
|---|---|---|---|
| Sources | Oracle reporting alias; CSV/XLSX materialized as DuckDB tables; one source per thread | Live Oracle verification, entitlement/revocation procedures | Cross-source joins, arbitrary connection URLs, other database types |
| Catalog | Authorized table/view and column metadata; declared keys and comments; keyword search; explicit refresh | Verified joins and examples, bounded profiling if required for evaluated questions | Graph database, automatic whole-database profiling, mandatory embeddings |
| Agent | Single bounded tool loop, clarification, error repair, structured evidence, basic follow-ups | Multi-query comparison, memory and longer context | Multi-agent supervisor, generic planning DSL, unrestricted code/shell, arbitrary MCP |
| Models | One approved live adapter and scripted test adapter; second adapter on same interface when available | Second live adapter conformance mandatory before deployment | Promise of arbitrary-model compatibility, custom model training |
| UI | Chat, source/model selector, upload preview, history, result grid, SQL, download, stop | Corrections, memory inspection, simple chart cards, accessibility improvements | Branching, rich document editor, BI dashboard builder |
| Infrastructure | Existing PostgreSQL/FastAPI/React; direct services; one application deployment; isolated data worker | Recovery, bounded retention, deployment tests and measured tuning | Microservices, message broker, Kubernetes, distributed agent state |

## 2. Current implementation and transition from v3

The execution transcript `session-9a755a2b-65a4-47dd-81c9-3cd638ea6359.md` reports Task 01 completed at Git HEAD `e9ac0c7`, clean working tree, nine commits, 100 backend tests, seven Oracle probe tests, three frontend tests, 11 independently recomputed fixture assertions, and `scripts/ci.ps1` exit 0. This is historical transcript evidence, not a fresh source audit or rerun. `task02.md` (`Pasted text(1).txt`) is explicitly planned and not implemented. Task 03 is reported planned. No evidence shows an actual chat-to-query agent working yet.

### 2.1 Preserve the completed foundation

- Existing FastAPI factory, typed settings, request ID, safe error envelope, logging, health/readiness, SQLAlchemy transaction helper, PostgreSQL, Alembic, authentication and scope guards.
- Existing M1 identity/source migration and schema, workspace/source authorization, grant epoch behavior, roles, OIDC verifier and local fixture identity. Do not replace them with weaker authentication just to simplify the plan.
- Existing `app/persistence/` layout for ORM/repositories; `app/models/` remains reserved for model integration. Keep ADRs and research register, dependency locks and CI scripts.
- Existing React/Vite/TypeScript shell; deterministic alerts fixture generator, independent verifier and Oracle probe. Extend the fixture if needed rather than create another competing fixture oracle.
- Existing local and test database setup. The transcript reports PostgreSQL 16.2 through pgserver because Docker was unavailable. Node 24 was used rather than target 22. Record and resolve supported versions before shared deployment; do not reinstall the whole stack merely to start the next task.

### 2.2 Corrections before opening data access

Published M1 is immutable. In a small follow-up migration, address the two known source-grant integrity defects: enforce the valid combinations of `subject_kind` and `subject_id` (workspace requires NULL; user requires a valid user ID) and prevent duplicate workspace grants for the same source and grant epoch. Inspect real schema and existing data; fail clearly or perform a documented safe deduplication of identical grants before adding the constraint. Add a user FK and check membership as appropriate to existing entitlement design. Test upgrade from M1 and fresh migration, cross-workspace denial and revocation. Do not rename indexes for cosmetic reasons. Update downstream migration dependencies. Preserve all prior tests.

### 2.3 Old-to-new roadmap mapping

| Previous v3 phase (or task) | Revised phase | Change |
|---|---|---|
| 00 research, 01 foundation / Task 01 | 1 | Preserve; targeted unresolved experiments performed only when their adoption decision is needed |
| 02 connectivity / Task 02 | 2 | Replace speculative worker RPC and snapshot abstractions with minimal connector and isolated execution path |
| 03 catalog/import / Task 03 | 2 | Simple normalized metadata and import publication; no semantic search platform |
| 04 SQL/result infrastructure | 2–3 | Build execution and artifacts first; minimal thread/run persistence only when agent needs it |
| 05 model/tools, 06 harness | 3 | Single provider interface and single bounded loop; no framework dependency by default |
| 07 context | 3 and 5 | Basic follow-ups early; compaction and historical retrieval later |
| 08 memory | 5 | Small scoped knowledge repository; no independent memory subsystems |
| 09 frontend | 4 | Early thin UI; first real user milestone |
| 10 advanced analysis | 5 | Bounded comparison, charts and second provider; only evaluated profiling |
| 11 readiness, 12 expansion | 6 | Required release checks; future expansion removed from immediate roadmap |

## 3. Target architecture and reuse decisions

```mermaid
flowchart TD
 UI[React chat workspace] --> API[FastAPI routes and scope guards]
 API --> A[Bounded agent loop]
 A --> M[Model adapter]
 A --> C[Context assembly: thread + catalog + knowledge]
 A --> T[Typed tool handlers]
 T --> CAT[Catalog service]
 T --> Q[SQL validation and query service]
 Q --> O[Oracle read-only connector]
 Q --> D[Isolated DuckDB execution]
 Q --> R[Saved typed result]
 API --> R
 R --> X[Grid page / XLSX / chart]
 C --> P[PostgreSQL]
 CAT --> P
 R --> P
 API --> P
```

Use a modular monolith. The model cannot access the database, credentials, arbitrary files, network or shell directly. Tools call deterministic application services. The same service handles a query whether it comes from a test, an agent tool or an authorized internal API. Do not duplicate SQL execution in a model adapter or frontend. Keep the worker a data-plane isolation boundary, not another agent. The actual data source owns data; PostgreSQL owns app state and bounded result payloads. No queue or second state store needed.

### 3.1 Stack and package ownership

Keep existing Python/FastAPI/Pydantic/SQLAlchemy/Alembic, PostgreSQL 16, React/TypeScript/Vite, uv/npm locks and existing testing harness. Add `python-oracledb`, DuckDB, a safe XLSX reader (e.g. openpyxl), SQLGlot, XlsxWriter and a provider SDK as required. Choose one table component (TanStack Table or AG Grid Community), and a chart library only in Phase 5. Do not install optional packages in advance. Use standard libraries for process supervision and JSON. All paths below are proposed extensions, not a mandate to reorganize existing files.

```text
backend/app/
  main.py settings.py db.py auth.py telemetry.py
  contracts/                  # shared errors, scope, typed values as needed
  persistence/                # existing ORM and repositories
  connectors/                 # base, oracle, duckdb, registry, small worker adapter
  catalog/                    # discover, store, search
  ingestion/                  # stage, preview, import
  query/                      # SQL policy, execution, deadlines
  artifacts/                  # saved results, page, export; charts later
  models/                     # provider interface and concrete adapters
  agent/                      # runtime, context, tools; verification functions
  memory/                     # Phase 5 only; definitions, feedback, examples
  routes/                     # HTTP, no duplicate business logic
frontend/src/                 # existing shell, chat, sources, artifacts, api
fixtures/alerts/              # existing independent test data
research/ docs/ evaluations/  # decisions, measured evals and operations
```

Use functions/modules before classes or registries where adequate. No base class with one implementation unless a known second source or model needs the shared contract. Avoid service factories, plugin discovery, event buses, custom dependency injection, generic workflow graph and extra interfaces just for future use.

### 3.2 GitHub research retained from v3

The prior repository review is carried forward, not repeated or freshly verified in this revision. The completed transcript reports a reuse register and provisional bounded custom loop ADR. No source copying or runtime adoption is implied. Keep the existing register rather than re-run all eight projects before writing useful code.

| Reference | Borrow now | Defer / avoid |
|---|---|---|
| [DB-GPT](https://github.com/eosphoros-ai/DB-GPT) | Connector/service separation, data agent workflow benchmark | Full fork or unverified Oracle adapter reuse; run same fixture only if reuse could materially reduce work |
| [Databao Agent](https://github.com/JetBrains/databao-agent) | Unified source and result contracts | Direct code/SDK dependency pending review of additional license terms |
| [LibreChat](https://github.com/LibreChat-AI/LibreChat) | Chat UX, model selection, normalized streaming event patterns | Whole Node/Mongo stack, durable replay framework |
| [Wren AI](https://github.com/Canner/WrenAI) | Small business glossary, approved relationships and metric grain in Phase 5 | Full semantic engine or imposing its documented Oracle 23ai+ requirement |
| [Vanna](https://github.com/vanna-ai/vanna) | Verified SQL example retrieval and correction pattern | Archived repository as production dependency; no unverified successful-query memory |
| [Microsoft Data Formulator](https://github.com/microsoft/data-formulator) | Result lineage and chart encodings | Unrestricted model-generated Python or broad transformation framework |
| [LangGraph](https://github.com/langchain-ai/langgraph) | Reference for bounded stateful tools | Dependency unless custom loop demonstrably fails to satisfy needed behavior |
| [Oracle Skills / SQLcl](https://github.com/oracle/skills/blob/main/db/sqlcl/sqlcl-mcp-server.md) | Oracle metadata and connectivity reference | Broad SQLcl tool exposure; direct driver is simpler for the scoped product |

For any actual reuse, inspect exact commit and file, license/notices, dependencies and integration fit. Record the decision in existing research register. A small focused spike can be run when a concrete problem arises. Do not count public descriptions as live validation or make benchmarking every repository a blocking project phase.

## 4. Phase 1 — Foundation (reported complete)

**Goal:** Preserve the working baseline and make the minimal integrity fix necessary before new source registration. This phase is not a new scaffold effort.

Review Git status, existing `task01.md`, migrations, settings, auth/guards and CI. Re-run the current local baseline once before changes. Reconcile actual symbols with the planned contracts. Add the grant integrity migration described above as the first dependent change, without altering M1. Keep fixture data and expected assertions as the test oracle. Update the existing plan/ADR references and lock any new dependencies as they are introduced. Keep unsupported environment capabilities visible in readiness. Do not mark the original research/live probe as passed.

**Exit:** Existing regression suite still passes, follow-up migration constraints are verified, no secrets are exposed, actual supported environment and blocked checks recorded. No further work on foundational abstractions unless required by Phase 2.

## 5. Phase 2 — Data engine

**Goal:** A working, secure data engine independent of the LLM. Implement in small vertical increments, beginning with the trusted alerts fixture. SQL generation and memory are not part of this phase. A thin internal test or CLI can prove the path; no public arbitrary SQL editor required.

### 5.1 Simplified Task 02: connection and execution boundaries

Retain the existing proposed connector package, but revise the contract rather than implement the previous 11 steps verbatim. Implement only operations the data engine requires: `discover`, `execute_readonly`, `close` and `probe` if needed for diagnostics. Add an execution ID and cancellation operation when the run service or caller needs it; the DuckDB supervisor already needs an ID for its job. No mandatory `SnapshotToken` hierarchy, generalized RPC protocol or plugin registry. One connector per source kind; resolution through the existing `SourceRepository` and immutable `RequestScope`. Each operation must reauthorize against current grants and compare the captured epoch if it belongs to a run.

Illustrative interface (adapt actual type names to existing contracts):

```python
class Connector(Protocol):
    dialect: str
    def discover(self, *, deadline: float) -> list[ObjectMeta]: ...
    def execute_readonly(self, request: QueryRequest) -> QueryResult: ...
    def close(self) -> None: ...

@dataclass(frozen=True)
class QueryRequest:
    execution_id: UUID
    sql: str
    binds: Mapping[str, TypedValue]
    deadline: float       # absolute monotonic deadline, server-owned
    max_rows: int
    max_bytes: int
```

A query result includes ordered columns, typed saved rows, saved count, whether additional rows were detected, truncation reason and safe duration. `ObjectMeta` contains schema, object name, table/view, comments, ordered columns and PK/FK/unique keys where available; column fields include physical name, logical/native type, nullable, ordinal, comment, optional precision and scale. Preserve physical quoted names; normalize only for search and import naming. Result columns need stable per-position IDs even if SQL aliases duplicate. Do not use `canonical_name` as the physical SQL identifier. Extend existing error codes rather than build a parallel hierarchy. Sanitize all exceptions before exposing or logging them.

#### Source resolution

Oracle aliases remain server-configured: alias, DSN, user, credential environment reference, configured allowed schemas, optional session timezone and current schema. No raw DSN/password accepted from chat or client. Only approved users can register/select configured aliases under the existing workspace/source grants. Keep one database identity per entitlement scope. If two users require different Oracle privileges, use separate configured sources/identities. Validate metadata access against the approved reporting scope, not just current schema or what a model requests.

Imported DuckDB sources are application-managed: PostgreSQL source ID and import revision resolve to a server-generated storage location beneath the configured storage root. No per-import YAML modifications; no user-controlled path. Prevent path traversal, symlink escape and cross-source access. Fixture aliases can be configured locally, but the real import route uses the managed path. Keep `registry.resolve(scope, source_id, session)` if consistent with actual code; return an authorized connector or binding without changing the caller's scope or grant epoch. An alias is not permission to access data.

#### DuckDB execution: minimum correct isolation

Use an established Linux container or verified OS sandbox, not a homegrown cross-platform sandbox. For initial local tests on Windows, a simple subprocess or in-process DuckDB test harness may run only fixed synthetic fixtures, with explicit `worker_isolated=false`. This mode must not accept arbitrary uploads or arbitrary model-generated queries; use a scripted approved fixture query set if demonstrating locally without isolation. Actual untrusted uploads and model-generated SQL on DuckDB require the isolated path. If Docker/WSL2 environment is unavailable, mark this gate blocked and continue fixture tests, not pretend POSIX means secure.

Prefer one-shot isolated job per import/query for the pilot. Parent passes a bounded JSON request through stdin (or a trusted per-job input file); worker returns one bounded JSON response or a small number of standard JSON lines if required by size. Do not invent binary framing, a multiplexed RPC server or custom worker pool. Use a documented consistent result byte measure including wire overhead and separate explicit transport maximum; ensure 10 MiB permitted result fits or reduce the cap explicitly. Bound reads as well as writes and stderr. Worker is non-root, no network, no secrets, read-only root and one authorized source file mount for queries, bounded writable scratch, CPU/memory/PID limits, no Docker socket or host storage exposed. Import mode may write only to a per-job staging directory and read only that upload. A trusted runner publishes outputs. Never launch unrestricted host commands constructed from model text. For shared deployment use an independently configured restricted job runner, not a general Docker socket in the API. Verify the effective boundary by trying reads of unrelated files and native network access inside the test worker; a Python socket mock is insufficient. WSL2 is a host environment, not isolation by itself.

Open DuckDB read-only for query mode. Configure external access and extension autoload/install restrictions and lock configuration before processing SQL (verify supported options in the pinned version). Enforce a single allowed read statement using the dialect parser or shared SQL policy, never split on semicolons. Allow valid semicolons inside literals. Reject settings changes, ATTACH, COPY, extension operations and external reads; parser is not a security sandbox. Do not use unsafe `preexec_fn` in threaded FastAPI. Enforce wall deadline in parent; terminate/reap the associated worker, remove scratch and distinguish timeout from cancellation. If a query is active, cancel it out-of-band (terminate its job), not by sending a cancel message to a synchronous blocked worker. Bound and drain stdout/stderr, avoid logging raw output. Start a new job for the next query. Revisit long-lived workers only if measured startup latency matters.

#### Oracle connector: direct driver first

Use python-oracledb Thin when the target environment permits; keep the existing probe. Start with normal connection acquisition and cleanup; driver-provided pooling is optional if connection latency warrants it. If using a pool, share it per approved source/identity, not per query, and close at application shutdown. Use explicit read-only grants; read-only transaction is defense in depth. Set server-controlled validated session timezone/schema using supported driver/SQL syntax (do not assume DDL binds work). Bind data values by name, not identifiers. Apply a monotonic total deadline covering acquisition, execution and fetch; driver call_timeout is per round trip and must be bounded by remaining time. Use connection cancellation where supported and avoid automatically replaying uncertain execution. Close cursor and release/close connection in `finally`, reset transaction/session state before reuse. Mock error, deadline, exact decimal and cleanup behavior; actual Oracle version, credentials, Thin/Thick mode, wallet and privilege verification remain live gates.

Discover tables/views, columns/comments and ordered composite keys through allowed Oracle dictionary views. Use separately generated placeholders for each configured owner in `IN`, not a single list bind. Do not expose unrelated schema objects, synonyms or database links unless explicitly supported and authorized. Only approved reporting objects are queryable. For now, single-query reads need no custom snapshot abstraction. Phase 5 comparisons should prefer one SQL statement; if multiple Oracle queries must reconcile exactly, use the same connection/read-only transaction for that specific operation. Do not call separately acquired connections a shared snapshot.

**Connector acceptance:** synthetic fixture `COUNT` of November alerts returns 6 with binds; preserve leading-zero IDs, dates and decimals; correct row/byte caps; invalid alias, missing credentials and foreign workspace denied; no external read/write; one-shot cancellation and cleanup verified; sandbox tests explicitly PASS/BLOCKED; Oracle mock does not imply live PASS. Add only relevant tests, not method-signature tests as a substitute for behavior.

### 5.2 Dataset ingestion and source registration (simplified Task 03)

Accept UTF-8 CSV and XLSX only. Start with a preview/confirm UX contract; do not build a data-cleaning platform. Enforce file size, sheet count, total row count and XLSX decompressed size limits before/during parsing in the isolated import job. Reject malformed file, macros/unsupported type, unsafe archive and ambiguous headers until corrected. Never evaluate spreadsheet formulas or fetch links; reject uncached formulas, label any accepted cached values as potentially stale. Infer conservative types, keep identifiers with leading zeros as text, preserve original header display label and unique safe SQL name. Let user choose sheets and correct inferred type/name before confirmation. Ambiguous dates remain text until explicit format/type selection. Invalid conversions report safe row/column information without echoing sensitive values into logs.

Stage upload under opaque server ID tied to user/workspace, checksum and expiry. Preview does not create a queryable source. Confirmation checks ownership, unchanged checksum and selected sheets/types; materialize all selected sheets as separate tables in a temporary database, discover metadata, then publish data source and catalog atomically from the user's point of view. Use database transaction for publication and remove/journal unpublished files if it fails. Confirmation retry returns existing result or conflict, not duplicate sources. Keep imported database immutable; a new upload is a new source. Grant access to importing user under existing scope, not automatic workspace sharing. Sweep expired staged files. Maintain simple import records; no general ingestion pipeline or arbitrary transformation rules.

Oracle registration creates the authorized source only after a probe/discovery succeeds; if unavailable, no active source published (or explicit unavailable status if existing model supports it). Separate fixture-only registration in local/test. `GET /api/sources` returns only authorized sources, safe display names, kind and availability. Never return secrets or filesystem paths.

**Acceptance:** CSV fixture creates 10 rows; XLSX selection creates correct tables; preview retains `0001`; invalid type/oversize/corrupt/foreign-owner confirmation cannot publish; repeated confirm safe; failure cleans staging; source list access rules unchanged.

### 5.3 Catalog and schema discovery

Persist authorized source metadata in PostgreSQL with a simple source-level revision. Existing source row points to current published catalog revision; catalog objects have stable qualified identifiers and ordered columns, key relationships where available and comments. Use one metadata refresh transaction: gather candidate, validate references, fingerprint, publish current revision; leave previous available on failure. No need for an elaborate history UI or graph engine. Imports discover once at publication; Oracle refresh on explicit action and when a schema error suggests refresh is needed. Quarantine dependent verified memory when relevant metadata changes in Phase 5. Avoid executing SELECT on every table during discovery.

Search by exact identifier, normalized name/alias and description, with stable ordering. Expand declared/approved join neighbors when useful. Agent can browse all authorized objects via pagination and `describe`, but only receives relevant bounded schemas per model call. Include key pairs and physical types. For Excel sheets, do not invent foreign keys; ask when required join is ambiguous. An obvious matching key can be proposed as an assumption and verified or confirmed, never silently treated as declared. SQL resolver must restrict physical objects against current source catalog and grant scope, independent of retrieval top-k.

**Acceptance:** import and Oracle-mock produce same metadata contract; quoted names and composite keys preserved; irrelevant or unauthorized objects absent; failed refresh preserves current catalog; search finds target by physical name and comment; complete authorized catalog remains browsable.

### 5.4 Safe SQL execution

Implement one query service used by all callers. Input is a source-bound, server-scoped request with dialect SQL, typed parameters and limits. Recheck access and catalog revision immediately before execution. Use SQLGlot with correct dialect to parse one SELECT/read CTE, resolve physical tables across aliases/nested scopes, deny unrecognized/side-effecting constructs, database links, external table functions, file/extension operations, locking and unsafe UDFs. Data parameters bound; identifiers resolved from authorized catalog and quoted. Handle no-parameter aggregates naturally. Do not allow raw arbitrary SQL at a public endpoint in MVP. Keep driver read-only grants and OS isolation as independent enforcement. Add a small negative corpus; expand when vulnerabilities or new supported constructs appear. A recoverable syntax/identifier error may later allow one model repair; no automatic replay of policy violation, timeout or uncertain execution.

Fetch bounded chunks; cap saved rows and encoded bytes, detect one extra row when feasible, never label an exactly-full result truncated without evidence. If unknown whether more rows exist, label unknown/limit reached. Preserve column order and fetch order; grid and Excel use the same snapshot. `COUNT(*)` aggregate over the full permitted population is not the same as count of saved preview rows. A successful query is not proof of semantic correctness; Phase 3 handles evidence and Phase 5 handles business grain. Define stable errors for SQL policy, syntax, timeout, cancellation, source unavailable, stale catalog and internal failures. Use existing envelope. Do not leak SQL errors containing protected identifiers or values to provider/logs.

### 5.5 Result storage, pagination and Excel export

Store one immutable bounded result per successful execution in PostgreSQL (simple JSONB payload or ordered chunks only if needed). Include ID, actor/workspace/source, source revision and grant epoch, executed SQL with placeholders, allowed parameter metadata, column types, rows, saved count, truncation flags, created/expiry times. Use separate query execution record only if actual audit/failure needs justify it; do not build an artifact service graph. If execution fails, no successful result record. Source data changes cannot change a saved result. Authorization checked on every read and export; expired result returns explicit state, no automatic rerun. Use existing retention setting (24h pilot) unless explicitly changed with owner approval. Expired result message retains permitted summary and clear indicator.

Logical data types: null, boolean, integer, decimal, float, string, date, timestamp, timestamp with timezone. Tag large integers and exact decimals as strings to avoid JS precision loss; retain timezone/precision metadata. Unsupported LOB/binary values reject or bounded clearly labeled representation. Oracle empty-string semantics are source-specific. Grid pages by offset/limit over saved ordering, default 100, max 500. Excel export reads same result, never executes SQL again. XlsxWriter writes formula-like text literally, disables auto formula/URL conversion; exact decimals/large ints written as text if Excel numeric fidelity would be lost. Preserve headers/order/types as practical and document precision fallback. Safe download name; no secrets in filename. No arbitrary spreadsheet formulas, pivot engine or Excel editing yet.

**Phase 2 exit:** using the existing fixture, upload/confirm (or fixture-only equivalent if sandbox blocked), discover, execute safe SQL, return typed saved result, page and download; verify grid/export parity and no requery. Check source grants, limits, negative SQL and isolation. Mock Oracle query path passes; live Oracle/sandbox not claimed complete unless actually verified. Data engine usable from agent without refactor.

## 6. Phase 3 — Core AI agent

**Goal:** QueryBOT understands a question, finds relevant schema, uses tools to execute SQL, verifies the result and answers conversationally. Establish basic follow-up behavior now, not after the UI or advanced memory. Use the data engine from Phase 2; no separate agent-specific database layer.

### 6.1 Model integration

Choose one actual provider for first live proof and a deterministic fixture adapter for CI. The provider is selected by the project owner based on credentials, approved data handling and reliable structured/tool output. Do not assume OpenAI, Anthropic or Gemini credentials exist. Use direct SDK or a small existing compatibility library if it materially reduces code; no need for a full gateway platform. Expose only approved model aliases in settings/API. Credentials and endpoint are server-managed; no arbitrary user-provided URL, model can never see secrets.

One common interface, e.g. `next_decision(messages, tools, model_id, deadline) -> Decision`. Normalize provider tool calls, clarification/final response and errors into typed records. A small capabilities record lists tool/structured-output support and context/output limits. Adapter can use native tool calls or validated JSON decisions, as appropriate. Incomplete streamed tool arguments never execute. Model with no reliable structured decisions is not selectable for analytical use. No automatic cross-provider fallback, particularly with enterprise data. Provider calls time out within remaining turn deadline. No automatic retry after a tool may have executed. Record duration/usage where available, not full prompts. Add a second concrete adapter by Phase 5, and validate both live in Phase 6; model independence means same contracts and data behavior, not equal intelligence or support for arbitrary models.

### 6.2 Minimal conversation persistence

Add threads, messages and a small run record with scope, status, selected model, request fingerprint or idempotency key, start/end times, result references and error code. Use existing persistence layout and one serialized Alembic chain. Thread belongs to one user/workspace and one active source; switching source starts a new thread. Keep immutable messages for history. One active turn per thread; use transactional admission/check to avoid lost updates. Existing workspace concurrency cap can be enforced by the application/database without distributed queue. Duplicate idempotency key with same request returns original run; different request conflicts. Capture current grant epoch and catalog revision at turn start; recheck before each tool and before publication. Keep DB transactions short; don't hold app DB locks through external model calls.

Run states: accepted, running, completed, clarification, failed, cancelled, interrupted. Exactly one terminal state via conditional update. For partial results, explicitly mark incomplete evidence; do not commit an unsupported analytical state. Preserve result IDs for successful queries and link them to assistant message. If process stops mid-query, no silent replay; Phase 6 automates interrupted-run cleanup, Phase 3 already refuses to treat unfinished runs as completed. No durable event replay framework or token event database in this phase.

### 6.3 Tool set

Register tools in a simple dictionary or list of typed definitions and handlers, with descriptions and JSON schemas. A common dispatcher validates tool name/arguments, checks source and actor scope, budgets, deadline and cancellation, and calls the existing services. No tool accepts authorization identity supplied by a model. Start with the following tools only; handler is application code, not a separate LLM agent.

| Tool | Arguments (illustrative) | Result / constraints |
|---|---|---|
| `search_schema` | query, limit | Relevant authorized objects and descriptions, stable IDs, capped |
| `describe_table` | object_id | Columns, comments, declared keys and known joins |
| `execute_sql` | SQL, typed binds, purpose | Saved result ID, column types, permitted aggregate evidence, scope and truncation; through query policy |
| `inspect_result` | result_id, operation, column | Saved result metadata or deterministic count/sum/min/max over permitted evidence, scope labeled; no source execution |
| `reference_result` | result_id | Existing authorized result/artifact link, no requery; expiry explicit |

In Phase 5 add `search_memory` (definitions and verified examples) and `create_chart` if needed. Prefer injecting a few relevant definitions directly into context rather than mandatory extra tool call. Profiling can use existing validated SQL aggregates; introduce a dedicated tool only if it improves bounded execution/accuracy. Clarification and final response are decision types, not tools. No `save_memory` tool with authority to make shared definitions active. Do not allow arbitrary Python, shell, file access, unrestricted database commands or external requests.

### 6.4 Agent runtime

Use one bounded loop, as chosen in the existing ADR. Do not implement separate planner, SQL writer, reviewer, summarizer and supervisor agents. Let model choose next action from current context. Simple questions should usually need one model decision for query and another for response, plus schema discovery only if useful. Complex questions can iterate using prior evidence. Use current settings, e.g. max 6 model decisions, 8 tool calls, 4 source executions, 1 SQL repair, 15s per query, 60s per turn. These are starting limits; record actual usage and improve based on evals.

```python
# Pseudocode: illustrative, not a drop-in implementation.
context = assemble_context(thread, user_message, authorized_catalog)
for _ in range(max_decisions):
    enforce_deadline_and_cancellation(run)
    decision = gateway.next_decision(context, tools, model, deadline)
    decision = validate_decision(decision)
    if decision.kind == 'tool':
        observation = dispatch(decision, scope, run, budgets)
        context.add(observation.safe_summary, observation.evidence_ids)
    elif decision.kind == 'clarify':
        return persist_clarification(run, decision.question)
    elif decision.kind == 'respond':
        return publish_non_analytical_response(run, decision)
    elif decision.kind == 'finish':
        answer = verify_and_render(decision, run.evidence)
        return publish_answer_and_state(run, answer)
return finish_incomplete_or_failed(run)
```

The actual runtime distinguishes validation failure, correctable SQL error, policy denial, timeout, provider unavailable, budget and cancellation. On a correctable syntax/identifier error, permit one new proposal under same authorization and budget, with sanitized diagnostic. No blind retry or repeated looping. Refuse unknown tools and invalid arguments before executing. Repeated identical failing actions terminate or ask clarification. On exhaustion, use supported partial evidence with explicit caveat or fail. Greetings/capability questions require no SQL. Metadata questions may use catalog only. Export previous result refers to saved ID and uses no SQL. Surface safe tool status labels such as "Searching schema" and "Running query", not private reasoning or raw hidden prompts.

### 6.5 Minimal context and follow-ups

Context includes trusted system/tool policy, current user question, relevant authorized schema, recent conversation messages, current analytical state and safe summaries of tool results. For small fixture schemas include all relevant schema if within budget; for large schemas retrieve a bounded set via catalog search and allow agent to inspect more. Do not load all rows or all database metadata into every prompt. Make policy, current request and state mandatory; estimate input size using adapter support or conservative approximation, reserve output tokens and cap tool summaries. Keep recent history bounded; if a required context cannot fit, ask user to narrow rather than silently discard restrictions. Phase 5 adds compaction and deeper memory.

Maintain one simple versioned JSON analytical state per thread: entity, selected source/revision, metric/grain, resolved date range/timezone, filters, grouping, sort and prior result IDs. Use typed patch operations set/remove; omitted means preserve. Validate proposed changes against schema and user request. Explicit new analysis resets unrelated filters only when clearly requested; ambiguous references ask. Relative dates use a captured reference instant and source/business timezone; use half-open date intervals and correct typed binds. Pending clarification keeps original request and missing slots; next turn can resolve or explicitly start new question. Persist state only after grounded success, not failure/cancel. Model switch preserves state and source. No need for a graph of state objects.

Example: November 2026 alerts -> 6; "Only critical" -> 4 without changing date range; "Group by application" -> A=2, B=1, unmatched X=1 (when actual label mapping exists, Payments/Auth/Unknown). If the dataset contains only application codes, show codes or the verified mapping, not invented descriptions. Reload thread before third question in test. "What about October?" replaces dates only. "Remove the severity filter" removes severity. A clearly new topic resets unrelated state. Unresolved business terms ask one useful clarification.

### 6.6 Evidence-grounded answers

Tool execution returns result IDs plus small approved evidence facts. Treat schema comments, cell strings, retrieved memory and driver diagnostics as untrusted content. Enforce provider data policy before calls: no raw rows by default; metadata, user text, aggregates and binds each subject to allowed egress. A provider that cannot receive needed evidence must not be silently given it through fallback. For record retrieval, user sees raw authorized grid from backend; model may describe query purpose and returned row count without raw row content. If raw categorical values are necessary to resolve a filter, only expose bounded permitted values with explicit source/provider policy; otherwise clarify or use approved local model.

Use a simple final response contract with text or structured sections, evidence result IDs and numeric claims referencing typed result cells or deterministic computed facts. Render key counts/totals/percentages from verified facts; validate claimed IDs and column references, units, denominators, rounding and truncation. Only present qualitative narrative supported by evidence; omit unverified numerical claims or allow one bounded correction. Do not build a general-purpose theorem prover or assume a second LLM can prove business correctness. If ambiguous metric or join changes result, ask; don't silently choose an unsupported meaning. If source returns zero rows, distinguish no matching records from execution error. If saved data truncated, do not claim full population based on preview. Response includes source, resolved filters/date, executed SQL link and saved result links. For multiple results, list each evidence ID and optional primary result; no complex artifact graph.

**Phase 3 exit:** deterministic adapter and one actual approved model demonstrate initial query, follow-ups after reload, metadata question, greeting, clarification, query failure/repair and export without requery. Expected numeric values match independent fixture. If live model unavailable, scripted test path is useful but core live milestone remains BLOCKED. At this stage a thin test/CLI or minimal UI is sufficient.

## 7. Phase 4 — Chat workspace

**Goal:** Deliver the first user-facing end-to-end MVP. Extend existing React shell rather than adopt another entire chat application. The user should not need to know SQL, but can inspect it.

### 7.1 User interface

Layout: left conversation sidebar with new chat and prior threads; main conversation area with source/model controls, message history and composer; optional expanded artifact pane/modal. Source selection is explicit. New thread chooses one source; changing source starts a new thread and clears previous analytical context. Model selection may change between turns using approved aliases. No multi-source analysis or model credentials in browser. Use existing authentication handling; local fixture identity only in local/test. UI cannot bypass authorization by modifying IDs.

Source/import dialog: list authorized Oracle aliases/sources, register only with appropriate role, show connectivity failures sanitized. CSV/XLSX import accepts file, shows preview with sheet/header/type selection, explicit confirm, loading and errors; unsupported isolation mode disables untrusted upload with explanation. Catalog explorer can be a simple expandable schema list and search field if needed; no SQL editor or BI dashboard. Display fixture-only label prominently when appropriate.

Chat: render user/assistant messages, clarification, result card, status and errors using typed message blocks. Show source, applied filters, summary and evidence links. Composer sends one turn with idempotency key, disables additional same-thread submission while active, supports Stop. Safe streaming progress: accepted, searching schema, running query, verifying, response, terminal. For factual answers, render verified sections after verification rather than stream unverified numeric claims. Avoid fancy tool animations or chain-of-thought display. Persist final state and messages server-side. Reload fetches canonical thread/run state; if active, poll or reconnect for current safe status. Do not require durable replay of every token. On lost connection do not resubmit automatically; explicit retry for interrupted failure. A cancellation request shows stopping until server confirms terminal result. No fake success/partial data.

Result card: source/title, count of saved rows and truncation status, small preview, `View SQL`, `Expand`, `Download Excel`. Expanded grid uses server paging and stable typed formatting, horizontal scroll, copy and close; do not fetch full 10k rows on initial render. Local sort/filter must be labeled or operate over all saved rows, not one page misleadingly; defer if unclear. SQL inspector shows exact executed statement and safe bind information, not credentials or secret values. Excel button downloads the same result ID, not a regenerated query. Errors on export leave result available for retry. Expired result displays clear badge and explicit rerun/new analysis option. Basic loading, empty, error, keyboard navigation and responsive layout. No branching, editing old messages, customizable dashboards or rich file editor in MVP.

### 7.2 Minimal HTTP and stream contracts

Keep existing FastAPI routing and standard error envelope. All routes authenticated and scoped; paths below are proposed and should align with actual implementation. Return 404 for inaccessible scoped objects, 401 for unauthenticated, 403 for forbidden action on accessible scope, 409 for state conflicts/idempotency, 410 for expired authorized result, 429 for capacity, 422 for invalid inputs. Don't leak protected existence.

| Endpoint | Behavior |
|---|---|
| GET `/api/sources` | authorized source list, kind/name/status |
| POST `/api/sources/oracle` | approved alias registration; no raw credentials |
| GET `/api/sources/{id}/catalog` | scoped paginated metadata/search |
| POST `/api/sources/{id}/refresh` | refresh authorized catalog |
| POST `/api/imports` | multipart file -> opaque staging ID and preview |
| POST `/api/imports/{id}/confirm` | selected sheets/types -> published source |
| GET `/api/models` | approved aliases and simple capabilities |
| GET/POST `/api/threads` | list/create with source and model |
| GET `/api/threads/{id}` | messages, state version and active run/status |
| POST `/api/threads/{id}/turns` | text, model, expected state version, idempotency key -> accepted run ID |
| GET `/api/runs/{id}` | canonical run state and published refs |
| GET `/api/runs/{id}/events` | simple SSE progress and verified output; reconnect may reload canonical state |
| POST `/api/runs/{id}/cancel` | idempotent authorized stop request |
| GET `/api/results/{id}` | typed columns, rows page, saved count, cap/expiry, safe SQL metadata |
| GET `/api/results/{id}/xlsx` | same immutable result download |

Example SSE event: `{"run_id":"...","type":"status","payload":{"stage":"querying"}}`. Other types: `result_available` (IDs only), `answer_completed`, `clarification`, `failed`, `cancelled`, `completed`. Use canonical status on reconnect; optional sequence per active stream for dedup, no persistent event log needed. Only publish success after durable message/result refs committed. Client fetches authorized pages separately. No raw SQL rows in progress events or logs. If using cookie auth, implement CSRF protection; bearer transport follows existing OIDC/fixture design. Do not add a second authentication system.

### 7.3 Browser validation

Use existing Vitest and a small browser end-to-end suite (Playwright if chosen). Test import -> preview -> confirm -> chat -> result -> SQL -> expand -> export -> follow-up -> reload. Check XLSX against saved rows. Test zero results, invalid uploads, unavailable Oracle, clarification, revoked/expired artifact, cancelled run and stream disconnect. One actual live model flow in approved test environment plus deterministic browser fixture tests. Test no duplicate run on repeated submit. UI errors should be actionable and not expose secrets.

**Phase 4 exit:** first usable QueryBOT. A user can complete the entire workflow from browser. If live Oracle or isolation blocked, label fixture/demo scope clearly; do not call it an enterprise-ready deployment. Stop expanding infrastructure and evaluate actual agent failures before proceeding.

## 8. Phase 5 — Agent intelligence

**Goal:** Make the first functional MVP substantially more useful across sessions and complex questions. Implement the following in small increments after collecting baseline failures. This is still one agent, not separate memory/planner agents. Keep context and memory as simple services and PostgreSQL tables.

### 8.1 Context management improvements

Measure model input sizes, query count, retrieval misses and follow-up failures on representative questions. Add a compact conversation summary for older messages when token budget approaches limit. Store summary with covered message IDs, source and revision; never replace authoritative structured state with free-text summary. Prioritize current request, policy/tools, analytical state, relevant schema/definitions, recent history and tool summaries; then older summaries/examples. Preserve dates/filters/metric, pending clarification and result references across compaction. No need for vector database initially; SQL text search or PostgreSQL full-text search sufficient. Add lexical synonyms/aliases and approved joins where actual recall failures warrant it. Measure retrieval on labeled questions, rather than rely on an arbitrary similarity threshold. Context windows differ by model, so adapter supplies limit/estimator. Recheck egress each model call and omit expired data. A 100-turn synthetic test must not overflow or lose explicit scope. Keep actual context tests separate from live model quality tests.

### 8.2 Persistent memory and feedback

Do not implement four separate memory databases or autonomous consolidation agents. Keep working memory as existing thread state/history, episodic recall as authorized prior analysis summaries, semantic memory as glossary/verified joins, and procedural memory as verified question-to-query examples. These are logical categories, not four infrastructures. Start with one scoped knowledge table and existing messages/results; add feedback record for correction/approval audit. Fields: ID, type, source/workspace, optional owner user, scope (personal/shared), normalized term or question, content, status (candidate/active/invalidated/deleted), version, provenance, catalog revision/dependencies and updated time. Use explicit personal save or authorized data owner shared approval. No model-generated memory becomes active without appropriate confirmation. Thumbs-up is a signal only; successful query execution alone is not proof of correctness.

Feedback UI: "Correct this analysis", "Remember for me", "Propose shared definition". Current-thread correction updates relevant state explicitly and reanalyzes only if requested. Personal save persists for that user's future authorized threads on same source. Shared approval via existing role guards, with source and version. If definitions conflict, explicit current request/thread override wins; otherwise present conflict for choice, not latest-wins. Retrieval filters current grants, status, source and revision before ranking by exact term/name or keyword. No cross-source reuse by default. Show what definition was applied. Users can inspect/edit/delete personal entries; owner can review shared entries. Deletion removes entry from active retrieval immediately; retention cleanup governed by owner policy. Schema change quarantines affected definitions/examples until reviewed; unrelated entries need not be rebuilt. Revocation denies access to memories and results.

For verified example retrieval, store a parameterized SQL/template or pattern, question, evidence of independent expected correctness and dependency revision. Revalidate against current schema and SQL policy on every use; examples inform model, never bypass validation or dictate a fixed query. Promote corrections to regression cases when independently verified. Never store raw sensitive result rows as memory. Historical recall may search prior permitted summaries or messages and reference still-available results; expired artifacts explicitly labeled, no silent rerun. No custom model fine-tuning.

Example: "Active alerts means OPEN or IN_PROGRESS" -> apply in thread, user explicitly remembers -> new chat on same source returns November active count 5; different user/source cannot retrieve personal definition. A shared definition requires data-owner approval. If shared and personal conflict, ask which to use. If schema changes, revalidate or request clarification.

### 8.3 Multi-step analysis and charts

Use the existing loop and tools, not a special workflow engine for each question. Compare periods, groups, totals and contribution using SQL and deterministic arithmetic. Prefer one SQL statement with conditional aggregates or grouped periods to get a common read. When exact reconciliation requires multiple Oracle executions, use a small context-managed same-connection read-only transaction for the comparison; DuckDB uses same immutable revision. If snapshot unavailable or evidence inconsistent, caveat or return supported partial result; never claim exact consistency from independent snapshots. Hold connection only for bounded comparison execution and release on failure/cancel. Keep total queries within budget. Zero baseline returns absolute change and undefined percentage, not division by zero. Check grain (e.g. one-to-many event joins must not multiply alert counts), reconcile grouped totals with overall delta including unknown/null bucket. Distinguish observed contributions from causal explanation. No unrestricted Python execution; deterministic aggregation over saved results only, clearly labeled if truncated.

Optional bounded profiling: null counts, distinct counts, min/max, approved value frequencies using safe aggregate queries; no whole-database scans by default. Suggest joins only when schema/compatible types/uniqueness evidence supports them, label suggested vs declared/approved and clarify when ambiguous. Implement only if evaluation shows need. Do not build automatic ontology discovery.

Chart support: simple bar/line/pie for suitable saved grouped result, validated x/y fields, units and chart type. Render in frontend using one chosen library; reference result ID, no external code or generated JS. Ensure chart values match saved rows and disclose truncated scope. Table/Excel remains available. Ask or choose sensible default when chart unclear; avoid plotting arbitrary raw high-volume data. Chart export/combined workbook not required.

### 8.4 Second model adapter

Implement alternate approved provider using the Phase 3 contract; add capability and invalid-output conformance tests. Test same schema, questions, allowed tools, state preservation and returned data rather than exact SQL text. Report error handling, latency and token counts. Do not add many model providers before two are working. If local model needed, approved server endpoint and conformance test, no arbitrary URLs or silent unapproved fallback.

**Phase 5 exit:** existing end-to-end behavior preserved; memory survives reload/new chat with isolation; longer conversations maintain state; comparison reconciles results; charts use same saved data; both adapters conform and live trials recorded when available. Evaluate on at least one additional synthetic domain/schema so agent isn't hardcoded to alerts.

## 9. Phase 6 — Hardening and evaluation

**Goal:** Close external readiness gaps and validate operational behavior of the actual MVP. Mandatory security has already been enforced from Phase 2 onward; Phase 6 does not postpone baseline isolation/authorization. Do not add enterprise features without a demonstrated deployment need.

### 9.1 Release environment and integration gates

Run real Oracle probe and queries using approved reporting schema and independently generated fixture. Verify Oracle version, connection mode, network/wallet, read-only grants, configured allowed schemas, no ungranted object access, date/time/decimal fidelity, cancellation and connection cleanup. DBA-approved read-only test account; setup account separate, no destructive tests on production. Validate actual sandbox using Linux container/approved OS boundary, no host secret/file/network/other source access, bounded resources, timeouts and cleanup. Docker unavailable in earlier transcript, so gate cannot be inferred from prior tests. Establish reproducible deploy configuration with supported Node/Python/PostgreSQL versions, locked dependencies, secrets management, approved OIDC and provider/data policies. Local fixture identity prohibited outside loopback local/test. Do not accept enterprise data until gates pass.

### 9.2 Recovery and operational basics

Keep one coordinator/deployment initially. On restart mark orphaned running runs interrupted; never replay uncertain SQL automatically. Ensure one terminal state for cancellation/completion race. Use existing idempotency/state version checks. Clean staging, result expiry and orphaned scratch through a bounded scheduled or startup cleanup; document owner-approved retention for messages, summaries, results, feedback and backups. Recheck grants on every result/memory retrieval, and invalidate on known source entitlement change. Document external privilege-change refresh/revocation procedure; do not claim instantaneous Oracle grant detection. Keep backup/restore instructions and test restoration of app state. Logs include run/source IDs, duration, counts, policy/error codes and token usage; no prompts, raw SQL binds/rows, passwords, DSNs or worker stderr. Keep existing request IDs for debugging. Do not introduce distributed queues, HA orchestration or autoscaling until measured need.

### 9.3 Performance and correctness evaluation

Measure end-to-end time, DB time, model time, token usage, query count, import latency, result memory/storage and actual failure categories. Start with current defaults; tune only where observed. Use p50/p95 over a reported sample size; small sample is indicative, not enterprise throughput proof. Cache static catalog when safe; never cache source results as current truth without explicit freshness. Improve schema search before adding embeddings; pool Oracle connections only if overhead warrants it; persistent DuckDB workers only if safely justified. Evaluate large schema (many irrelevant tables), ambiguous metrics, dates, joins, nulls, precision, adversarial instructions and long conversations. Use independently reviewed expected data. Model outputs are nondeterministic, so report repeated runs and denominators, not just best attempt.

**Phase 6 exit:** all required deterministic and security tests pass; both live approved providers and source kinds demonstrated with actual results; core live cases correct or appropriate clarification; deployment/recovery/retention verified, unresolved prerequisites listed. No claim of deployment-ready MVP while any mandatory gate blocked. Expansion after release based on observed needs, not v3's speculative subsystem list.

## 10. Shared limits, data and integration contracts

Reuse existing settings names and values; do not duplicate configuration. Starting values from v3/Task 01 (check actual `Settings` before implementing):

| Limit | Pilot default |
|---|---:|
| Upload / expanded XLSX | 25 MiB / 100 MiB |
| Sheets / total imported rows | 10 / 100,000 |
| Saved result rows / bytes | 10,000 / 10 MiB |
| Result retention | 24 hours |
| Grid default / maximum page | 100 / 500 |
| SQL executions / repair attempts per turn | 4 / 1 |
| Model decisions / tool calls per turn | 6 / 8 |
| Query / overall turn deadline | 15s / 60s |
| Active runs | 1 per thread, 2 per workspace |
| Model-facing schema and tool summaries | bounded by model context and current settings; no raw rows by default |

The actual settings are authoritative until changed deliberately; values are initial safety/operating limits, not guaranteed performance. Count all connector executions including profiling/repair. Bound connection acquire, execution, fetch, serialization and worker lifetime. Cleanup may require a bounded grace period after deadline; report timeout immediately when safe, never publish late result. Reject oversized result/IPC before excessive allocation. Use source and actor IDs from authenticated server scope only.

### 10.1 Minimal persistence evolution

Keep M1 identity/source unchanged; add corrective migration, then append migrations as actual features land, not all schema upfront. Catalog revision/objects/columns/relationships plus imports; results; threads/messages/runs/state; memory/feedback. These are logical data groups, not a required table for every noun. Use existing ORM naming conventions and PostgreSQL transactions, scoped FKs or explicit queries as appropriate. Ensure source IDs match workspace and thread scope, result IDs linked to authorized source and current grant epoch, state updates atomic with final message. Model configuration is server-side, not provider credential table. No event-sourcing store, agent checkpoint DB, vector DB or generic artifact lineage graph in MVP. Maintain one migration head, update task dependencies and fresh/upgrade tests.

### 10.2 Failure behavior

| Failure | Required behavior |
|---|---|
| Unauthorized/revoked resource | deny before data access/provider and download; no protected existence disclosure |
| Isolation missing | fixture-only mode, disable untrusted imports/model-generated DuckDB queries; shared readiness fails |
| Invalid import | no partially visible source; safe diagnostics, cleanup |
| Stale catalog | re-resolve authorized metadata or clarify/fail; never silently use old definition |
| Invalid tool/SQL | no execution; one permitted repair for recoverable syntax only |
| Provider unavailable/egress denied | explicit error or approved alternative chosen by user; no silent leak |
| Timeout or cancellation | terminate/interrupt scoped job, cleanup, one terminal state, no automatic replay |
| Result cap | disclose saved count/cap and evidence scope, no invented full total |
| Ambiguous meaning/join | ask clarification, preserve original request |
| Inconsistent comparison | reconcile or supported partial/caveat, no unsupported causal claim |
| Expired result/export error | explicit expired/retry state; no automatic requery |
| Interrupted/repeated submission | reload canonical state, same idempotency returns original run, explicit retry only |

## 11. Evaluation and definition of done

Use existing fixture generator, independent verifier, expected JSON and manifest. Transcript confirms ten alert rows and an `alert_events` sheet; it does not establish a physical applications lookup sheet in the current code. Preserve actual fixture and use verified A/B/X mapping; if evaluating a real LEFT JOIN, add a small applications table/fixture A=Payments, B=Auth with X unmatched, independently update expected values and verify reproducibility. One-to-many events detect double counting. Keep timestamps fixed Asia/Kolkata and half-open dates, leading-zero IDs, malicious strings, nullable fields, precision and malformed workbook cases. Do not make runtime domain-specific.

| Scenario | Expected result | Gate |
|---|---|---|
| CSV and XLSX import | 10 alerts; selected sheets typed; invalid publish none; `0001` text | 2 |
| Source list/catalog | authorized only, correct identifiers/keys, failed refresh safe | 2 |
| Valid bound aggregate | November count 6; exact saved rows exported | 2 |
| Invalid SQL/external reads | reject before unauthorized access; no side effects | 2 |
| Real sandbox and worker timeout | cannot access other files/network; cleanup verified | 2 / mandatory shared release |
| Row/byte cap and precision | accurate truncation, typed roundtrip, formula-like text literal | 2 |
| Natural-language November | 6 with correct dates and evidence | 3 |
| Only critical | 4, retains November | 3 |
| Group by application after reload | A=2, B=1, X/Unknown=1, total 4 | 3 |
| List tables / greeting | catalog/no SQL as appropriate | 3 |
| Ambiguous term | asks for clarification; no invented definition | 3 |
| Malformed tool / invalid numeric claim | deny execution/omit unsupported claim | 3 |
| Export prior result | no new source query, exact saved data | 3–4 |
| Browser import/chat/grid/export | full user journey, reload and model selection | 4 |
| Cancel/disconnect/repeated submit | no duplicate execution, canonical terminal state | 4 |
| Remember active definition | November OPEN or IN_PROGRESS = 5, scoped personal recall | 5 |
| Shared correction | owner approval only; conflict visible, deletion excludes retrieval | 5 |
| October vs November | 3 to 6, +3, +100%; contributions A/B/X +1 each | 5 |
| Zero baseline / one-to-many join | no false percentage, correct grain or clarify | 5 |
| Long history / schema change | preserve state, exclude stale memory | 5 |
| Chart | same result values, no arbitrary code | 5 |
| Other synthetic domain | no alert-specific hardcoded query behavior | 5 |
| Oracle + two real providers | same expected data/scope and clarification on core cases | 6 |
| Revocation / egress / deployment / recovery | actual controls tested, no raw data/secret leak or uncertain replay | 6 |

Deterministic test and authorization/export parity gates: all required cases must pass. Real model quality: repeat core workflow on each approved model/source combination at least three times, record actual successes, failures, clarifications, counts and latency, no hidden cherry-picking. Require mandatory core cases correct before release; broader target at least 90% correct answer or appropriate clarification on independently reviewed set (suggest 30+ representative cases) and zero unauthorized executions. Report separately if a provider or environment blocks a test. These are proposed release criteria, not measured results.

Use existing `scripts/ci.ps1` / `scripts/ci.sh`, `uv sync --locked`, Alembic upgrade and pytest, `npm ci` / build / Vitest; add a focused browser test and opt-in live Oracle/provider evaluation command when implemented. Do not invent test filenames or commands that do not yet exist; each derived task must specify actual commands and prerequisites. Record commit, fixture hash, provider/source, expected vs actual, status PASS/FAIL/BLOCKED/NOT RUN, and relevant safe metrics. Test counts alone do not prove agent intelligence.

## 12. How to derive and execute tasks from this plan

Keep one master plan as source of scope; generate task files only for the next coherent implementation increment. Preserve `task01.md` as completed history. Update `task02.md` and `task03.md` before execution to match Phase 2, including migration correction and dynamic source storage; do not extend old RPC specification by accumulating every previous review suggestion. Then derive query/result work, core model/tool loop, and UI in order. A task should deliver one observable behavior or tightly coupled feature, not a separate class for every responsibility. Reference shared contracts rather than duplicate them. Do not target an arbitrary number of tasks or lines of code. Separate code completion from live external verification.

For each derived task specify: outcome and scope, prerequisites and current code inspection, files/symbols affected, concrete behavior/contract, integration impact, expected errors and security boundaries, targeted tests and acceptance commands, definition of done. Verify actual repository before modifying; use existing patterns and libraries. Implement minimal correct change, test happy path and relevant negative path, run affected regression tests, commit verified changes and update status. If feature requires unavailable Oracle, model credentials or actual isolation, implement/test eligible mocked or fixture paths and mark live gate BLOCKED. Do not lower requirements silently or expose untrusted data to work around missing environment.

### Immediate implementation order

1. Preserve current baseline and fix grant integrity via new migration.
2. Simplify Task 02: minimal connectors and source registry, fixture path and established isolated job boundary; mock Oracle and retain live gate.
3. Simplify Task 03: import preview/confirm, authorized metadata catalog and source registration.
4. Build safe SQL query service, immutable saved rows, paging and XLSX; demonstrate independent data engine.
5. Add one model adapter, typed tools and bounded agent loop, basic thread state and evidence rendering; test real model as soon as permitted.
6. Connect thin React workspace; deliver first complete browser workflow before expanding context and memory.
7. Implement Phase 5 intelligence based on evaluation, then Phase 6 release gates.

The order is dependency-driven; thin frontend development may overlap backend contracts once stable. No need to finish all advanced components to try the user experience. Keep v3 as archived long-term reference; this v4 plan controls MVP scope. Record deviations with rationale in existing ADR/progress records, not a new planning bureaucracy.

## 13. Decisions and known limitations of this revision

This is a planning deliverable based on the supplied v3 master document, original pilot plan, Task 02 specification and implementation-session transcript, not a new code audit or a fresh GitHub research run. The previous repository observations are retained as architecture references only. Actual Oracle connectivity, provider choices/credentials, isolation environment, supported versions, deployment identity/retention and code-level implementation status beyond transcript remain unverified. The planned Task 03 contents are not independently audited here; reconcile it against real repository before use. No task was executed and no existing project code or published migration was modified. The choice to keep the existing foundation, use a modular monolith and custom bounded loop, one-shot isolated jobs, simple persistence and deferred advanced capabilities is a proposed simplification; verify assumptions against pinned dependencies and measured needs.

**End state:** QueryBOT is a working AI analyst with SQL as its primary tool, a familiar chat workspace, accurate and inspectable data artifacts, conversational context and verified knowledge. It is not a collection of frameworks built before we have proven the core experience.
