# Durable state and recovery

- Dependencies: 01.
- Existing implementation: run_store.py, InvestigationRun, runtime.py, checkpoint.py, conversations.py.
- Required changes: Persist private operation checkpoints; restore evidence, counters and working state after interruption; preserve transaction atomicity.
- Acceptance and test requirements: Restart after successful query and failed model call; no duplicate SQL; verify authorization and expiry.
- Completion evidence: `test_recovery_reuses_sql_and_discoveries_across_conversations` verified one actual SQLite execution across provider interruption and application recreation, original artifact ID restoration, private uncommitted evidence, cross-conversation lookup, owner isolation and stale discovery handling. `test_completed_action_checkpoint_recovers_partial_batch_and_skips_duplicates` exercises interruption in a multi-call batch. The latest targeted suite passed 43 tests. Additional clarification and state API checks are included in the final regression.
