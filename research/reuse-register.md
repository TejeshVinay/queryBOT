# Reuse register — Phase 00

**Status:** Registry opened 2026-12-12. No source code has been copied into this repository.
**Scope:** Inputs reviewed for the QueryBOT pilot (master plan §2). This register records what *may* be
reused, under what conditions, and what has not been verified.

## Rules for this register

1. A row is `adopt`/`adapt` only after its commit is pinned, its licence is read at that commit, and a
   sandbox experiment produced recorded evidence (setup command, fixture hash, observed outputs).
2. Public documentation review alone is never evidence of runtime capability. Such rows stay
   `reference` (concept only) or `blocked`.
3. Nothing is copied into `backend/` or `frontend/` without an entry here naming original path, SHA,
   modifications, licence and notice, plus the owner decision.
4. Experiments use synthetic or public data only. No enterprise data egress.
5. `NOT RUN` and `BLOCKED` are recorded distinctly from `FAIL`/`PASS`.

## Register

| Candidate | Pinned revision | Licence observed | Decision | Evidence actually gathered | Gate / condition |
|---|---|---|---|---|---|
| DB-GPT | Local HEAD `5923287d890b9e08ad26ce4ca537c77112293fb5`; individual working-tree hashes recorded | Root MIT | `adapt` for identified runtime helpers and `reference` for connector and architecture patterns | Inspected the local migration blueprint and donor files. QueryBOT adapts context estimation, progressive skill loading and streamed native tool fragments. The application uses its existing scope, connectors and PostgreSQL repositories. | Exact file hashes, adaptations and focused validation are in the [source migration map](querybot-migration-map.md). End-to-end execution of the full donor remains **NOT RUN**. |
| Databao Agent | **NOT PINNED** | Additional terms stated in `LICENSE.md` (displayed) | `reference` | Published README/pyproject describe conversational analysis, multiple providers, LangGraph + DuckDB. Not cloned. | Licence terms review required before copying anything. Oracle support and isolation **unverified**. Experiment: **BLOCKED** (licence). |
| LibreChat | **NOT PINNED** | Root MIT (displayed) | `reference` | Plan records streaming tool-call projection and the documented caution that it is not durable replay. No code integrated. | Only isolated MIT UI/event-normalisation patterns, after accessibility and SSE replay proof. No Node/Mongo backend. Experiment: **NOT RUN**. |
| Wren AI | **NOT PINNED** | Multiple licences; per-component review required | `reference` | Architecture described as MDL + context retrieval + planning/execution separation; Oracle guide states 23ai+. | Must not impose a 23ai requirement. Read per-component licence before reuse. Experiment: **NOT RUN**. |
| Vanna | **NOT PINNED**; repository archived 2026-03-29 per plan review | Root MIT (displayed) | `reference` | Workflow source described as search/save over successful tool uses. | Static review only unless a sandbox experiment is justified. Reimplement verified-example memory independently. Experiment: **NOT RUN**. |
| Microsoft Data Formulator | **NOT PINNED** | Root MIT (displayed) | `reference` | Released notes describe unified DataAgent threads/lineage; development docs describe sandbox alternatives. | OS-isolated worker only; no generated Python in R1. Experiment: **NOT RUN**. |
| LangGraph | **NOT PINNED** | Root MIT (displayed) | `reference` (deferred) | Persistence docs describe thread checkpoints and cross-thread stores. | Deferred by ADR-0001: adopt only if a measured durability/maintenance benefit appears. Never duplicate state ownership. Experiment: **NOT RUN**. |
| Oracle SQLcl / MCP | **NOT PINNED** | n/a (not a code dependency) | `reject` as an agent tool; `reference` for DBA diagnostics only | SQLcl MCP docs describe authenticated DB interaction and commands beyond SELECT. | Never expose SQLcl to the model. Production path is `python-oracledb` with a restricted read-only identity. Experiment: **NOT RUN**. |

## Experiments ledger

| ID | Candidate | Environment | Command | Expected | Observed | Verdict |
|---|---|---|---|---|---|---|
| EXP-01 | DB-GPT baseline | n/a | `NOT RUN` | import workbook → count → filter → group → ambiguous metric → export → second provider | – | NOT RUN |
| EXP-02 | Databao / Data Formulator loop comparison | n/a | `NOT RUN` | same fixture, no data egress | – | NOT RUN |
| EXP-03 | LibreChat event projection | n/a | `NOT RUN` | mock backend, result event, cancel/reconnect | – | NOT RUN |
| EXP-04 | Wren join/metric mapping | n/a | `NOT RUN` | correct join + ranking on labelled schema | – | NOT RUN |
| EXP-05 | LangGraph vs custom loop | n/a | `NOT RUN` | identical mocked tool/provider; steps, complexity, cancellation, durable state | – | NOT RUN |
| EXP-06 | SQLcl smoke test | n/a | `NOT RUN` | DBA-provisioned read-only check | – | NOT RUN |

## Licensing notes

- Rows marked MIT reflect the displayed root or package licence only. Dependency and file-specific
  terms were not audited; that audit is a prerequisite for `adopt`/`adapt`.
- Databao's additional terms are the reason its decision cannot exceed `reference` at this stage.
- Attribution for adapted DB-GPT code is in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Change log

| Date | Change |
|---|---|
| 2026-12-12 | Register opened; all candidates reviewed at public-documentation level only. |
| 2026-12-16 | Inspected local DB-GPT HEAD `5923287d890b9e08ad26ce4ca537c77112293fb5` with existing local modifications; static references below. No source copied and no DB-GPT runtime experiment performed. |
| 2026-12-17 | Recorded the selective adaptations and ported behavior in the migration map. Validated QueryBOT with native live OpenRouter tool calls, fixture SQL, durable replay and the browser workflow. |

## Initial local DB-GPT source assessment

The working tree contains pre-existing changes to all of the following files;
HEAD is not an exact identifier for their inspected contents. Capture file diffs
or hashes before any migration. The repository root MIT license requires the
copyright and permission notice; audit individual files and dependencies before
copying. These entries are references, not adoption approvals.

| Capability and source symbol | Dependency chain observed | QueryBOT target / decision | Validation |
|---|---|---|---|
| `packages/dbgpt-core/src/dbgpt/agent/expand/tool_calling_agent.py`: `NativeToolCallAction`, `ToolCallingReActAgent` | `ReActAgent`, `ParallelToolAction`, `run_tools_batch`, `ToolCallSpec`, agent messages, tool packs, parser and configuration | No runtime exists yet; trace and evaluate extracting the complete loop rather than copying a single class | Static inspection only; no code migrated |
| `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/agentic_data_api.py`: ReAct orchestration | Factory-built SQL/skill/knowledge tools, async stream queue, connector, `GptsMemory` and agent memory; also application-specific dashboard/report services | Reference orchestration boundaries; do not migrate the whole module | Static inspection only |
| `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/tools/sql_query.py`: `make_sql_query` | DB-GPT `@tool`, RDBMS connector, query artifact and SQL read-only modules, execution capture | Evaluate as a functional unit against existing QueryBOT scope/connector contracts; cannot use directly without adapting authorization | Static inspection only |
| `packages/dbgpt-ext/src/dbgpt_ext/datasource/rdbms/conn_sqlite.py`: `SQLiteConnector` | SQLAlchemy, DB-GPT RDBMS base, flow registration, parameter and i18n modules | `backend/app/sqlite_readonly.py` is an internal, unintegrated reference-based experiment; eventual connector must share the registry and enforce scope | 8 local focused tests; no claim of full connector safety |
| `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/tools/sql_read_only.py`: `read_only_sql` | sqlparse | Reference only; current SQLite authorizer is not a general SQL policy | Static inspection and SQLite tests only |
