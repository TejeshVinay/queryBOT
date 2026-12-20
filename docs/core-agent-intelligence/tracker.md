# Core agent intelligence tracker

| Phase | Status | Evidence |
| --- | --- | --- |
| 01 Assessment | Complete | Active runtime, authorization, context, memory, schema, skills and artifact paths traced; DB-GPT harness blueprint examined. |
| 02 State | Implemented | Per-action recovery, preserved artifact IDs and counters; API restart and private recovery tests. |
| 03 Memory | Implemented | Evidence discovery metadata, fresh/stale retrieval, same-owner cross-conversation reuse, catalog and grant scoping, observed changes. |
| 04 Context | Implemented | Current-turn compaction, relevance-based history, working state, active skills and diagnostic events. |
| 05 Schema | Implemented | Published glossary and observed knowledge target expansion, existing 1,500-table ranked retrieval regression. |
| 06 Tools | Implemented | SQL validation, read-only plans, table profiling, structured count metadata, output validation and execution lineage. |
| 07 Skills | Implemented | All thirteen requested skills present; existing SQL and relationship skills retained. |
| 08 Autonomy | Implemented | Bounded quick/deep budgets, duplicate and repeated failure detection, million-row observation-dependent SQL test. |
| 09 Evaluations | Validated locally | Live Chinook artist/album follow-up and revenue comparison; synthetic alerts and follow-up; baseline comparison recorded in phase 09. |
| 10 Regression | Validated locally | Full regression 211 passed, 10 skipped (123.01 seconds). Frontend production build passed and 4 frontend tests passed. |

External gates from earlier roadmap: isolated production datasource connections, authorized Oracle and AIaaS, and Docker-based Python sandbox. They do not prevent SQL-first fixture work.

The 211-pass regression includes the current-turn compaction regression, clarification state recovery, explicit tool output validation, state inspection, workspace activity metrics and improved budget handling. Final deep-path live evaluation passed in 40.34 seconds (8 SQL artifacts, 6 model decisions, 86,165 reported tokens, both reference rows correct). The subsequent targeted check of the final count-scope, termination metadata and agent changes passed all 29 tests in 24.88 seconds. The final SQLite/DuckDB connector plan and authorization regression passed 10 tests after correcting the DuckDB worker UTF-8 output protocol.

Local implementation and validation are complete for the SQL-first directive. External acceptance remains open for authorized live Oracle, live embedding quality and isolated production-source deployment. The Python sandbox remains optional and was not required for the verified SQL investigations.
