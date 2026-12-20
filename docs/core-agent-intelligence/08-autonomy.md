# Adaptive investigation flow

- Dependencies: 07.
- Existing implementation: runtime.py, conversations.py.
- Required changes: Adaptive bounded budgets; observation-dependent SQL; duplicate and failure controls.
- Acceptance and test requirements: Deterministic branching with independent SQL reference.
- Completion evidence: Quick/deep policy, bounded token/decision/tool/execution limits, duplicate and repeated error detection, and final synthesis are integrated. `test_adaptive_analysis_of_million_row_population` verifies an observation-dependent follow-up over 1,000,000 SQLite rows against independent SQL with at most two materialized rows per execution. Live Chinook and alert investigations provide additional analytical evidence.
