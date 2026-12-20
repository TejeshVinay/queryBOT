# SQL-first analytical tools

- Dependencies: 05.
- Existing implementation: database_tools.py, query_service.py, sql_policy.py.
- Required changes: Metadata, table profile, query validation, bounded results and lineage.
- Acceptance and test requirements: Reference-query and protected SQL verification.
- Completion evidence: Actual connector tests validate table profiling, SQLite and DuckDB read-only plan output, static SQL policy checks and structured complete/truncated result metadata. Query observations have typed output validation, execution IDs, SQL parameters and original saved evidence. SQLite and DuckDB plans use the authorized query gateway. The DuckDB plan test exposed a Windows worker stdout encoding issue, fixed by explicitly writing UTF-8. Connector regression passed 10 tests. Oracle plans remain disabled because a read-only plan facility has not been validated.
