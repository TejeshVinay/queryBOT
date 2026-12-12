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
| DB-GPT | **NOT PINNED** | Root MIT (displayed) | `reference` | Master plan §2 summarises published agent/data-source docs (profile, memory, planning, action; Oracle and Excel chat described separately). Not cloned; no connector inspected. | Pin a SHA and inspect the Oracle connector and grants path before any helper is considered. No full fork. Experiment: **NOT RUN**. |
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
- No external code exists in this repository, so there is nothing to notice or attribute yet.

## Change log

| Date | Change |
|---|---|
| 2026-12-12 | Register opened; all candidates reviewed at public-documentation level only. |
