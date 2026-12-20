# QueryBOT source migration map

Initial assessment, 2026-12-15. This is not a complete dependency audit. DB-GPT
HEAD is `5923287d890b9e08ad26ce4ca537c77112293fb5`; its working tree has
extensive pre-existing modifications, including the source files below.
Reassess exact file content, file-specific terms,
dependencies and attribution before any copy. The root license is MIT and
requires retaining its copyright and permission notice.

On 2026-12-16 the following inspected working-tree files were hashed for
provenance (the donor tree is dirty; these hashes are not asserted to match HEAD):

| Donor file | SHA-256 | QueryBOT use |
|---|---|---|
| `packages/dbgpt-core/src/dbgpt/agent/expand/tool_calling_agent.py` | `ecb97c4bace746e2d58d7a3fc8f12b05061af378ae633264cc98d816804a54ff` | Reference for native tool-call/observation flow; independent bounded implementation |
| `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/dashboard/sql_security.py` | `a26f9a885aa765a5400c261393c611870569f1518ecb3c3aca6db1592dd48ef3` | Reference for fail-closed SQL validation; independent SQLGlot implementation |
| `packages/dbgpt-ext/src/dbgpt_ext/datasource/rdbms/conn_sqlite.py` | `ce4ecd5b391f8e56bcf79ceb349427fc11f91a3473831e6c65417b3e00aff81b` | Reference for SQLite metadata; independent read-only implementation |
| `packages/dbgpt-core/src/dbgpt/agent/core/context/budget.py` | `5ee2b5462a1799319401ed9ac837a60544c404c94ec02c0f6069a7bfaa0c224c` | Adapted the fallback token estimator in `backend/app/agent/context.py`. QueryBOT counts its own message dictionaries and compacts complete rounds without importing the donor tokenizer. |
| `packages/dbgpt-core/src/dbgpt/agent/claude_skill/__init__.py` | `202e2c639159aa1678265b982669eacab2e504dd73cc8c84a9743b3b0922ec5f` | Adapted the YAML frontmatter and directory registry in `backend/app/agent/skills.py`. QueryBOT bounds text reads and exposes bundled Markdown references. It excludes global registry state, templates, dependency execution and host scripts. |
| `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/tools/evidence_catalog.py` | `d322f877bc963b8ff6e3d202c2d5c03f2be5f462ed0e87f59714928992955d05` | Reference for conversation-scoped artifact lookup. Retained QueryBOT PostgreSQL and added shared owner, conversation, source epoch and expiry checks. |
| `web/utils/react-sse-parser.ts` | `6cfcd7ddf4d9038b7245be4c968092420ca7f069ce7a118802206fd2be2a32e1` | Reference for tool start and terminal events. QueryBOT reads its own JSON frames with a streaming decoder. Donor UI message and question-session dependencies were excluded. |
| `packages/dbgpt-ext/src/dbgpt_ext/datasource/rdbms/conn_oracle.py` | `03af33cccb4d2716a9034e747bb0cb5c343d325002373eb943490a27a2f7eb70` | Reference for Oracle dictionary discovery. Added parameterized constraint discovery, discovered-object restrictions, and opt-in fixture query execution to the native connector. Mock driver checks pass. Live privileges and connectivity remain open. |
| `packages/dbgpt-core/src/dbgpt/model/proxy/llms/chatgpt.py` | `72a41cfb4c1fb0cdfa74c3c89ad46d693a9929ab1a82ecd0c690625df55aff17` | Adapted `merge_streaming_tool_calls` to accumulate validated tool fragments by index in QueryBOT's bounded HTTPX SSE reader. Excluded the donor model framework. |
| `packages/dbgpt-ext/src/dbgpt_ext/rag/summary/rdbms_db_summary.py` | `fdb251edc9907364d576a11a19c0bc5635018464c5dc0c397baba8a6be9f9e2e` | Inspected DB-GPT summary and column partitioning. QueryBOT replaces table-gated retrieval with independently searchable PostgreSQL documents for every table and column. |
| `packages/dbgpt-serve/src/dbgpt_serve/semantic/models.py` | `9cb2b16d70dbcdacfdbeea2a783be6369b5a46663a57748136dec65583abc1b5` | Adapted the entry vocabulary, target, synonym, provenance and publication fields to QueryBOT's grant-scoped persistence. |
| `packages/dbgpt-serve/src/dbgpt_serve/semantic/reader.py` | `8c0c1a6a0717ec070b782c3409671fd8292ec04a5a5d85d5806fdde8a9177fbe` | Reference for published-only retrieval. QueryBOT joins live source grants and applies the current policy epoch. |
| `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/uploaded_dataset.py` | `0abc7c99a318d92cab77cbc9bf1a61f9777478514951fb1c112bc9c031c36048` | Reference for workbook traversal. Added bounded literal-only configuration parsing and a dedicated analytical upload path with isolated parsing, owner grants, and app-authored DuckDB files. |
| `packages/dbgpt-serve/src/dbgpt_serve/semantic/join_discovery.py` | `9bd04c6bce377fb3532ef2a70eb74b3f80d759391ff9dc9fd2039f87e3df09af` | Reference for relationship discovery. QueryBOT uses declared composite keys and independently checks cardinality and fan-out in bounded queries. |
| `packages/dbgpt-sandbox/src/dbgpt_sandbox/sandbox/execution_layer/docker_runtime.py` | `2a534dbd79c0dd064a6ae331ab46ab49fb8a3be2bbeb060e6e4fb2f658dafcfd` | Reference for Docker resource controls. The one-shot adapter passes bounded JSON over standard input and records input and output lineage. Real-container acceptance remains open. |

MIT attribution for the adapted code is in `THIRD_PARTY_NOTICES.md`.

## Core agent intelligence follow-up

- Reviewed the sibling DB-GPT agent harness migration blueprint (`migration-blueprint/03-agent-harness-blueprint.md`) against QueryBOT's active native runtime. Retained the existing runtime and PostgreSQL investigation orchestration, with operation checkpoints, bounded analytical state, discovery memory and context compaction. Existing DB-GPT-derived context estimation and skill registry code remain covered by the attribution above; no additional donor packages were imported.

## Initial state (historical)

| Capability | Inspected DB-GPT source / symbol | Dependencies observed | QueryBOT equivalent / target | Strategy and modifications | Validation / status |
|---|---|---|---|---|---|
| SQLite connectivity | `packages/dbgpt-ext/src/dbgpt_ext/datasource/rdbms/conn_sqlite.py`, `SQLiteConnector` | SQLAlchemy, DB-GPT RDBMS base, flow registration, parameter and i18n modules | `backend/app/sqlite_readonly.py`, `SQLiteReadOnly` | Reference-based internal read-only preview; do not expose without authorization and workload controls | 8 focused SQLite tests passed; not integrated |
| Agent tool calling | `packages/dbgpt-core/src/dbgpt/agent/expand/tool_calling_agent.py`, `ToolCallingReActAgent` | ReActAgent, agent messages, resources, parser, tool actions, configuration, error handling | No existing runtime found under `backend/app` | Evaluate full dependency chain before choosing adaptation or reference-based implementation | Static inspection only; not implemented |
| SQL validation | `packages/dbgpt-app/src/dbgpt_app/openapi/api_v1/tools/sql_read_only.py`, `read_only_sql` | sqlparse | SQLite authorizer in `backend/app/sqlite_readonly.py`; no general SQL policy yet | Reference only: SQLite defense is not a cross-dialect SQL validator | Focused SQLite denial tests; general validation not implemented |

No claim is made about runtime behavior of DB-GPT or other candidates. See
`research/reuse-register.md` for the existing migration gates.
