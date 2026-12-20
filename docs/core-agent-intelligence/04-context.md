# Token-aware context and history

- Dependencies: 03.
- Existing implementation: context.py, runtime.py, conversations.py.
- Required changes: Compact current tool batches; include working state, active skills and relevant memory. Record context diagnostics.
- Acceptance and test requirements: Preserve objective, IDs and tool protocol; bounded context for long runs.
- Completion evidence: Runtime compaction preserves complete tool-call/reply groups and compact evidence references. Context includes relevant older interaction pairs, analytical state, active skills and fresh discovery metadata. Existing context budget tests and the new current-investigation compaction test cover the behavior. Diagnostic events contain aggregate token estimates by category and evidence counts.
