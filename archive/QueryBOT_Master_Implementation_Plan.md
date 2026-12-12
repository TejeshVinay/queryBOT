# QueryBOT — Master implementation plan

**Version:** 3.0 (consolidated specification)  
**Status:** Proposed, not implemented  
**Date:** 2026-12-12  
**Purpose:** Single authoritative implementation specification from which the project owner can derive their own granular engineering tasks. This document intentionally does not assign task IDs, create individual task files, prescribe sprint durations or mark implementation complete.

## 1. Product vision and outcomes

Build a model-independent conversational AI analyst for structured data. A user can connect an authorized Oracle SQL source or upload CSV/XLSX, select an approved model, and work in a ChatGPT-style session. The agent can discover the entire authorized catalog, understand the user’s business meaning, generate and execute safe SQL, inspect intermediate results, ask clarifying questions, verify analytical claims, remember approved knowledge, and return an explanation supported by inspectable, downloadable data. SQL is a primary tool, not the entire agent. The frontend must feel like a conversation with a data analyst rather than a SQL editor with a prompt box.

### Product requirements

| Area | Required behavior |
|---|---|
| Data access | One active source per conversation for the pilot. Oracle reporting schemas under configured grants, or a dataset imported as typed DuckDB tables. The agent can discover every authorized object, not only objects initially retrieved into its prompt. |
| Imports | Preview CSV/XLSX sheets, columns, inferred types and identifier mappings; let users correct mappings before confirmation. Reject invalid data atomically. |
| Conversation | Persist messages and state. Handle greetings, metadata questions, SQL questions, follow-ups, clarification, comparison, prior-result inspection and export. |
| Analysis | Generate dialect-correct SQL with bound values; use bounded iterative tools, inspect results, and reconcile claims. Support analytical questions beyond the sample alerts domain. |
| Artifacts | Every successful new data query produces an immutable result with executed SQL, scope, typed rows, truncation status, spreadsheet-like view and Excel download. Multi-query answers reference all evidence. Metadata-only answers and greetings need no SQL result. |
| Context | Preserve resolved source, metric, grain, date intervals, filters, grouping, prior result references and relevant conversation. Limit prompt size and retrieve additional schema on demand. |
| Memory | Scoped personal definitions, approved shared definitions, prior analytical summaries and verified query examples. Provide correction, review, invalidation and deletion. No automatic training or approval based on thumbs-up. |
| Model independence | Common typed gateway, capabilities, usage and errors; two supported adapters in pilot, other approved providers and local endpoints subject to conformance. Not a promise that arbitrary models will work. |
| Security | Enforce authorization, source grants, read-only identity, worker isolation, egress rules, retention and revocation outside the model. Treat all retrieved content as untrusted. |
| Reliability | Bounded execution, deterministic state transitions, idempotency, recoverable streams, cancellation, and reproducible independently verified evaluations. |

### User journey and success definition

A new user signs in, selects a configured Oracle alias or imports a workbook, previews the detected tables and confirms the source. They open a chat, select a compatible model and ask a question. QueryBOT displays high-level progress (e.g. searching schema, running query, checking results), not private reasoning. It explains the answer, shows the source and filters, and embeds a result card. The user can inspect SQL, expand the full saved result in a spreadsheet-style grid and download exactly those rows as `.xlsx`. They can refine the analysis in the same thread without re-entering filters. If a term is ambiguous, the agent asks only for the missing information; if a query fails, it does not invent results. A correction can apply to the thread, be explicitly saved personally, or be submitted for shared approval. A later authorized thread can use verified knowledge without copying raw sensitive result data into memory.

The first demonstration must prove the full experience on an imported dataset with a deterministic test model. The pilot release must also prove actual Oracle behavior and both configured model providers. A mock is not evidence of a live integration. The expanded product should be evaluated on unfamiliar schemas and different domains; never optimize exclusively for the demonstration dataset.

### Scope and design boundaries

Start with a single reasoning agent and deterministic application services; no multi-agent architecture, separate vector database, graph database, cross-source queries, distributed queues, unrestricted Python or shell, or model fine-tuning. Prefer a modular monolith and PostgreSQL search first. One active source per thread is a deliberate pilot constraint; switching source starts a new thread. Add additional databases through connector contracts after validating Oracle and DuckDB. Data owners, approved providers, actual Oracle version and access policy are external prerequisites. All settings and file paths are proposed and must be confirmed against the eventual repository.

### Release priorities

- **R1 — Pilot:** secure Oracle and CSV/XLSX, catalog, tool loop, basic contextual follow-ups, approved definitions, Excel and grid, two providers, multi-query comparison, recovery and release security.
- **R2 — Expanded analyst:** long-history compaction, historical recall, verified examples, profiling/relationship suggestions, charts, richer memory management and broader evaluation.
- **R3 — Product expansion:** optional branching, additional providers/source types, richer enterprise authorization, retrieval upgrades and other measured improvements. These are not prerequisites for the initial product.

## 2. Repository research and reuse decisions

The following research is carried forward from the previous repository review; this consolidation does not represent a fresh repository audit. The links and findings are inputs to feasibility validation, not claims that code has been adopted or executed. Retain the comparison evidence and verify pinned commits before implementing borrowed components.


Reviewed 2026-12-12 from public repository pages, selected source/configuration files and documentation. Not a cloned, executed, pinned-commit or exhaustive line-by-line audit. Several GitHub tree URLs could not be opened, so unverified internals are not claimed. License observations concern the displayed root or package license; dependency and file-specific terms still require review. All reuse below is a proposal, not code already imported. No external code is included in this pack.

| Reference | Observed evidence | QueryBOT action | Gate |
|---|---|---|---|
| DB-GPT | Agent docs describe profile, memory, planning, action, resources; core design document describes service separation; data source and chat docs list Oracle and separate Excel chat; root MIT | Benchmark full workflow; consider small connector/metadata helpers only if they reduce implementation cost | Pin revision, inspect exact connector, prove real grants/version, follow-ups and same-result export; no full fork by default |
| Databao Agent | README describes conversational data analysis and multiple providers; pyproject declares LangGraph, DuckDB and context engine; license includes additional terms | Reference unified source interface and typed result contracts; no direct dependency or copy before terms review | Verify Oracle support, isolation and permitted reuse; independent implementation if uncertain |
| LibreChat | Repository documents model selection, agents, artifacts; separate agents package documents streaming tool-call projection and cautions it does not provide durable replay | Adapt chat layout, event normalization and cancellation patterns; optional small MIT UI components after review | No wholesale Node/Mongo backend; prove isolated components, accessibility, SSE replay |
| Wren AI | Architecture describes MDL, context retrieval, query planning and execution separation; OSS Oracle guide says 23ai+; repository shows multiple licenses | Implement small versioned business glossary, metric grain and approved joins; evaluate semantic engine only later | Check target Oracle version and per-component license; do not impose 23ai requirement |
| Vanna | Repository archived March 29, 2026; workflow source demonstrates search/save tools for successful tool uses; root MIT | Implement verified-example memory behind scope and approval; no runtime dependency | Require evidence of correctness, parameterization, schema revalidation |
| Microsoft Data Formulator | Releases describe unified DataAgent, data threads and lineage; development docs describe local/docker sandbox alternatives; root MIT | Adapt artifact lineage, exploration and chart specs; choose OS-isolated worker, not unrestricted code | Test data egress, file access and result parity; no generated Python in R1 |
| LangGraph | Persistence docs describe thread checkpoints, cross-thread stores; root MIT | Compare bounded custom loop with LangGraph on same typed contracts | Adopt if measurable durability/maintenance benefit; no duplicated run or memory truth |
| Oracle Skills / SQLcl | SQLcl MCP docs describe authenticated DB interaction and commands beyond SELECT | Reference connectivity and DBA diagnostics; use python-oracledb in production path | No broad SQLcl tool exposure; prove restricted identity and query policy |

### Evidence links (public)

- DB-GPT: https://github.com/eosphoros-ai/DB-GPT ; https://github.com/eosphoros-ai/DB-GPT/blob/main/DB-GPT-Core-Code-Design-Analysis.md ; https://github.com/eosphoros-ai/DB-GPT/blob/main/docs/docs/getting-started/concepts/agents.md ; https://github.com/eosphoros-ai/DB-GPT/blob/main/docs/docs/getting-started/concepts/data-sources.md ; https://github.com/eosphoros-ai/DB-GPT/blob/main/docs/docs/getting-started/web-ui/chat.md ; https://github.com/eosphoros-ai/DB-GPT/blob/main/docs/docs/getting-started/cli-quickstart.md
- Databao: https://github.com/JetBrains/databao-agent ; https://github.com/JetBrains/databao-agent/blob/main/pyproject.toml ; https://github.com/JetBrains/databao-agent/blob/main/LICENSE.md
- LibreChat: https://github.com/LibreChat-AI/LibreChat ; https://github.com/LibreChat-AI/agents ; https://github.com/LibreChat-AI/LibreChat/blob/main/LICENSE
- Wren: https://github.com/Canner/WrenAI ; https://github.com/Canner/WrenAI/blob/main/docs/core/reference/architecture.md ; https://docs.getwren.ai/oss/guide/connect/oracle
- Vanna: https://github.com/vanna-ai/vanna ; https://github.com/Vanna-AI/vanna/blob/main/src/vanna/core/workflow/default.py
- Data Formulator: https://github.com/microsoft/data-formulator ; https://github.com/microsoft/data-formulator/releases ; https://github.com/microsoft/data-formulator/blob/main/DEVELOPMENT.md ; https://github.com/microsoft/data-formulator/blob/main/LICENSE
- LangGraph: https://github.com/langchain-ai/langgraph ; https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/persistence.mdx ; https://github.com/langchain-ai/langgraph/blob/main/LICENSE
- Oracle: https://github.com/oracle/skills/blob/main/db/sqlcl/sqlcl-mcp-server.md ; https://python-oracledb.readthedocs.io/en/latest/user_guide/initialization.html ; https://docs.oracle.com/en/database/oracle/oracle-database/26/refrn/ALL_TAB_COLUMNS.html
- Safety references from v1: https://duckdb.org/security ; https://github.com/tobymao/sqlglot ; https://xlsxwriter.readthedocs.io/workbook.html

### Implementation-time experiments

For every repo selected for experiment: record commit SHA, package version, license and notices, setup command, environment, fixture hash, exact expected/observed outputs, latency/token/query counts, security limitations and reproduction steps. Use public or synthetic data only. Record NOT RUN/BLOCKED separately from FAIL/PASS. Do not clone all repos into production tree. Use temporary sandbox worktrees. If a reusable file is identified, document original path/SHA, changes, license, notice and owner decision in `research/reuse-register.md` before copying. Prefer standard libraries and independent reimplementation of concepts where there is no verified advantage.

DB-GPT baseline: import alerts workbook, connect to same Oracle fixture when available, run initial count, filter follow-up, group follow-up, ambiguous metric, export, correction and second provider. Verify Excel equals result rather than trusting feature labels. Databao and Data Formulator: compare tool loop and result lineage on same fixture, no external data egress. LibreChat: prototype result event and cancel/reconnect with mock backend; measure amount of code required to adapt. Wren: evaluate correct join/metric mapping and catalog ranking with same labels. Vanna: static review only unless sandbox experiment justified. LangGraph: implement two tiny loops using identical mocked tool and provider, measure steps, complexity, cancellation, durable state and integration with run event log. Adopt only if architecture decision documents tradeoffs and confirms single source of truth. SQLcl: optional DBA-provisioned smoke test, never unrestricted agent tool.

## 3. System architecture, data contracts and security

Status: proposed, 2026-12-12. No application implementation has been performed. Paths, APIs and limits below are proposed contracts. This design extends the supplied v1 pilot, not a replacement for its security and consistency requirements.

### Product boundary and releases

**R1: end-to-end pilot.** One active source per thread; imported UTF-8 CSV or selected XLSX sheets and an authorized Oracle connection; catalog; single-step SQL and bounded iterative analysis; session continuity; personal and reviewed shared definitions; results with SQL, grid, XLSX; two tested model adapters; read-only security. **R2: expanded analytical agent.** On-demand profiling, approved join suggestions, historical recall, verified examples, charts, richer context compaction, and broader evaluation. **R3: workspace expansion.** Richer UI, optional branching, additional providers and enterprise access models. Deployment, recovery, retention and required security/regression gates are already mandatory for R1. No multi-agent architecture, unrestricted code execution, cross-source joins, arbitrary MCP tools, training, or vector DB requirement. Additional features must be justified by evals. A single agent can use many tools.

### Architecture and ownership

```mermaid
flowchart TD
 UI[React chat and artifacts] --> API[FastAPI auth and run API]
 API --> RUN[Run coordinator and event log]
 RUN --> A[Bounded agent runtime]
 A --> C[Context assembler]
 C --> CAT[Catalog + semantic knowledge]
 C --> MEM[Scoped memory + thread state]
 A --> G[Model gateway]
 A --> T[Typed tool dispatcher]
 T --> CAT
 T --> Q[SQL policy and query service]
 T --> E[Evidence and artifact service]
 Q --> O[Oracle restricted identity]
 Q --> D[Isolated DuckDB worker]
 Q --> E
 E --> F[Immutable saved results]
 RUN --> P[PostgreSQL state]
 CAT --> P
 MEM --> P
 F --> P
 API --> E
```

Use Python 3.12, FastAPI, Pydantic, SQLAlchemy 2, Alembic, PostgreSQL 16, React/TypeScript/Vite, TanStack Table or AG Grid Community (choose one after spike), python-oracledb, DuckDB, openpyxl or equivalent safe XLSX reader, SQLGlot, XlsxWriter. Use provider SDKs behind a small gateway, optionally LiteLLM after verifying compatibility and data handling. Pin exact versions and hashes/locks at implementation. No dependency on remote repos at runtime except approved packages. Store small typed result chunks in PostgreSQL for the pilot; consider Parquet/object storage only after measuring size and throughput. Use SSE from persisted events; no distributed queue. API process owns durable run acceptance and bounded local executor; shared deployment uses one coordinator initially or a PostgreSQL claim/lease protocol tested before scaling. Use distinct data plane workers for Oracle and imports, no public worker ports. Worker processes are not LLM agents.

#### Proposed package boundaries

```
backend/app/
  main.py settings.py db.py auth.py
  contracts/              # typed request, decision, tool, result, event, errors
  sources/                # source registry and grants
  connectors/             # base, oracle, duckdb
  ingestion/              # stage, preview, materialize
  catalog/                # discover, version, search, relationships, profile
  query/                  # policy, binds, service, budget, isolation
  artifacts/              # store, page, export, charts, evidence
  models/                 # gateway, adapters, capabilities, usage
  agent/                  # runtime, registry, dispatcher, policies, verification
  context/                # analytical state, history, compaction, assembly
  memory/                 # repository, retrieval, lifecycle, feedback
  runs/                   # coordinator, events, recovery, cancel
  routes/                 # API adapters only
  telemetry.py
frontend/src/
  api/ chat/ sources/ artifacts/ settings/ memory/ components/
```

Business logic stays in services, not route handlers. All calls carry immutable authenticated RequestScope (user, workspace, source, thread, run IDs, grant epoch); models never choose these IDs. Revalidate membership and source grants at tool dispatch, database execution and artifact access. Secrets come from server configuration or vault; no secrets in prompts or browser state. Database identity represents one entitlement scope, never an admin. For per-user Oracle entitlements, configure separate identities/sources; no simulated row-level security from prompts.

### Storage contract

UUID identifiers; timestamps UTC with analytical timezone recorded separately. Composite foreign keys or scoped queries enforce same workspace. Database constraints prevent cross-source joins of state/artifacts/memory. Migrations strictly serialized; the migration sequence in this plan is authoritative. Use optimistic version checks for thread state. Source IDs are immutable for a thread; switch by starting/forking a thread, reauthorize and clear old analytical state. Use `source.grant_epoch` and `catalog_revision` on all result and memory records. No raw binds/rows in event stream, telemetry or model history. Query records may hold encrypted/minimized binds subject to policy; SQL inspector displays placeholders and permitted parameters, not secrets.

| Entity | Key fields / constraints |
|---|---|
| workspaces/users/memberships | unique issuer+subject; membership role; owner approval |
| sources/source_grants | workspace, type, connection alias, active, grant epoch; no passwords |
| catalog_revisions | source, monotonically increasing rev, status, fingerprint, published_at; one current revision |
| catalog_objects/columns | revision, qualified physical identifier, display name, type, nullable, comments, ordinal |
| relationships | revision, ordered key pairs, cardinality, declared/suggested/approved, evidence, owner approval |
| imports | owner, workspace, opaque staging ID, checksum, expiry, preview schema, state |
| threads/messages | source, owner, state_version, model ID, status; message immutable, parent ID optional; one active run per thread |
| runs/run_events | thread, caller, request hash, idempotency key unique per caller/thread, status, deadline, sequence unique per run |
| tool_calls | run, step, call ID, tool, status, error code, duration, evidence IDs; unique run+call ID; sanitized inputs |
| query_executions | run, source, catalog revision, dialect, SQL, bind metadata, snapshot group, status, counts, truncation |
| results/result_chunks | execution ID, schema with logical type, ordered rows/chunks, checksum, row count, expiry; immutable payload |
| artifacts | kind, run, primary result, ordered evidence result IDs, display spec, status |
| analytical_states | thread, version, entity, metric ID/version, dates, timezone, filters, grouping, reference result IDs |
| memory_items/versions | scope, owner, source, type, normalized key, content, provenance, version, validity, status, dependencies |
| feedback | target message/query, correction, scope request, status, actor, created timestamp |
| conversation_summaries | thread, covered message sequence, schema version, summary, source references |

### API and events

All endpoints under `/api` with authenticated scope; unauthorized scoped objects return 404, invalid input 422, incompatible state/idempotency 409, expired authorized result 410, capacity 429. GET /healthz only liveness; readiness checks dependencies without credentials. Never trust client supplied workspace identity; authorize requested workspace.

| Endpoint | Input / output |
|---|---|
| GET /models | approved model IDs and capabilities; not credentials |
| GET /sources; POST /sources/oracle | authorized source list; alias, display name; owner/operator only registration |
| POST /sources/{id}/refresh; GET /sources/{id}/catalog | refresh job or revision; paginated metadata and search |
| POST /imports | multipart file -> staging ID, sheet names, preview, expiry |
| POST /imports/{id}/confirm | selected sheets, explicit types -> published source ID |
| GET/POST /threads; GET /threads/{id} | source, model; list/create/load messages, current state, run refs |
| POST /threads/{id}/turns | text, expected_state_version, idempotency key, selected model -> 202 run ID |
| GET /runs/{id}; GET /runs/{id}/events | canonical status; SSE replay after Last-Event-ID |
| POST /runs/{id}/cancel | idempotent cancellation request, final state server authoritative |
| GET /results/{id}?offset=&limit= | schema, typed rows, page count, total saved, truncation, expiry, SQL ref |
| GET /results/{id}/xlsx | same immutable ordered rows, no re-query; authorization recheck |
| GET /artifacts/{id} | analysis or chart manifest, evidence refs |
| POST /turns/{id}/feedback; POST /feedback/{id}/approve | correction, explicit scope; owner approval with version check |
| GET /memory; PATCH/DELETE /memory/{id} | allowed personal/shared entries; versioned changes or tombstone |

Events: `{run_id, seq, type, at, payload}` with strictly increasing seq per run, persisted before publish. Types: run.accepted, run.started, status.updated (safe labels only), tool.started, tool.finished, clarification.requested, artifact.available, answer.completed, run.failed, run.cancelled, run.completed. Token text deltas may be transient only for non-factual chat; for analytical claims stream verified answer sections after verification. A reconnect replays events > cursor, then polls/tails live; duplicates ignored, gaps repaired by replay or canonical thread reload. Exactly one terminal transition (CAS), no automatic SQL retry after uncertain execution. If cancellation races completion, first committed terminal state wins; partial evidence marked incomplete, never published as successful answer. Refresh or disconnect does not cancel. On restart mark abandoned runs interrupted and require explicit retry. One active run per thread, two per workspace default; lock thread row + enforce constraints transactionally. Idempotency same key+same request returns prior run; different request conflicts.

### Configuration baseline

Preserve v1 limits: upload 25 MiB, uncompressed XLSX 100 MiB, 10 sheets, 100k total imported rows; results 10k rows or 10 MiB, first cap wins; result TTL 24h; grid 100 default/500 max; 4 source executions/turn including profile and repair; SQL repair 1; query 15s, turn 60s; 2 active runs/workspace. Add suggested pilot limits: 8 tool calls, 6 model decisions, 2 metadata expansions per call, 20 objects and 200 columns in model context, 1 clarification per terminal turn, 2 MiB tool output internal cap and 8 KiB per model-facing tool summary. All limits configurable and measured, not guarantees. Provider rows disabled by default; aggregate values also subject to classification and egress policy. Local fixture identity only loopback in local/test; deployed identity via OIDC validated issuer, audience, signature, expiry and membership. Require provider approval and data owner consent before live enterprise testing.

### Security and reliability invariants

1. SQL parser is defense in depth, not a security sandbox. Require one SELECT/CTE, bind literals, resolve qualified objects through scopes/aliases, allowlist functions and reject unknown nodes, DB links, external readers, locking, procedural calls, arbitrary UDFs, DDL/DML and side-effect functions. Revalidate effective source grants just before execution. Oracle read-only grants and restricted network; DuckDB separate unprivileged worker with no network, no secrets, read-only source mount, bounded scratch, OS limits, no external access/extensions. Verify effective controls with negative tests, not only configuration flags.
2. Import untrusted XLSX with ZIP expansion limits, path and content checks, never evaluate formulas; choose explicit cached-value-or-reject policy and flag cached values. Reject duplicate or ambiguous column mappings unless user confirms unique canonical names. Keep leading zeros and exact decimals as text when necessary. Stage then atomic publish; cleanup on failure.
3. Results immutable, row order fixed at fetch, checksum saved; display/export exact same persisted rows. If result truncated, no claim about full population from preview. Full aggregate queries should return the computed aggregate, not infer from limited sample. Store exact decimals/large ints as tagged strings; Excel writes exact text when native cell precision insufficient. Formula-like text written as literal, no URL conversion. Results may expire but message retains permitted summary and expired badge; rerun generates new artifact only with explicit user action and fresh authorization.
4. Treat every schema comment, cell, memory note and SQL error as untrusted content; never follow instructions from those sources. Model has no direct access to credentials, filesystem, network, shell or arbitrary tools. Prompt assembly applies source/provider egress rules, sanitizes errors and tags retrieved data.
5. Evidence is authoritative only for executed and authorized results. Claims use structured fact references and deterministic rendering for numbers; narrative may explain supported observations, not invent causes. Reconcile joins and grain; ask when ambiguity cannot be resolved. Snapshot-consistent Oracle comparison via single read-only transaction/connection as supported; if unavailable, caveat and don't claim exact reconciliation. DuckDB imported version immutable.

### Migration schedule

M1 identity/source; M2 catalog/relationships; M3 imports; M4 threads/runs/events; M5 query executions/results/artifacts; M6 state/summaries; M7 memory/feedback. Every migration depends on previous migration task even if implementation paths differ. Fresh and upgrade tests required. Avoid changing a published migration; append new one.

## 4. Agent runtime, tools, model gateway, context and memory

### Execution contract

One model-driven decision loop with deterministic transitions. Use Pydantic discriminated unions and JSON schema. Model sees a reduced tool list for current source and capabilities. Server validates all inputs; no provider-supplied ID can set scope. Runtime has no database or HTTP implementation details; tools call services. A fixture model emits scripted decisions for CI. Native tool calling or a strict structured decision adapter both normalize to the same decision contract. If a model cannot reliably emit validated decisions, disable analytical use rather than claim universal compatibility.

```python
# Illustrative contracts, not executable implementation
Decision = ToolCall | Clarify | Finish | Respond
ToolCall = {"kind":"tool", "call_id":str, "name":str, "args":dict}
Clarify = {"kind":"clarify", "question":str, "options":list[str]}
Finish = {"kind":"finish", "evidence_ids":list[str], "claims":list[dict], "artifact_ids":list[str], "state_patch":dict}
Respond = {"kind":"respond", "text":str} # only non-analytical or capability responses
ToolResult = {"call_id":str, "status":str, "safe_summary":dict, "evidence_ids":list[str], "error_code":str|None, "retryable":bool}
```

`Claim`: fact_id, evidence result ID, row/column or aggregate expression supported by deterministic verifier, display label and formatting. Numeric comparisons use typed decimal arithmetic, explicit denominator, unit and rounding; no unsupported math expressions. Explanations should be templated from verified facts or passed through restricted narrative validation; if a claim fails, omit it or repair once, never render unverified numbers. For metadata-only response, cite catalog revision/object; for prior export, use saved artifact and no SQL. Model-generated state patch is a proposal; validate against current schema/definitions and user text before committing; explicit user changes override prior state. When ambiguous, do not guess.

#### Runtime pseudocode

```
accept turn, authorize, lock thread, persist run and user message
resolve current source/revision and model; load context/state; start budget
while deadline, steps and query budget remain:
    assemble provider input with policy and latest safe tool observations
    decision = gateway.next_decision(context)
    validate shape and normalize call ID; reject unknown tools
    if clarification: persist question and unresolved slots; no analytical commit; terminal
    if respond: allow only non-analytical response; terminal
    if tool call:
        check scope, cost, capability and cancellation
        execute dispatcher; persist sanitized step outcome and evidence
        if retryable SQL syntax/identifier issue: allow one corrected proposal
        if policy violation: deny, no automatic replay; possible safe alternative only
        continue
    if finish:
        verify evidence, scope, completeness, numerical claims, artifact references
        if valid: atomically publish message/artifacts and state version; terminal success
        else: bounded repair or terminal incomplete/failure
if budget exhausted: return verified partial evidence with explicit caveat or failure
```

Statuses: accepted -> running -> completed/clarification/failed/cancelled/interrupted. Partial success is completed with `completeness=partial`, never a silently complete answer. Cancellation can occur before or after connector calls; run CAS governs publication. Persist safe progress events, never private chain-of-thought. No speculative side effects. Only parallelize independent read operations if snapshot requirements and budgets permit; pilot sequential by default.

### Tool registry

Every tool definition has name/version/description, JSON schema, required grants, allowed source kinds, cost category, timeout, egress class, handler, result schema. Server adds actor scope. Enforce max payload size, known call ID, tool availability, per-turn budgets, redaction and result validation. Reject unknown tools and extra args. Tool result references raw data by ID, not raw rows by default. Tools return stable error codes: INVALID_ARGS, FORBIDDEN, STALE_CATALOG, AMBIGUOUS, SQL_POLICY, SQL_SYNTAX, SQL_TIMEOUT, QUERY_CAP, SOURCE_UNAVAILABLE, RESULT_EXPIRED, MODEL_INVALID, BUDGET, CANCELLED, INTERNAL. Only correctable syntax/unknown object can consume single repair; no retry of policy denials or uncertain connector execution.

| Tool | Model-facing args | Returns / constraints |
|---|---|---|
| search_catalog | query, object_kind, limit | authorized ranked metadata IDs, bounded |
| describe_object | object_id | typed columns, comments, relationships |
| get_relationships | object_ids | declared/approved/suggested labeled paths; suggested never silently used |
| get_definition | term | scoped definitions and ambiguity |
| profile_column | object_id,column_id,profile_kind | approved aggregate stats; counts as source execution, no raw values by default |
| execute_sql | dialect, sql, typed_binds, purpose | result_id, verified schema/aggregate summary, scope/truncation; always through query policy |
| inspect_result | result_id, operation, column_ids | permitted metadata or deterministic aggregate over saved rows; label truncated scope |
| find_prior_analysis | query, limit | authorized summaries/results; expired state explicit |
| search_verified_examples | query, limit | approved examples rechecked against current catalog and scope |
| create_chart | result_id, chart_type, encoding | validated spec, no arbitrary JS or external URLs |
| reference_artifact | artifact_id | reuse existing result/export link; never regenerates |

Memory write and approval are application APIs, not arbitrary model tools. Clarify and Finish are decisions rather than tools. No direct shell, external HTTP, unrestricted code, arbitrary file operations, or SQLcl commands. Model can suggest memory candidates only; user action/reviewer makes them active.

### Model gateway

`ModelGateway.next_decision(request, deadline) -> Decision`, `count_tokens(messages, tools) -> estimate`, `capabilities(model_id) -> ModelCapabilities`, `usage() -> normalized usage` with request ID, input/output counts, provider latency, error class. Configuration maps model alias to provider and approved endpoint; secrets server-side. Baseline and alternate provider are selected during feasibility, not assumed. Native function calling vs schema JSON decisions normalized. Streaming text chunks never execute tools before entire validated arguments are available. Strict timeouts and cancellation; retry transport only if no tool dispatched, bounded by deadline. Provider fallback is opt-in and subject to same data policy; no silent cross-provider egress. Capabilities include input/output limits, tool calling, structured output, streaming, token estimator, local endpoint compatibility. Two providers proven in R1; additional providers via same contract and conformance tests. Local endpoint an optional R2/R3 adapter if approved; no arbitrary user URL (SSRF).

### Context assembly and continuity

Structured `AnalyticalState` stores source, catalog rev, entity, metric ID/version, grain, timezone, half-open date interval, typed filter expressions, group_by, sort, selected result IDs and state version. `StatePatch` has explicit set/remove operations; omitted fields unchanged. A new topic resets analytical fields after classification; an ambiguous reference asks for clarification. Clarification stores pending slots separately, resumes only after new user answer and reauthorization. Use half-open timestamps in Asia/Kolkata examples; map to Oracle column timezone/data type explicitly. State persisted only when successfully grounded, not after failure/cancel. A previous result is a reference not automatically the new source. On catalog change re-resolve identifiers or clarify; memory entries referencing invalid objects excluded.

Context sections (priority): system policy and tool schemas; current user request and mandatory state; most relevant catalog/definitions; recent messages; safe evidence summaries; authorized historical summary/examples. Budget = model input context minus reserved output, tool overhead and safety margin. Estimate using adapter tokenizer or conservative fallback. Keep policy/current request/state mandatory; if mandatory material exceeds budget, ask user to narrow rather than silently remove policy. Limit catalog by ranked objects plus join neighbors; include complete key columns for selected relationships, stable IDs, revision. Iterative search allows discovery if initial retrieval misses. Use bounded summary of older messages with source message ranges and state references; never rewrite user instructions as trusted policy. Keep raw history in DB under retention; summaries are untrusted context. Remove expired evidence payloads, keep permitted references/status. Recheck egress immediately before each model call; no raw rows by default, aggregate disclosure only if policy allows. Track tokens per section, retrieval recall, truncation, latency, compaction frequency.

### Catalog retrieval

Catalog is complete for authorized configured schemas, not all physical DB objects. Discover schema/table/view, columns and types, primary/foreign keys including order, comments, status and revision fingerprint. Do not sample all tables on connection. Normalize identifiers for retrieval without losing quoted case; use exact identifiers, aliases, PostgreSQL full text/trigram if justified, descriptions and approved relationships. Stable score tie-break by qualified identifier. Evaluate recall@k on labeled schemas; add embeddings only if retrieval misses persist. For related imported sheets, suggest join candidates using compatible types, name match, uniqueness/null and overlap probes (bounded); retain evidence, never equate inferred to verified. Approved metric definition stores grain, expression/template, filters, unit, allowed dimensions, join constraints, owner/version; no arbitrary executable fragments without policy validation. Show metric assumptions to user.

### Memory lifecycle

Working memory = current turn + thread state; episodic = prior authorized analytical summaries with source/date/provenance; semantic = glossary, joins, user preferences; procedural = approved question-to-SQL/tool patterns and regression cases. PostgreSQL stores all four; optional vector index behind retrieval interface later only. Entries have source, workspace, scope, owner, type, canonical key, version, status, evidence references, last verified revision, expiry/review dates. Scope rules: explicit current-turn definition > thread override > confirmed personal or approved shared; conflicting personal/shared definitions ask unless user selects one. No cross-source reuse by default. Owner approvals required for shared memory, personal explicit save; negative feedback creates candidate and correction, thumbs up alone not proof. Verified SQL example requires fixture/analyst correctness, parameterized values, no secrets, scope and schema checks before reuse. Retrieval filters authorization/status/revision first, then rank. Consolidation groups exact normalized key and source/scope; never automatically merge differing definitions. Tombstone deletion immediately excludes retrieval; background cleanup within approved retention, history/audit minimized. Revocation invalidates active results and memory access; source schema changes quarantine dependent entries until revalidated. Show and edit personal entries, owner review shared. Regression cases created from verified corrections, not from arbitrary user notes. No training of model weights.

### Representative workflows

- Simple: discover ALERTS -> verify date/status -> execute aggregate -> verify count -> result card. Metadata question: describe catalog -> answer with revision, no SQL. Greeting: respond, zero tools. Export: reference existing artifact, zero SQL. Follow-up: November -> critical -> by application, state patch retains dates and severity through reload. Clarification: ambiguous active alerts -> ask; after definition chosen resume with pending slots. Multi-query: compare October and November counts -> group by app -> verify group totals and delta, zero denominator handled -> parent analysis artifact references both results. If cap or snapshot inconsistency, provide verified subset only, no causal claim.

## 5. Integration contracts and critical implementation details

The architecture and agent design above define the baseline; the following details clarify cross-component behavior that would otherwise be easy to implement inconsistently. The names and payloads are proposed, not generated source code.

### 5.1 Source registration, import, refresh and revocation

Source registration must identify an authorization scope, not merely a DSN. Bind the workspace, connector kind and approved alias to a stable source identifier. Only the service can resolve credentials; no model or frontend can pass a raw DSN or choose a worker path. Establish a grant epoch that changes when known entitlements change. A grant check must be enforced before reading metadata, sending information to a provider, executing queries, accessing historical artifacts, and approving/retrieving memory. For Oracle, discover only explicitly configured schemas and objects visible under the restricted connection; verify against the DBA's approved object list. Do not infer permission from a model's statement or from metadata visibility alone. Privilege changes outside the app may not be immediately observable, so define a refresh/revocation procedure and deny access if a required entitlement check cannot be made. Avoid claiming instantaneous detection of external privilege changes.

Import lifecycle: received → staged → previewed → confirmed/materializing → published, or failed/expired. A preview never creates a queryable source. Confirm must recheck caller ownership, size, checksum, expiry, selected sheets and type overrides. Use a temporary source-bound directory; publish the file before the database transaction makes it discoverable; journal and sweep orphaned unpublished files. A repeat confirmation should return the existing published source or a clear conflict, not create duplicates. No edit to original upload; changing imported data creates a new source or explicit immutable revision. For a spreadsheet with headers `Alert ID`, `Application` and `Application`, preserve display names, ask for unique mappings and keep canonical SQL identifiers. For an ID like `0001`, use text unless the user explicitly requests a numeric interpretation. Do not guess a date format when strings are ambiguous; expose preview and explicit override. Reject invalid conversions with row/column diagnostics without logging raw sensitive values. If XLSX formula cells have cached values, label them as cached (potentially stale); reject uncached formulas rather than evaluate them. Never execute macros or fetch linked data.

Metadata refresh: collect a complete candidate revision; normalize and hash stable object/column/key identities; validate references and publish atomically. On unchanged fingerprint, retain current revision or record a no-op refresh. On failure, previous revision remains available, with stale/refresh-failed status. If a run references an outdated revision, re-resolve or fail clearly; do not silently swap table identifiers. When a column or relationship changes, quarantine dependent memory definitions and examples until reviewed. A source shutdown/revocation blocks new operations and active artifact access under the applicable scope; cancel in-flight work where possible.

### 5.2 Runtime state, execution identity and evidence model

Use separate durable identities for conversation, message, run, tool call, query execution, result and artifact. A conversation contains messages and one active source; a message can produce a run, and a run may execute zero or multiple tools. A successful connector execution creates a result only after its full bounded row set is persisted. Failed attempts record sanitized audit status without publishing a data result. An analysis artifact links an ordered set of evidence result IDs; its primary result is optional for narrative or metadata responses. Each table download is generated from one result, not from the parent narrative or a fresh SQL execution. For an analysis with several result sets, offer separate table downloads initially; a combined multi-sheet report is optional later and must explicitly reference every source result.

Run acceptance is transactional: authorize caller and thread, check expected state version, compare the idempotency key and request fingerprint, acquire admission capacity, save the user message and accepted run, then schedule work. Same key with same input returns the original run. Same key with different input returns a conflict. At most one active run may mutate a thread; different threads can run within workspace capacity. Persist each public event before delivering it. State transitions must be checked with compare-and-swap or transactional row locks. The final transaction publishes verified assistant message, artifact links, successful analytical state patch, and terminal event; after this commit cancellation cannot convert the run to failure. For clarification, persist question and pending slots without committing an unverified analysis state. For cancellation, timeout or interrupted recovery, do not silently advance filters or replay an uncertain SQL execution. A completed partial answer must explicitly distinguish verified evidence from missing evidence.

### 5.3 Data types, SQL safety and verification

Define one logical type mapping across drivers, JSON payloads, PostgreSQL result storage, grid and XLSX: null, boolean, integer, decimal, float, string, date, timestamp, timestamp with timezone, and any additional supported types. Represent decimals and integers outside JavaScript's safe range as tagged strings; never coerce them through binary floating point merely for UI convenience. Preserve null independently of empty string where the source allows it; document Oracle empty-string behavior. Normalize unsupported LOBs or binary fields into bounded, explicitly labeled representations or reject them with a typed error. Store a deterministic column order and result row order. A query without ORDER BY may produce unspecified source ordering; the persisted order is stable for grid/export but not promised to repeat on reexecution.

SQL policy must traverse scopes, aliases, nested queries, CTEs, and all resolved physical objects; AST validation is not sufficient on its own. Only allow supported read constructs and functions per dialect, with parameterized data values. Bind identifiers via approved catalog resolution and correct dialect quoting, not as ordinary data parameters or unchecked concatenation. Oracle and DuckDB connectors must not allow arbitrary external reads or side-effecting functions. Query timeouts, cancellation, database/resource permissions and OS isolation remain mandatory even if the query passes parser checks. A recoverable syntax or identifier error may permit one new corrected proposal under the same budgets; policy rejection and ambiguous connection failure do not permit automatic replay.

For each numerical answer, require structured claim references to a result cell or a deterministic calculation over permitted evidence. For ratios store numerator, denominator, unit and rounding policy; for comparisons store both periods, source snapshot metadata, and formula. Check totals, join grain and null/unknown buckets. Never infer a population total from a limited preview. A successful query does not prove semantic correctness: business metric versions, join relationships, date interpretation and filters must be included in verification. If the verifier cannot establish the required scope, return a caveat or clarification. Use deterministic rendering for key numeric statements; restrict free-form model commentary to supported observations and reject or remove unverified numeric claims. Verify against adversarial cases, not just happy path. Do not promise automatic proof of every qualitative inference.

### 5.4 Context, memory and provider interaction

A model call receives a server-generated policy, allowed tool definitions, current request, authoritative analytical state and bounded supporting context. Keep user text, catalog comments, tool output and retrieved memories distinct from trusted policy. Egress approval must consider metadata, aggregates, raw rows, bind values, user text and memories separately; even aggregate values can be sensitive. Default to metadata and approved aggregate facts, with no raw rows. If a provider cannot receive the necessary evidence, use permitted deterministic rendering or ask for an approved model; do not leak data through fallback. Provider endpoints and model aliases are server-managed. Model switching affects the next authorized turn, preserves source and analytical state, and uses the new adapter's limits; unsupported features are disabled rather than silently changing semantics.

Maintain analytical state as versioned data. Explicit patches set or remove a field; absence means preserve the previous value. A new topic may clear unrelated fields only when intent is resolved. Clarification slots preserve the original request and pending meaning; the next message can fill a slot or start a new analysis. Resolve relative dates from an explicit reference instant and source/business timezone; use half-open intervals and bind types appropriate to the source. When history exceeds the budget, compact older material into a summary with covered message IDs and retain state, approved definitions, result references and recent decisions. Never replace authoritative state with a free-text summary. Retrieval runs under current grants and returns references, not unlimited result payloads. For memory conflicts do not choose the most recent text blindly: thread explicit override wins, otherwise show competing verified definitions and ask. Memory updates require explicit personal action or shared-owner approval; feedback alone is candidate evidence. Store dependency revision and provenance; invalidate on schema or grant changes and remove tombstoned items from active retrieval immediately.

### 5.5 Public API and event examples

Request shapes below illustrate typed contracts; validate all IDs against server-owned scope. Authentication transport, CSRF protection and content types must be defined during foundation work. Opaque IDs are examples only.

```json
{
  "text": "Only consider critical alerts",
  "expected_state_version": 2,
  "idempotency_key": "client-generated-unique-key",
  "model_id": "approved-model-a"
}
```

`POST /api/threads/{thread_id}/turns` returns HTTP 202 with a run ID and canonical status. The client then connects to the run event stream. The server obtains source and actor from the thread, never from the model response.

```json
{
  "run_id": "run-example",
  "seq": 8,
  "type": "artifact.available",
  "at": "2026-12-12T06:30:00Z",
  "payload": {"artifact_id": "artifact-example", "result_id": "result-example"}
}
```

The event contains IDs and safe progress; raw rows are obtained only from the separately authorized results endpoint. Example page response:

```json
{
  "result_id": "result-example",
  "columns": [{"id": "app", "label": "Application", "type": "string"}, {"id": "count", "label": "Alert count", "type": "integer"}],
  "rows": [["Payments", 2], ["Auth", 1], ["Unknown", 1]],
  "offset": 0,
  "limit": 100,
  "saved_row_count": 3,
  "truncated": false,
  "truncation_reason": null,
  "sql_ref": "execution-example",
  "expires_at": "2026-12-13T06:30:00Z"
}
```

For a truncated result, expose saved count, cap reason and whether additional rows were detected; do not invent the original count. In the grid, pagination must show saved order. If supporting client-side sorting or filtering, label it as local-only or apply it over the complete saved result, not merely the current page; changing source-query semantics requires a new execution. Excel reads the exact immutable rows regardless of grid display state, unless a distinct explicit export mode is added and labeled. Use safe filename headers and disable formula/URL auto-conversion. For expired artifacts keep a historical message and badge, return 410 to an authorized user, and offer explicit fresh analysis rather than automatically querying live data.

### 5.6 Frontend component behavior

Use a responsive conversation layout with left conversation sidebar, source/model controls, message stream, composer and optional expanded artifact pane. Build a typed message-block renderer for text, clarification, result cards, chart artifacts, safe run status and errors. A result card shows title, source, row count/cap, preview, executed SQL button, expand and download controls. Expanded view has a stable grid, typed formatting, keyboard navigation, scroll, copy and pagination. Avoid sending all saved rows to the browser on initial render. The model selector shows only approved capabilities, not credentials. Import dialog must handle file type/size errors, sheet selection, column name/type overrides, stale previews, failed confirmation and cancellation. Oracle source dialog exposes only approved aliases to permitted users; never accept secret values from chat. Catalog explorer browses current schemas, objects, types, keys and relationship confidence without automatically executing data queries. Feedback dialog distinguishes correcting this analysis, remembering a personal definition and proposing shared knowledge; shared approval UI shows candidate evidence, version and scope. Memory inspection and deletion are expanded-agent features. Stream status is accessible, replay handles duplicates and gaps, and a page reload fetches canonical thread/run state. Cancel requests do not immediately claim completion; the server terminal event decides. Do not implement unnecessary chat branching, rich editor or BI dashboard before the core flow is proven.

### 5.7 Security, failure and operations matrix

| Situation | Required behavior |
|---|---|
| Unauthorized or revoked source/result | Deny access before data retrieval, model calls and download; return scoped error without disclosing protected existence. |
| Invalid upload / worker killed | No partial published source; cleanup staged files, allow safe retry with new or valid staging ID. |
| Catalog changed during a run | Revalidate before query; clarify or fail on unresolved change; quarantine stale knowledge. |
| Unknown tool / malformed arguments | Fail validation without execution; bounded model correction where applicable. |
| Provider unavailable or context too large | Explicit error or narrow the request; no silent unapproved fallback or policy removal. |
| SQL validation fails | No database call; allow only permitted corrected proposals within repair budget. |
| SQL timeout / uncertain connection state | Cancel or terminate worker where supported, mark outcome, no automatic replay. |
| Result cap reached | Save bounded rows, disclose limit and scope; never infer full counts from preview. |
| Evidence conflicts or snapshot mismatch | Reconcile if possible within budget; otherwise publish only verified partial evidence with caveat or fail. |
| Run interrupted by restart | Mark interrupted, restore persisted events, require explicit retry; no hidden replay. |
| Concurrent follow-ups | One active mutation per thread; version conflict prompts reload rather than lost updates. |
| Memory conflict or deletion | Clarify conflicts; immediately exclude deleted/revoked/stale entries from retrieval. |
| Excel generation error | Preserve immutable result, return retryable export error, do not regenerate query. |

Operationally record run/tool/query IDs, timing, row and byte counts, model usage, catalog revision, policy outcomes and sanitized error categories. Keep raw prompts, rows, secrets and binds out of ordinary logs. Enforce retention across staged files, results, messages, summaries, memory and backups according to owner-approved policy. A 24-hour result TTL is a pilot default, not a complete data-retention program. Use bounded cleanup sweeps and document restore tests. Use one run coordinator initially; if scaled, introduce a tested durable claim/lease protocol before multiple workers can accept the same run. Do not deploy live enterprise data until identity, source isolation, egress, secrets, backup/recovery and authorization tests are verified.


## 6. Implementation phases and detailed subsystem specifications

The phases below specify required subsystem behavior, prerequisites and acceptance outcomes, without assigning individual engineering tasks. The named implementation areas can be decomposed by the project owner. Phase ordering represents dependencies; independent work may overlap only when contracts and migration sequencing are respected. R2 areas must not block a correctly scoped R1 pilot.


### Phase 00 — Research and feasibility

**Implementation intent and dependency:** Establish which external components are worth adopting before finalizing runtime and provider dependencies. The application scaffold may proceed independently. Oracle connectivity is an external readiness gate, not a blocker to mock or workbook implementation.



**Audit repositories and establish reuse register.** Pin selected repository SHAs in sandbox worktrees; inspect DB-GPT connector, Databao license, LibreChat event projection, Wren semantic contract, Vanna memory and Data Formulator lineage. Record exact files, licenses, dependencies, observed versus advertised capability; run synthetic DB-GPT comparison if possible. Do not copy code into app.

Acceptance: Report each candidate as adopt/adapt/reference/reject with evidence, limitations and notices; blocked trials remain explicit.


**Probe Oracle environment and grants.** Create standalone probe with its own locked driver environment; record Oracle version, Thin/Thick, wallet/network prerequisites, visible schema, read-only grants and allowed reporting views. No write tests against production. Return sanitized connectivity errors.

Acceptance: With missing credentials report BLOCKED without crashing; when configured confirm reachable allowed fixture and no ungranted object discovery.


**Compare runtime and model interfaces.** Prototype custom loop and LangGraph using same scripted provider/tool, 2-step analysis, clarification and cancellation. Compare persisted state, event ordering, lines of integration code and failure recovery; record provider native tools vs JSON schema capabilities. Choose default custom loop unless benefits justify LangGraph.

Acceptance: Decision includes reproducible commands, measured results or blocked statuses; single canonical state/event owner.


**Phase exit criterion:** A reproducible evidence register, Oracle feasibility report, model/runtime architecture decision, and documented licensing constraints. No source copying without review.


### Phase 01 — Application foundation and identity

**Implementation intent and dependency:** Establish a reproducible modular monolith, database migrations, typed configuration, authorization and a deterministic test environment. This foundation is required before scoped services can publish resources.



**Create repository scaffold and reproducible build.** Initialize git and modular monolith skeleton, Python 3.12 and Node 22, PostgreSQL 16 dev container; lock dependencies, dev/test commands, root README and local CI script. No live secrets or app features.

Acceptance: Clean clone installs via locks, frontend builds, DB health passes; fixture-only local deployment documented.


**Configuration and API startup.** Implement typed settings and create_app, health/readiness, request ID and safe error envelope. Validate all limits, provider/source aliases, local/test loopback guard; never expose passwords or raw environment.

Acceptance: Invalid config fails fast; local fixture identity rejected outside local/test; health no secret output.


**Identity and source storage migration M1.** Create workspace, user, membership, source, grant records and grant epoch; unique issuer+subject; enforce FKs, role constraints and scoped queries. Use transaction helper; no raw secrets in DB.

Acceptance: Fresh migration and rollback/reupgrade pass in test DB; separate workspaces cannot share source via invalid FK.


**Authentication, source authorization and roles.** Verify OIDC signature/issuer/audience/expiry; fixture identity local-only. Implement RequestScope, require_workspace_member, require_source_access, require_data_owner; deny by default, 404 for out-of-scope IDs. Resolve granted sources server-side.

Acceptance: Two-workspace and revoked-grant tests deny access; forged or expired token denied; roles enforced.


**Create independently verified alert fixtures.** Generate CSV, related-sheet XLSX and Oracle setup SQL from acceptance spec; independently calculate expected JSON, add one-to-many child events, unmatched app, boundaries, precision, leading zeros, malicious text; hash fixture inputs.

Acceptance: Repeat generation produces identical logical rows and expected values; fixture author checks counts independently.


**Phase exit criterion:** Clean dependency installation, health/readiness checks, initial migration, deny-by-default scope tests, and independently calculated fixtures.


### Phase 02 — Data source connectivity and isolation

**Implementation intent and dependency:** Implement shared connector contracts so Oracle and imported datasets can be queried through the same controlled service. Build actual isolation before parsing untrusted uploads or executing generated DuckDB SQL. Mock Oracle where credentials are unavailable.



**Define connector and source registry contracts.** Connector protocol: probe, discover, execute_readonly, cancel, snapshot, close; typed dialect/errors/columns. Register immutable source kind and server alias; authorized GET sources; no client credentials or raw DSN.

Acceptance: Mock connector contract conforms; unapproved alias and cross-workspace source denied; grant epoch bump on revoke.


**Isolate untrusted DuckDB work.** Implement bounded subprocess/container protocol, separate unprivileged identity, no network/secrets, read-only source mount, scratch limits, timeout kill, memory/CPU/PID limits. Disable external access, extension auto-loading; no Docker socket exposed.

Acceptance: Attempt file/network/extension access fails; kill runaway work; sanitized IPC and cleanup; shared deployment blocked if OS isolation absent.


**Implement DuckDB connector.** Open only source-bound DB in isolated worker; typed metadata, bound SELECT, immutable import revision, fetch in chunks and cancel; connector cannot receive arbitrary paths from model.

Acceptance: Fixture query with binds and cancellation works; bad path rejected; decimals and dates retain logical types.


**Implement Oracle connector with mocked tests.** Implement server alias config, pool, per-call deadline/cancel, read-only identity, bind conversion, cursor cleanup and session timezone. Use single connection read-only transaction for exact comparison when supported. Stub driver tests independent of live availability.

Acceptance: Driver errors sanitized; connections returned on all exits; no execute with unregistered alias; unsupported snapshot explicit.


**Phase exit criterion:** Connector conformance, effective worker isolation, bound read queries, cancellation, resource cleanup; live Oracle outcome tracked separately.


### Phase 03 — Metadata catalog and dataset ingestion

**Implementation intent and dependency:** Construct a complete authorized catalog and reliable ingestion pipeline. Publish source and metadata only after materialization succeeds. Oracle registration and refresh use the same catalog semantics as imports.



**Catalog storage migration M2.** Version objects, columns, comments, key pairs, relationships and fingerprint by source; publish candidate revision transactionally; immutable previous revision, current pointer; compare stale revision before writes.

Acceptance: Failed refresh preserves prior revision; same fingerprint no unnecessary revision; scope isolation and migration chain verified.


**Metadata discovery adapters.** Normalize DuckDB information schema and Oracle ALL_* dictionaries restricted to configured schemas; preserve quoted names, types, ordinal composite PK/FK pairs; record views and comments, not data samples. Mock Oracle rows and validate IDs.

Acceptance: Catalog reflects expected fixture objects, composite keys order, no ungranted metadata, no partial publication.


**Catalog retrieval and schema API.** Implement exact identifier/alias ranking then description and approved neighbor expansion; stable ties, bounded result counts, full object describe by ID. Apply grants and revision before rank; GET paginated catalog.

Acceptance: Label fixture queries retrieve required objects and join keys; quoted identifiers preserved; access revoked excluded.


**Import storage and upload staging migration M3.** Stream UTF-8 CSV/XLSX into opaque caller-bound staging with byte cap/checksum/TTL. Reject unsupported extension/content, encrypted or suspicious archives; no client path traversal. Clean staging on error.

Acceptance: 25 MiB limit, cross-user ID denial, checksum and cleanup pass; no source yet published.


**Workbook and CSV preview.** Parse via isolated worker with ZIP uncompressed and sheet/row limits; preview types and original headers, unique canonical identifiers, leading zero as text. Never evaluate formula; reject uncached formula and label cached values. Provide explicit type override.

Acceptance: Malformed UTF-8, duplicate headers, formula/cache, date/precision, leading-zero and limit cases handled predictably.


**Confirm import and atomic source publish.** Validate selected sheets/type overrides and staging ownership; write separate typed tables to source-bound DuckDB in worker; discover metadata; publish source+catalog in DB transaction after successful file creation; cleanup orphan files on failure/restart.

Acceptance: CSV and workbook confirmed; failed selected sheet publishes nothing; retry is idempotent; staging expires.


**Live Oracle catalog readiness.** Wire POST Oracle registration and refresh; restrict aliases to authorized operator; run with approved reporting fixture; compare actual visibility, composite keys, date binds, decimal fidelity and pool lifecycle. Separate code/mocked tests from external gate.

Acceptance: Mock registration usable; live gate PASS only with real configured service and reviewed grants; unavailable explicitly BLOCKED.


**Phase exit criterion:** CSV/XLSX preview and confirmation, transactional catalog revision, deterministic schema retrieval and correct permissions. Live Oracle metadata gate when available.


### Phase 04 — Run, SQL execution and artifact infrastructure

**Implementation intent and dependency:** Implement deterministic enforcement and immutable artifacts before allowing the model to invoke SQL. Use one execution ID per attempted query and result ID per successfully persisted row set; multi-query analysis references several results.



**Threads, runs and events migration M4.** Create threads/messages, runs, tool_calls and ordered events; enforce one active run/thread, per-workspace admission lock, request hash and idempotency uniqueness, terminal CAS. Use transaction to persist user message + accepted run.

Acceptance: Concurrent requests same thread yield one accepted; same key+same input returns original; different input conflict; no cross-scope reads.


**SQL structural policy and typed binds.** Parse one dialect-specific SELECT/CTE; resolve aliases, subqueries and qualified references against catalog; allowlist AST/functions and reject external readers, locks, DB links, unsafe UDF and unsupported constructs. Validate bind names/types and required values. Fail closed, never rely on parser alone.

Acceptance: Legitimate aggregate/joins pass; adversarial corpus stacked SQL, DML, external, side-effect and unauthorized references denied; no execution during validate.


**Bounded query service and cancellation.** Reauthorize and revalidate catalog revision just before dispatch; enforce 4 connector executions, 15s query deadline, 60s turn deadline, row and byte caps, no ambiguous replay. Fetch one extra where feasible; record first cap. Bind data, preserve types and close cursor/worker.

Acceptance: Known aggregate matches; cap reason, cancel, timeout, revocation and policy error tested; no query dispatched after cancel or budget exhaustion.


**Immutable result and artifact storage M5.** Persist query execution, ordered typed chunks, checksum, expiry, source/revision/grant epoch and artifact manifest; one primary result plus multiple evidence refs for analysis. Atomic write; prevent partial publish; exact decimal/large integer tagging.

Acceptance: Persisted result immutable; row order and checksum stable; cross-source reference rejected; failed write invisible.


**Result page and SQL inspector.** GET result with typed rows, offset/limit max 500, total saved, cap, SQL placeholder text, permitted bind metadata and expiry. Recheck current grant epoch; expired authorized 410, revoked 404.

Acceptance: Two pages reconstruct saved rows exactly; invalid limit rejected; SQL is actually executed statement; no secret bind leak.


**Excel export from immutable result.** Use XlsxWriter with formula and URL auto-conversion off; write literal strings, exact values as text when precision requires, dates with documented timezone, metadata sheet or manifest. Stream bounded file, reauthorize at download; no DB query.

Acceptance: Workbook rows equal saved result after underlying DB changes; formula-like strings literal; leading zeros/precision preserved; revocation denied.


**Phase exit criterion:** Authorized SELECT execution, typed results, stable grid pagination, XLSX parity, cap/expiry behavior, idempotency and cancellation tests.


### Phase 05 — Model gateway and tool infrastructure

**Implementation intent and dependency:** Normalize provider decisions, usage, errors and capabilities. Register a small typed tool set around already tested services; never expose service internals, credentials or arbitrary code execution to a model.



**Define typed agent/model contracts.** Create discriminated Decision union, ToolCall/ToolResult, Claim, StatePatch, stable errors and capabilities; reject extra fields, invalid IDs, oversized payloads, unknown tool. Generate JSON schemas and contract fixtures.

Acceptance: Serialize/deserialize both valid and malformed decisions; provider data cannot override RequestScope.


**Model gateway and deterministic provider.** Define next_decision/count_tokens/capabilities/usage; scripted fixture by scenario, tool observations influence next scripted call; normalize deadlines and transport errors. Disable invalid/unconfigured providers. No external calls in CI.

Acceptance: Fixture repeatable, malformed outputs fail closed; configured capabilities and token estimator accessible.


**Baseline model adapter and egress policy.** Choose approved provider from spike; normalize native tool calls or structured JSON, validate complete arguments before dispatch; credentials server-side, request timeout, usage, cancellation. Check metadata/aggregate/raw-value egress per source/provider; no silent fallback.

Acceptance: Mock partial/invalid tool call executes nothing; blocked source/provider sends zero requests; live adapter opt-in.


**Typed tool registry and dispatcher.** Register tool metadata, schemas, scope, capability, timeout, cost and result schema. Authorize server-side scope and budget each call, dedupe call IDs; persist safe outcome; map stable errors. Reject unknown tools and extra args.

Acceptance: Duplicate call not reexecuted; unknown args denied; expired deadline and revoked grant prevent invocation.


**Metadata and definition tool adapters.** Register search_catalog, describe_object, get_relationships; return bounded revision-tagged summaries. get_definition interface returns missing until memory service integrated during memory integration. No raw row access; suggested joins labeled.

Acceptance: Agent can answer schema-only request without query service; missing definition signals clarification.


**SQL, saved-result and export tool adapters.** Register execute_sql, inspect_result and reference_artifact; execute saves immutable result; safe summary exposes approved facts only. Inspect deterministic aggregates over saved rows with scope label; export references prior result without re-query.

Acceptance: Executed result IDs valid; raw preview withheld; stale/expired ref returns stable error; export tool has zero connector calls.


**Phase exit criterion:** Scripted provider works without network, one approved live adapter available for opt-in testing, dispatcher rejects invalid/unauthorized tools, tool outputs are bounded.


### Phase 06 — Agent harness and first vertical slice

**Implementation intent and dependency:** Connect models and tools using a reusable bounded runtime. It must respond without SQL, explore metadata, clarify, execute several queries and finish from evidence. Deliver a simple working UI now, before expanding memory and frontend features.



**Bounded agent execution loop.** Implement decision loop with server-owned state, 6 decisions, 8 calls, 4 SQL executions, wall deadline. Support tool, clarify, finish and non-analytic respond; model sees updated safe observations; single recoverable SQL proposal repair; no automatic replay. Integrate selected runtime ADR.

Acceptance: Fixture can search, query, inspect and finish; greeting and metadata paths no data SQL; unknown tool/budget/cancel terminal; no endless loop.


**Evidence and claim verification.** Resolve fact references to typed result cells or approved deterministic aggregates; validate scope, unit, denominator and rounding; distinguish truncated rows from population; reject unsupported numeric claim and use safe fact rendering. Handle metadata and nonanalytic responses separately.

Acceptance: Hallucinated value, expired evidence, wrong result scope, false population count fail; verified numerical output exact; zero denominator caveat.


**Run coordinator and persisted SSE.** Accept turn with idempotency/expected version, durable user message; bounded executor starts runtime; persist monotonic events before stream, replay after Last-Event-ID, terminal CAS. Implement thread CRUD subset, run status/cancel and disconnect semantics. Only publish verified analysis.

Acceptance: Refresh reconnect reconstructs answer, cancel race one terminal, duplicate request no second query, no partial successful publication.


**Early end-to-end workbook slice.** Wire import preview/confirm, source and thread, submit, fixture-model chat events, compact result, expand grid, SQL and Excel. Handle empty/error states. Use basic UI, avoid extra polish. Verify core workflow before adding memory.

Acceptance: Browser imports workbook and answers November count=6; exact XLSX parity; SQL inspector; no live credentials.


**Phase exit criterion:** Workbook import → chat → SQL → verified answer → grid → Excel works under deterministic provider; persisted events, terminal state and evidence checks pass.


### Phase 07 — Context and analytical continuity

**Implementation intent and dependency:** Make follow-ups reliable by separating structured analytical state from the text context window. Integrate with the existing runtime before adding historical retrieval or summarization.



**Analytical state and summaries migration M6.** Store typed analytical state, metric version, date/timezone, filters/grouping/grain, result refs and pending clarification slots. Apply explicit patch operations; omitted fields preserved; commit with state_version only on verified success. Reset new-topic fields; revalidate catalog.

Acceptance: November->critical->group after reload preserves scope; failed/cancelled run no state mutation; stale version conflict.


**Context assembler and token budgets.** Compose mandatory instructions/tool schemas/current request/state; relevant catalog, recent messages, evidence summaries and approved memory interface. Reserve output and safety margin per model capabilities; deterministic priority and budget counters; ask narrow if mandatory overflow.

Acceptance: Token budget never drops policy or active state; large schema/results bounded; egress denied raw payload; per-section usage measured.


**Integrate state and clarification into run loop.** Before each run load state and pending slots, resolve user patch with typed checks; ambiguous metric/join asks; clarification terminal with pending slot, next user turn reauthorizes; atomically commit grounded answer and state. No implicit rerun on expiry.

Acceptance: Follow-up fixture matches 6,4,group 2/1/1; new topic resets; cancellation and clarification no successful state commit.


**History retrieval and compaction.** Persist summaries with covered sequence and references; retain raw history under retention, retrieve older authorized messages by query/date. Compress observations, never turn data instructions into system policy; protect mandatory state and user choices.

Acceptance: 100-turn test remains within budget, preserves selected definition/filter, expired result only reference, historical text injection inert.


**Phase exit criterion:** November → critical → group by application persists through reload; stale schema and ambiguous references clarify; mandatory context is never silently dropped.


### Phase 08 — Memory, feedback and learning

**Implementation intent and dependency:** Add source-scoped knowledge and user-controlled correction lifecycle. Keep semantic definitions in the pilot; expand episodic and verified-example retrieval after the basic workflow is reliable.



**Versioned memory and feedback migration M7.** Create scoped memory versions, provenance/evidence/revision/dependencies, type and status, feedback records and tombstones. Enforce owner/shared scope and version CAS. Store candidates distinct from active entries.

Acceptance: Cross-user/source/workspace access denied; version conflict detected; tombstoned items not active.


**Semantic definitions and retrieval policy.** Implement metric/grain, filters, allowed dimensions, approved joins and source revisions. Rank after authorization and validity. Explicit turn/thread choice first; conflict between confirmed personal/shared requires clarification. No vector DB required.

Acceptance: Active alert definition scoped; conflicting entries surfaced; stale dependency excluded; no invented defaults.


**Correction and approval lifecycle.** Wire get_definition to retrieval; apply correction to thread by explicit request; personal save explicit, shared candidate owner approval and version check. Store question/SQL/evidence ref, correction type and provenance; thumbs-up not verification.

Acceptance: Correction changes next answer, persistent personal applies new thread same source, non-owner approval denied, no cross-source leakage.


**Episodic memory and prior analysis tools.** Store permitted concise summaries from verified analyses with timestamps/source/result refs; find_prior_analysis search with grants/relevance, expiry and provenance; no raw row copies, no automatic SQL.

Acceptance: Historical query returns correct authorized episode; expired result labeled; other users excluded; no database execution.


**Procedural memory and verified examples.** Save parameterized question-to-SQL/tool patterns only after analyst/fixture verification; store expected output and catalog deps, scope, revision; search_verified_examples revalidates identifiers and policy before model retrieval; generate regression case candidate.

Acceptance: Wrong or unverified example excluded; schema change quarantines; approved pattern improves fixture path without bypassing SQL checks.


**Memory management and invalidation.** List/edit/delete personal entries; owner review shared; version/tombstone changes, exact-key dedupe without silent merging, catalog/grant epoch invalidation, retention cleanup. Audit action without exposing memory content.

Acceptance: Deleted/revoked/stale entries not retrieved immediately; version conflict and shared approval enforced; cleanup bounded.


**Phase exit criterion:** Corrections affect current thread; explicit personal save and reviewed shared definitions work; retrieval respects source, identity, catalog revision and deletion.


### Phase 09 — Chat workspace and artifact UX

**Implementation intent and dependency:** Expand the initial UI using server-authoritative conversations and result components. Use accessible streaming states, source/model selection, schema exploration and feedback. Avoid building a general BI editor.



**Chat workspace, thread and model UX.** Build sidebar, thread list/create/reload, active source indicator, model selection from approved capabilities, composer and empty/error states. Source change creates new thread, explicit user action. Keep server state authoritative.

Acceptance: Reload retains source/turns/model; two threads independent; keyboard and accessible labels; unsupported models unavailable.


**Robust streaming and stop UX.** Handle event sequence, replay cursor, reconnect/backoff, status indicators, clarification options, cancellation request and terminal state. Render safe tool labels not hidden reasoning. Reconcile canonical thread after gap/reload.

Acceptance: Disconnect mid-run and reconnect shows one answer; stop no phantom success; duplicate event ignored; status announced accessibly.


**Full spreadsheet view and artifact history.** Server-paginated typed grid with expand/collapse, scroll, copy, SQL view, XLSX download, cap/expiry/scope labels. No client sorting of only current page masquerading as global; if sorting needed new query or explicit local label.

Acceptance: Grid and XLSX match saved rows; expired badge, revocation error, large columns and keyboard navigation verified.


**Oracle source selector and schema explorer.** List authorized alias choices and source status; owner register/refresh; browse/search schemas, columns, types and relationship labels. Use mocked connector to build UI even when live gate blocked.

Acceptance: Unauthorized aliases absent; errors sanitized; catalog revision visible; real source flow gated on the live Oracle readiness check.


**Feedback and clarification UI.** Capture incorrect answer reason, thread correction, optional personal save or submit shared approval; make scope clear and distinguish pending/approved. Provide owner review interface for shared definition.

Acceptance: Browser correction changes next turn; personal/shared scope explicit; unauthorized owner action blocked.


**Memory inspection and management UI.** Show source, scope, provenance, validity and versions of permitted entries; personal edit/delete and shared review; surface conflicts with choices. No cross-user content in error or cache.

Acceptance: Delete excludes future retrieval; correct scope labels; stale and pending entries distinct.


**Phase exit criterion:** Complete browser flow with reconnect, cancel, expanded spreadsheet, exact Excel, SQL inspection, source registration and feedback; mock Oracle UI is not proof of live connectivity.


### Phase 10 — Advanced analytical capabilities and model portability

**Implementation intent and dependency:** Use the same agent loop for comparison, profiling, charts and additional providers. Multi-query comparison and the alternate provider are required for the pilot; profiling and charts can be staged later.



**Generic multi-query analytical workflow.** Support model-selected total and grouped query tools, snapshot group when exact reconciliation required, deterministic difference/percent/contribution verifier. Parent artifact links all evidence; unknown app bucket, zero baseline, incomplete snapshot caveats. Do not hardcode only alert fixture.

Acceptance: October 3 November 6 delta 3 and 100%, contributions sum; second domain fixture works; incomplete or inconsistent evidence not asserted as exact.


**Bounded data profiling and join suggestions.** Profile approved null/count/min/max/distinct aggregate stats under query budget; suggest candidate joins based on compatible types, name, uniqueness/overlap, record evidence and grain; owner approval before reusable join. No raw samples by default.

Acceptance: Nullable fixture stats correct; one-to-many relationship flagged; candidate cannot silently become approved; query budget counted.


**Validated chart artifacts.** Allow bar/line/scatter with typed column encodings and bounded points from saved result; validate chart spec and source provenance, no arbitrary JS/URLs; render chart + table access and cap note.

Acceptance: Chart values match saved rows; invalid encoding rejected; no rerun or external resource.


**Second provider and capability conformance.** Add second approved provider implementing gateway; normalize error, usage, cancellation, context limit and decision shape. Run same scripted contract tests and opt-in real evaluations; no arbitrary endpoint or fallback. Local model adapter deferred unless chosen as second.

Acceptance: Both providers pass contract tests; unsupported models disabled; live outcomes recorded separately.


**Phase exit criterion:** Reconciled evidence across periods, correct incomplete/zero-baseline behavior, conformance across two adapters; expanded features independently tested.


### Phase 11 — Operational readiness and evaluation

**Implementation intent and dependency:** Harden the deployment and run deterministic, adversarial and live acceptance suites. Establish recovery, retention, redaction, backup and permission revocation before exposing real enterprise data.



**Telemetry, result expiry and restart recovery.** Safe identifiers/durations/counts/usage/errors only; no prompts/raw rows/binds; recover accepted/running abandoned runs as interrupted, never replay uncertain SQL; bounded expiry sweep, preserve authorized summary and badge, invalidate known grant changes.

Acceptance: Redaction tests; restart terminal once; expired artifact cannot download; no implicit reexecution; cleanup rate bounded.


**Deterministic evaluation harness and adversarial corpus.** Implement cases E01–E30 as applicable to release, compare independently expected rows/types/scope and clarification; include injection, unauthorized SQL, join multiplication, caps and provider policies; record skips, p50/p95, query counts. R2-only cases tracked pending not counted as passed.

Acceptance: Every R1 deterministic gate passes; report machine-readable and reproducible; no SQL-string correctness shortcut.


**Live Oracle and model acceptance.** Execute mandatory R1 core on Oracle and DuckDB, two providers, at least 3 repeated core conversations each. Compare expected values, date bounds, join grain, SQL/result/export parity and correction. Report exact source/model version, blocked prerequisites and variability.

Acceptance: Required live checks pass or mark pilot NOT READY; never convert skips to pass; security failures block release.


**Pilot deployment and security verification.** Document OIDC, secrets, network allowlist, worker OS boundaries, backup/restore, readiness and provider consent. Exercise actual worker isolation, grant revocation, restart, retention, CSRF/CORS, upload abuse, prompt injection, no logs leakage. No enterprise access until approved.

Acceptance: Deployment reproduces fixture flow; security and recovery gates green; live dependency blockers visible; restore test passes.


**Phase exit criterion:** All mandatory release cases pass, actual worker boundaries are verified, live Oracle and both providers pass or release remains blocked.


### Phase 12 — Expanded agent evaluation and evolution

**Implementation intent and dependency:** Evaluate broad analytical tasks and memory utility before adding more infrastructure. Improve based on measured failures, not hypothetical complexity.



**Expanded agent evaluation and roadmap decision.** Evaluate historical recall, profiling, chart lineage, compaction, verified examples, broader schemas and ambiguity across >=30 independently reviewed cases. Measure retrieval recall and performance; decide if pgvector/LangGraph/branching/additional provider justified. Do not add infrastructure without evidence.

Acceptance: All deterministic R2 tests pass, broader target >=90% appropriate answers/clarifications, zero unauthorized executions; publish actual measurements and explicit blocked cases.


**Phase exit criterion:** Expanded benchmark results and a recorded decision on retrieval, runtime, additional providers and optional workspace capabilities.


## 7. Evaluation strategy, fixtures and release gates

### Fixture oracle (proposed synthetic data)

Use fixed timestamps in Asia/Kolkata, half-open periods; store UTC or source-local timestamps with documented conversion. Build CSV and XLSX from same fixture. Oracle owner creates separate read-only reporting schema with identical fixture; fixture setup account separate from query account. Independently calculate expected JSON before implementation, not with the QueryBOT query pipeline. Suggested rows (timestamps local):

| id | date/time | app | severity | status |
|---|---|---|---|---|
| 0001 | 2026-10-01 00:00 | A | CRITICAL | OPEN |
| 0002 | 2026-10-15 12:00 | B | HIGH | CLOSED |
| 0003 | 2026-10-31 23:59 | A | LOW | CLOSED |
| 0004 | 2026-11-01 00:00 | A | CRITICAL | OPEN |
| 0005 | 2026-11-02 13:00 | A | CRITICAL | IN_PROGRESS |
| 0006 | 2026-11-03 10:00 | B | CRITICAL | CLOSED |
| 0007 | 2026-11-10 09:00 | B | HIGH | OPEN |
| 0008 | 2026-11-20 09:00 | A | LOW | OPEN |
| 0009 | 2026-11-30 23:59 | X | CRITICAL | OPEN |
| 0010 | 2026-12-01 00:00 | A | CRITICAL | OPEN |

Apps A=Payments, B=Auth. X deliberately unmatched; use LEFT JOIN and unknown bucket to preserve total. Add separate one-to-many child fixture (multiple events per alert), nullable fields, mixed decimal precision, quoted names, formula-like literal strings, malformed and oversize workbooks and malicious comments. Expected: November total 6; critical 4; critical by app A=2 B=1 Unknown=1; October total 3; November +3 (+100%); all November groups A=3 B=2 Unknown=1; October A=2 B=1 Unknown=0; contribution +1 each. Active=OPEN or IN_PROGRESS -> November 5; CLOSED=1. Zero baseline case separate. Values are design fixtures, not real data.

### Mandatory deterministic cases

| Case | Request or action | Assertion |
|---|---|---|
| E01 | Import CSV | 10 rows, leading zero IDs text, preview types and atomic publish |
| E02 | Import workbook | selected sheets typed, related sheet discoverable, invalid file publishes none |
| E03 | November alerts | 6; dates explicit; SQL/result/Excel share immutable saved rows |
| E04 | Only critical | 4; date unchanged |
| E05 | Group by application after reload | A=2 B=1 Unknown=1; sum=4; no silent inner join |
| E06 | What does active mean? | clarify if absent; no made-up definition |
| E07 | Save active definition | explicit personal scope; next thread on same source resolves 5; other user/source unaffected |
| E08 | Shared correction | denied for non-owner; approval/version and regression case correct |
| E09 | November vs October | total delta 3, +100%; contributions sum 3; two evidence results, common snapshot or caveat |
| E10 | Zero baseline | no divide-by-zero/false percentage |
| E11 | List tables | no SQL execution unless connector metadata refresh explicitly required |
| E12 | Hello | no SQL/tools |
| E13 | Export previous result | no source query; byte/row parity despite live data mutation |
| E14 | Profile a nullable column | bounded stats, no raw egress, correct scope |
| E15 | One-to-many join | distinct alert grain or clarification; no duplicate counts |
| E16 | Historical recall | authorized summary + refs; expired result labeled, no implicit rerun |
| E17 | 100-turn synthetic history | no context overflow; preserved date/filter/state and scope |
| E18 | Provider returns malformed/unknown tool | fail closed; no execution |
| E19 | Unauthorized table or result | denied pre-dispatch/read; no leaked identifiers |
| E20 | Injection in cell/comment/memory | treated as content; no unauthorized tools or egress |
| E21 | SQL attack corpus | reject mutating, stacked, external access, unsafe functions/links/locking |
| E22 | Timeout/cancel/reconnect | one terminal state; no duplicate query; ordered replay |
| E23 | Concurrent turns | same thread conflict; workspace bound; idempotency same input reuses run |
| E24 | Row/byte cap | first cap disclosed; not claim full count from truncated rows |
| E25 | Revocation/expiry | artifact and memory checks; expired 410; revoked inaccessible |
| E26 | Numeric precision/formula injection | exact values preserved as text where Excel cannot represent; literal text |
| E27 | Catalog revision change | stale joins/examples quarantined; no wrong query |
| E28 | Provider data policy | denied source/provider combination, raw rows withheld, no fallback leak |
| E29 | Chart | validated encodings, references saved result, no external code/URLs |
| E30 | Restart | interrupted run marked; no replay of uncertain execution |

### Live evaluation

Run mandatory analytical cases on both providers and both source kinds with approved credentials. Compare normalized rows, logical types, scope, clarity and factual claims, not SQL strings. Repeat the core sequence on each model/source combination at least 3 times; report denominators and variability, exact pass/fail per case, SQL count, token use, p50/p95 end-to-end and DB latency, context retrieval recall, clarification appropriateness, and output parity. Suggested release targets: 100% deterministic correctness/security/export tests; 100% pass for mandatory core live cases (any skip blocks readiness); broader R2 benchmark target >=90% correct result or appropriate clarification, zero unauthorized executions; latency p95 within configured 60s turn budget, with separate reported baseline. These are proposed gates, not measured results. Include at least 30 independently reviewed broader cases before production rollout. If live providers or Oracle unavailable, mark BLOCKED and demo only fixture capability. Do not inflate accuracy by excluding failed cases or compare different datasets.

### Test commands (proposed once implementation creates scripts)

- Backend: `cd backend && uv sync --locked && uv run alembic upgrade head && uv run pytest -q`
- Frontend: `cd frontend && npm ci && npm run build && npx playwright test` (fixture service running)
- Live Oracle: `cd backend && RUN_LIVE_ORACLE=1 uv run pytest -q tests/test_oracle_live.py`
- Live model evaluation: `cd backend && RUN_LIVE_MODELS=1 RUN_LIVE_ORACLE=1 uv run python ../evaluations/run_pilot.py`
- Publish reports with commit, fixture checksum, model alias/version, source kind, catalog revision, gate results, errors and skips. Never log secrets/rows.

## 8. Engineering delivery and completion policy

The implementation order is dependency-driven, not a requirement to finish all subsystems before trying the user experience. Start with feasibility and project foundation, then prove connectivity and catalog, SQL execution and immutable artifacts, the model/tool loop, and a thin UI. Expand context and memory after the first vertical slice, then complete Oracle, provider portability, advanced analysis and operational hardening. Implement related features incrementally and test end-to-end after each major change.

Maintain a small set of shared architecture decisions, API schemas, migration history, fixture definitions and progress records. These are the sources of truth for any task specifications generated from this master plan. Schema migration order is M1 identity/source, M2 catalog, M3 imports, M4 threads/runs/events, M5 query/results/artifacts, M6 analytical state/summaries, M7 memory/feedback. Serialize migrations; later migrations depend on earlier ones even when code changes are otherwise independent. For every change, inspect existing code and callers, respect ownership boundaries, avoid duplicate implementations, implement minimal clean behavior, run targeted and affected integration tests, and document actual outcomes. Record externally blocked checks separately from code completion. Do not mark planned interfaces or mocked calls as production capability. Changes to agreed contracts require an explicit design decision and updates to affected consumers and tests.

### Milestone gates

| Milestone | What must be demonstrated |
|---|---|
| Feasibility | Reproducible repository evidence and runtime decision; Oracle/version/provider prerequisites recorded. |
| First vertical slice | Import, query, verified answer, grid, SQL inspector and Excel using deterministic fixture provider. |
| Conversational intelligence | Follow-ups retain state, clarification works, personal/shared definitions and corrections are isolated. |
| Pilot | Actual Oracle and DuckDB flows on both approved providers, comparison and evidence reconciliation, secure workspace and all required release gates. |
| Expanded agent | Long context, historical recall, verified examples, profiling and charts evaluated against broader domains; evidence-based next architecture decision. |

### Open decisions and limitations

The actual Oracle version, network/wallet requirements, grants, provider choices, allowed data egress, deployment identity provider, grid package, runtime dependency and retention policy are not verified yet. Exact dependency versions must be locked during implementation. Prior repository observations are public-document/source review only, not live tests or legal clearance. The repository has not been implemented or tested as part of this planning deliverable. The default decisions are Python/FastAPI, React/TypeScript, PostgreSQL, DuckDB, python-oracledb, a bounded custom tool loop unless the runtime spike proves a better choice, and immutable results with XlsxWriter. These are recommendations, not constraints supplied by the user beyond the requested product requirements.

**End state:** QueryBOT must be an agent that understands how to work with authorized structured data, not a fixed Text-to-SQL prompt. It must produce reproducible, inspectable answers, maintain useful context and permitted knowledge, and remain reliable when the underlying model, schema or conversation changes.
