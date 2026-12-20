# QueryBOT implementation tracker

## Comprehensive roadmap progress

The comprehensive M00–M13 plan governs scope and acceptance. Earlier numbered
task files are historical references.

- **M00:** Verified the existing repository, disposable PostgreSQL migrations,
  authentication and grants. Reconciled the ADRs and recorded the donor
  working-tree hashes and selective adaptations in the source migration map
  and reuse register. Chrome validated the standard packaged ASGI launch.
- **M01:** Migration `0006_source_column_policy` persists a source-wide SQLite
  table/column allowlist. Scoped owner and data-owner endpoints read and replace
  it using an expected grant epoch. Changes carry forward current source grants
  and invalidate earlier artifacts. Catalog discovery and the engine authorizer
  enforce the policy. Scoped SQLite execution also restricts functions and
  supports named binds and cancellation. DuckDB discovers views and keys from
  native metadata, and its worker uses bounded request input and POSIX process
  group termination. Oracle discovers ordered composite keys and cross-schema
  relationships with mock-driver validation. Production and untrusted execution
  remain disabled pending real isolation, production policy enforcement, Oracle
  connectivity and connector lifecycle tests. Local Oracle query execution
  requires an explicitly enabled fixture alias and is restricted to discovered
  objects, approved SQL functions, named binds and a read-only transaction.
- **M02–M03:** React consumes authenticated SSE progress and committed final
  answers. Migration `0007_investigation_runs` adds persisted run IDs, replay
  cursors, workspace admission, and database-backed cancellation. A running
  SQLite query checks cancellation, and cancel cannot replace a committed answer.
  The live OpenRouter streaming check passed for two Chinook turns and two
  synthetic alerts turns, including the joined application lookup and an
  independently verified critical-alert breakdown. When a rule depends on
  unresolved parameters, a typed clarification can end a turn before execution.
  Syntax repair and metadata expansion have configured per-turn and per-call limits.
  Added table description,
  declared relationships, named SQL binds, and result pagination and expiry.
  Result expiry hides old artifacts from reads and exports. The bounded
  `scripts.cleanup_expired_results` job deletes expired query results.
  Retention of transcript-derived facts requires further work.
- **M04:** Adapted the DB-GPT fallback token estimator and progressive skill
  loader. Tool schemas count against the input budget, old rounds are dropped
  together, and the latest round and system instructions are retained. Bundled
  analytical skill metadata and instructions load on demand, including Markdown
  references. Saved results are searchable by executed SQL and inspectable
  within the owning conversation and under current grants. Query evidence and
  chat messages share a transaction. Migration `0014_personal_memories` adds
  explicit personal notes across conversations, with optional query-result
  references and revocation checks. Migration `0015_recoverable_investigations`
  saves a pending objective so the owner can retry the latest interrupted turn
  after restart with its current authorization rechecked. Cleanup expires
  retained objectives. Context compaction uses otherwise unused budget for
  authorized evidence references so older results remain discoverable after
  whole rounds are omitted. Full fact extraction and resuming from an
  in-flight provider checkpoint remain open.
- **M05:** Migration `0008_catalog_revisions` persists scoped catalog revisions
  and independent table and column search documents. Added exact, PostgreSQL
  lexical, indexed trigram and optional embedding search with rank fusion and
  per-concept coverage. Owner-triggered refresh can build vectors when explicitly
  configured in local settings. A 1,500-table fixture passed retrieval with
  unrelated parent names, typos, multiple concepts, invalidation, relationship
  expansion and scripted embeddings. Migration `0019_indexed_catalog_edges`
  indexes both directions and backfills earlier revisions. The local
  1,500-table baseline retrieved all 7 concepts across 5 fixture queries,
  with mean table precision 1.000, warm p95 retrieval 56.3 ms, at most 180
  estimated schema tokens, and zero source metadata calls during warm
  retrieval. Table descriptions read a single scoped object from the active
  catalog revision. Explicit refresh reuses unchanged embedding documents.
  Approved live embeddings and enterprise catalog measurement remain open.
- **M06–M07:** Migration `0009_semantic_entries` adds source-scoped draft and
  published meanings with provenance. There is a React business glossary and
  published-term/value-mapping tools. Added declared multi-hop paths, exact
  column profiling, and join validation query generation for cardinality,
  overlap and fan-out. Authorized owners can draft and publish an inferred
  relationship from genuine join-validation evidence. Published edges are
  eligible for multi-hop discovery only within the current source grant epoch.
  Added exact duplicate, numeric and date-range profiling plus bounded
  deterministic row previews marked as samples, composite grain validation,
  and opt-in short-lived profile reuse with a timestamp. The glossary supports
  publication of terms, annotations, categorical mappings and evidenced joins.
  Migration `0022_business_documents` adds indexed, published source reference
  documents with scoped excerpts and provenance.
- **M08–M09:** Added numeric result statistics, result charts, repeated exact
  pattern discovery and a local Docker Python adapter for saved result input.
  The adapter requires an explicitly configured pinned image, bounds I/O and
  performs a container isolation probe before execution. Migration
  `0017_analysis_artifacts` persists JSON output, worker image, generated code
  and authorized input lineage. Migration `0024_analysis_input_lineage` extends
  analysis to multiple inputs from one conversation. View and export require
  every input's live grant and evidence retention.
  The real worker test
  is skipped here because no Docker, Podman or WSL installation is available.
  Added a pattern-discovery skill and exact single- or multi-key support and
  coverage, including missing-key and below-minimum counts. Both bundled
  synthetic alert formats (CSV and Excel) can be materialized
  as trusted local DuckDB fixtures. November alert IDs, application counts and
  workbook event fan-out match the independent expectations. Migration
  `0016_managed_datasets` implements owner-private CSV and Excel staging via
  the configured isolated parser and an app-authored DuckDB table that
  preserves literal values as text. The default upload limit is 25 MiB and
  the worker JSON output limit is 16 MiB, with a separate memory budget.
  Imports are serialized within each workspace and abandoned files are
  eligible for bounded cleanup. Host-side analytical parsing is disabled.
  The real worker gate and larger-file acceptance remain open. Chart PNG
  export is covered by the browser acceptance flow. Exact pattern discovery
  can use a half-open reporting period, event sequence analysis measures
  adjacent transitions, and a
  published pattern can serve as lineage for a governed rule draft.
- **M10–M12:** Migrations `0010_rule_imports` and `0011_grouping_contracts`
  provide private provisional Excel import history, editable agent proposals,
  exact match, numeric eligibility thresholds and fixed time-window rule versions,
  validation and decisions,
  deterministic runs, group review with original membership and removal reasons,
  and feedback lineage for subsequent drafts. The synthetic API workflow
  was exercised from import through approval and reviewed execution. Grouping
  on the DuckDB fixture uses the same version and approval workflow and has been
  checked against expected alert IDs. Run evidence includes unmatched records
  with missing-key, below-minimum, or review-removal reasons. The real
  workbook and enterprise identities are outstanding. An explicitly configured
  word-overlap rule supports transitive text grouping within structured keys,
  with hard pair and text bounds. Review checks that removals preserve the
  approved minimum size, coverage and connectivity. Explicit precomputed
  embedding rules use cosine similarity within structured keys, with a
  bounded pair budget and recorded embedding provenance. A 12,005-record
  fixture verified batch reads from one source statement, SQL population
  measurement, and paginated group membership. Rule versions can validate
  a bounded typed set of parameter values, independently measure the SQL
  denominator, and derive keys through a published single-match lookup.
  Migration `0020_group_review_policy` adds source-specific assignment,
  explicit rule and group submission, and optional separation of duties.
  Chrome acceptance passed for the synthetic workbook, approval and review
  flow against real PostgreSQL and local SQL. Live OpenRouter produced the
  approved synthetic workbook draft, which validated to 3 grouped and 2
  unmatched records. The actual workbook, approved enterprise embedding
  provenance, and business confidence and overlap semantics remain open.
- **M13:** Migrations `0012_investigation_provenance` and `0013_operational_limits`
  add source-grant replay controls for new answers, per-user and workspace turn
  admission limits, and indexes for bounded expired-result cleanup.
  Migration `0018_investigation_metrics` records terminal times and outcome
  codes, with workspace-only aggregate monitoring and structured terminal logs. A
  disposable PostgreSQL backup/restore passed. Oracle fixture metadata and
  connection configuration are implemented, with mock-driver checks. The
  environment still needs live Oracle, an approved AIaaS API contract and
  credentials, a real isolation runtime, and enterprise deployment verification.
  The staging manifest and image recipes are checked in. Their packaged ASGI
  entry point was exercised on the host, and the actual Docker build and
  staging readiness remain unverified. Both dependency audits are clean after upgrading Vitest to 5.1.2. The Windows
  and POSIX CI scripts can run the audits with `QB_AUDIT_DEPENDENCIES=1`.
- **Validation:** PostgreSQL policy/migration and artifact tests passed, as did
  frontend build and Vitest, SQLite interruption tests, DuckDB real fixture
  tests, Oracle mock metadata tests, context/skill tests, conversation rollback
  and replay, concurrent cancellation, synthetic grouping, and PostgreSQL
  restore. On 2026-12-17, the full backend regression passed with Chrome
  acceptance enabled, **203 passed and 7 optional checks skipped**. The Chrome
  scenario exercised streamed chat, CSV/Excel/PNG downloads, saved report
  refresh, dashboards, publishing documents and value mappings, and the
  workbook-to-reviewed-group workflow. The frontend production build and all
  four Vitest tests passed. Both dependency audits returned zero known
  vulnerabilities. The full CI script also passed the independent alert
  verifier and Oracle probe suite on the earlier review-policy checkpoint.
  The three opt-in live OpenRouter scenarios passed separately for Chinook
  counts, synthetic alert counts, and a model-proposed grouping rule.
- **Additional product features:** Saved SQL reports can refresh under current
  grants and dashboard cards reference only authorized, live result evidence.
  The inventory, refresh, and multi-report views are private to the owner.
- **Pending external acceptance:** Run the pinned container build and real
  sandbox and ingestion tests on approved POSIX infrastructure. Run the
  enterprise fixture with least-privilege Oracle credentials, then measure
  enterprise schema and grouping workload. Obtain the original workbook and
  approved confidence, eligibility and overlap rules before validating real
  grouping. AIaaS authentication, invocation, embeddings and enterprise
  data handling require the internal API contract and approved identities.
  Production readiness remains closed. The local release uses bounded
  fixture execution, and enterprise load sizing has no measured baseline.

## Resume point

1. On the approved POSIX worker, build the sandbox and application images and
   run `tests/test_python_sandbox.py` and `tests/test_managed_datasets.py` with
   their pinned image options. This is the first unverified infrastructure
   dependency. The Windows host has neither Docker nor Podman, and WSL reports
   that its runtime is absent.
2. Run `tests/test_oracle_connector.py` with the DBA-issued fixture variables
   and verify enterprise Thin/Thick, privilege, timeout and workload behavior
   against the actual instance. Keep fixture-only datasource gates in place
   until that validation is complete.
3. Replay workbook import, rule formulation, validation, approval, execution,
   review and feedback with the original workbook and approved business
   definitions. The bundled synthetic workbook does not determine enterprise
   confidence or overlap semantics.
4. Implement and validate the organization-specific AIaaS adapter against the
   supplied contract, then perform the enterprise acceptance and deployment
   checks. Local OpenRouter tests used only public or synthetic fixtures.

## Checkpoint 2026-12-16

- M2 grant integrity and SQLite source-kind migrations implemented; PostgreSQL
  migration, authorization and registry tests pass.
- Local fixture-only SQLite and DuckDB connectors and grant-scoped registry
  implemented. Oracle connector has limited mock coverage and is not registered.
  Real OS/container isolation is unavailable and managed/untrusted sources are
  denied. DuckDB metadata keys, Oracle key discovery and broader security tests
  are outstanding.
- Shared bounded agent loop, strict tool registry, OpenRouter adapter, scripted
  gateway, `list_sources`, `search_schema` and a local-fixture-only `execute_sql`
  implemented. Scripted multi-call,
  argument, authorization, budget and scoped SQLite discovery tests pass.
  A live OpenRouter request returned one native `add` tool call. The runtime is
  connected to private, PostgreSQL-backed conversations and the React UI.
  Query artifacts persist with ownership and current source-grant checks; the UI
  can reopen conversations, inspect results and export CSV or Excel. Streaming,
  richer evidence and production object grants are outstanding.
- Added SQLGlot table checks and SQLite engine-level table/column allowlisting;
  the local fixture tool derives its full-source policy from current metadata,
  enforces source grants and rechecks the grant after execution. This is not a
  substitute for persistent fine-grained enterprise permissions.
- Targeted conversation, migration, artifact revocation, SQL authorization and
  agent tests pass; frontend build and tests pass. The live OpenRouter agent
  queried the public Chinook fixture and returned the verified artist count (275)
  after a transient provider failure on an earlier run. A subsequent two-turn
  test timed out at the provider before its first decision; live follow-up
  acceptance remains unverified. Next: rerun that check and full regression; add
  persistent object grants, stronger SQL-function policy and
  complete connector isolation. Do not enable production registry resolution
  until its isolation and authorization gates pass.

### Resume checkpoint

- **M00:** Git baseline verified; pre-existing uncommitted changes retained.
  Backend and frontend baseline tests passed. DB-GPT donor is dirty; hashes for
  inspected reference files are in `research/querybot-migration-map.md`.
- **M01:** Partial. SQLite fixture registration, read-only queries, discovery,
  scoped SQL checks and exports exist. DuckDB subprocess and Oracle mock paths
  are incomplete; no verified container isolation, full connector registry,
  enterprise object grants or production data sources. SQLite fixture queries
  use a full-source grant to derive the local allowlist.
- **M02–M03:** Partial. Scripted agent, OpenRouter, native tool calls, budgets,
  private conversations, Chinook fixture queries and result UI exist. A real
  Chinook count passed once; a subsequent two-turn live test timed out before
  its first provider response. Streaming, robust cancellation, complete context
  management, full authorization and the R1 acceptance suite remain open.
- **M04–M13:** Not complete. No claims of completed skills, memory, scalable
  hybrid catalog, semantic layer, profiling, sandbox, patterns, Excel rule
  interpretation, governed grouping, review or enterprise deployment.
- **Next concrete work:** Complete and test the task02 worker isolation and
  Oracle connector contracts; enforce persistent table/column grants and safer
  function policies; complete cancellation, result/artifact lifecycle and live
  follow-up tests. Then proceed through task03/task04 and the later milestones.
  Keep local fixture-only routing and production readiness fail-closed until
  the required isolation and authorization tests pass.
- **External gates:** Docker/Podman are not installed on this host; Linux/container
  isolation needs a suitable runtime. Oracle credentials, AIaaS contract, real
  grouping workbook and grouping semantics remain external inputs. These gates
  do not prevent independent local implementation.

The existing `task02.md`–`task04.md` remain relevant foundations, but target
DuckDB and Oracle rather than the requested initial SQLite/Chinook demonstration.
Reconcile their interfaces and security controls before integrating this slice;
do not introduce a parallel authorization system.

1. **Internal SQLite read preview** — implemented in `backend/app/sqlite_readonly.py`.
   Existing equivalent: none found under `backend/app`. DB-GPT reference and
   licensing are recorded in `research/querybot-migration-map.md`. Tests cover
   row caps, exact completeness, prohibited writes, attachment, pragmas, stacked
   statements and missing files. The component is not user-facing. It needs
   byte limits, parameter binding, catalog discovery, stronger workload tests,
   cancellation and authorized object scoping before integration. Test:
   `pytest tests/test_sqlite_readonly.py` (run outside the repository when a
   local `.env` contains settings unrecognized by the current Settings model).
2. **Connector and authorization integration** — trace existing `RequestScope`,
   `SourceRepository`, planned M2 grant fixes and connector contracts. Implement
   authorized datasource resolution and selective catalog access; reject missing,
   revoked and cross-workspace sources without information leakage. Test against
   PostgreSQL and a synthetic SQLite fixture.
3. **SQL lifecycle and artifacts** — implement single-statement policy,
   dialect-aware validation, parameter binding, byte/fetch/work limits, sanitized
   errors and authorized evidence persistence. Test adversarial SQL and independently
   verify result completeness; do not expose unrestricted filesystem paths.
4. **Unified agent and OpenRouter** — trace DB-GPT message, tool, observation and
   model dependencies; select migration strategy. Implement provider interface,
   bounded tool loop, conversation persistence and follow-up handling. Test
   deterministic tool sequences and actual provider capabilities separately.
5. **Chinook end-to-end** — wire the existing frontend to authorized sessions,
   streaming and result inspection. Demonstrate real OpenRouter queries and
   follow-ups against independent reference SQL. This milestone remains incomplete.

Later milestones cover hybrid retrieval, verified semantic knowledge, isolated
sandboxing, pattern discovery, rule contracts, grouping and review. Existing
documentation is not a substitute for implementation or end-to-end validation.
