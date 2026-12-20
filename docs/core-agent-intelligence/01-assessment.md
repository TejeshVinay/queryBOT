# Trace existing runtime and DB-GPT reuse

- Dependencies: None.
- Existing implementation: runtime.py, gateway.py, database_tools.py, run_store.py, context.py, catalog.py, semantic.py, query_service.py; DB-GPT migration harness blueprint.
- Required changes: Preserve runtime; identify missing durable operation state, cross-conversation discoveries, active skills and context compaction.
- Acceptance and test requirements: Gap matrix and provenance; no parallel runtime.
- Completion evidence: Reviewed active paths. Existing scoped SQL gateway, published glossary, catalog ranking, streaming, cancellation and artifacts retained. DB-GPT layered compaction and progressive skill concepts inform improvements; existing migration map and license notices retained.

## Capability gap matrix

| Active implementation at assessment | Maturity | Required increment |
| --- | --- | --- |
| `AgentRuntime` and `OpenRouterGateway` | Working, fixed limits | Adaptive budgets, repeated action control, structured working state and progressive tool use. |
| `InvestigationRun` and `InvestigationEvent` | Objective retry, streaming, cancellation | Private operation checkpoints and restoration of original evidence IDs/counters. |
| Conversation and result repositories | Private persisted history, conversation-scoped evidence | Relevance-ranked older turns and explicit fresh discovery access across conversations. |
| `fit_context()` | Whole-round dropping and recent evidence fallback | Current-turn compaction, active skills and working state, token diagnostics. |
| `database_tools()` | Schema, profiles, joins, SQL, patterns, sequences, sandbox | Table profiling, SQL policy check, query plans, cross-conversation discovery and explicit result count semantics. |
| `catalog.py` and `semantic.py` | Ranked table and column retrieval, published glossary, optional embeddings | Combine physical retrieval with glossary and observed discovery targets. |
| `skills.py` and bundled skills | Progressive Markdown loading, five skills | Cover all thirteen requested analytical domains and preserve loaded instructions. |
| `execute_scoped_query()` | Central authorization, read-only SQL and caps | Preserve enforcement for new analytical tools; opt-in plan support only for dialects with read-only plans. |
| Query artifacts and business knowledge | Durable query records, published entries, notes | Derive verification metadata from trusted tools, source/catalog scoping, freshness and deduplication. |

## Orchestration decision

Retain the existing runtime and PostgreSQL investigation transaction. The donor blueprint describes layered compaction and checkpoint concepts, but migrating a second execution framework would duplicate admission, cancellation, evidence authorization and atomic answer persistence. Existing DB-GPT-derived token estimation and bundled skill parsing are reused in their native QueryBOT modules. The new recovery snapshots and discovery lifecycle are implemented against QueryBOT's current repositories.
