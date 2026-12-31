# Supervisor workflow implementation and acceptance

30–31 December 2026 · Local isolated fixtures · See [original audit](business_requirements_audit.md) for the starting state.

## Delivery status

The primary path uses the existing agent, PostgreSQL investigation state, source permissions, grouping engine and workbench. A real model discovered repeat alerts in Chrome, proposed a rule, and a separate supervisor approved the version. The dated execution returned the expected IDs. The acceptance suite also exercises a returned version, revalidation, a second approval and continuity. See the run record below for the exact scope verified.

## Transaction failure and correction

The original synchronous chat run returned a successful discover_patterns tool event and then hung at propose_grouping_rule. In the disposable PostgreSQL database, pg_blocking_pids showed the waiting transaction blocked on the session that owned the turn. The wait was transactionid, with SELECT … FOR UPDATE OF sources in the waiting session. The blocking session was idle in transaction. Cancelling the waiting query stopped the probe. A bounded diagnostic rerun produced a tool failure after four seconds. The saved SQL could be independently replayed.

The turn transaction in routes/conversations.py encompassed model calls, tool actions and final publication. The query tool flushed QueryArtifact in a nested savepoint. The source/workspace foreign key takes a PostgreSQL key-share lock. Releasing the savepoint retains that lock in the parent transaction. The preview used a separate session and requested an exclusive source-row lock in grouping._verify_source. The outer turn could not commit until the preview returned. Streaming used the same worker lifecycle.

The checkpoint now carries provisional rows between actions. After the private checkpoint writer commits, the turn rolls back its speculative transaction. The runtime restores scoped evidence for use in subsequent tools and the model context, then releases the transaction before provider I/O. A staged analytical worker receives the checked input after releasing its transaction. The final publication locks authorized sources in stable order, restores and rechecks evidence, appends the exchange and completes the run atomically. Failed turns leave only the private recovery checkpoint. Preview retains the source check with a deadline-bound lock wait.

The new supervisor regression exercises JSON and streaming turns, checks exact discovery rows, and acquires a competing source lock with NOWAIT while the model is paused. Existing recovery tests verify that interrupted evidence remains private and a retry reuses the original artifact without repeating the SQL.

## Operational execution

POST /api/grouping-rules/{id}/runs accepts the existing parameters and optional start and end. Use ISO timestamps with a UTC offset at whole-second precision. The interface labels its date inputs UTC. The service normalizes both bounds to UTC and applies start ≤ event time < end. Both bounds are required together and reversed or equal bounds fail validation. Omitting both runs the full eligible population.

The draft can map timestamp_column. An older unmapped rule can supply it in the run request. The catalog and column policy govern that selection. The approved mapping takes precedence and conflicting overrides fail. SQLite uses bound julianday comparisons on parseable text, DuckDB uses bound TIMESTAMPTZ comparisons. Missing timestamps fall outside a dated run. The predicate is applied before the SQL population count and membership computation. FixedWindow still partitions eligible rows into buckets independently. Empty executions have zero groups and null coverage unless a configured coverage floor rejects the run.

GroupingRun.original retains the rule version, resolved range, SQL, binds, input digest and original memberships. The workbench displays the range, version, eligible and grouped counts, unmatched alerts and member pages. Batch executions use the same bounds, a shared record identity and timestamp mapping, and the latest approved version for each key. Reusing a batch ID with changed parameters, selections or range is rejected. Overlaps remain visible for review.

Five-alert acceptance data uses UTC midnights on November 1–5, accounts A,A,A,B,B, severity HIGH and amounts 50,100,150,200,250. With a minimum of two, the full population yields [1,2,3] and [4,5]. November 2 inclusive through November 5 exclusive yields [2,3] and unmatched 4. The browser and API checks compare identifiers individually.

## Review and evidence

Migration 0034_rule_review adds a JSON evidence snapshot and revision_requested state. Apply the repository's normal Alembic upgrade to the target PostgreSQL database before using the new application code. The audit and acceptance runs used disposable migrated databases.

A proposal carries its investigation ID and supporting query IDs. Saving a draft verifies author, workspace, source, conversation, artifact lifetime and current grants. The snapshot contains the business request, rationale, method, SQL and parameters, bounded result rows, source information and investigation references. Validation adds sample group and unmatched alerts, population counts, coverage, limitations and input and membership digests. The reviewer reads the shared snapshot under source authorization. The original private conversation and artifacts retain their owner restrictions.

Submission seals the version, specification, evidence and validation with a SHA-256 digest. Reviewer comments are appended to the submission history. The decision checks the digest and requires an authorized person distinct from the creator and submitter. Approve, reject and request_revision are available through the existing decision route. The original boolean decision request remains supported. A returned rule cannot run. The workbench starts a linked revision with a new draft version. That version requires validation, submission and a new decision. Execution rechecks the approved digest when present.

Reviews shows submitted rules and their history alongside run reviews. Grouping Rules remains the place to edit, validate, submit and run. The agent can consult approved validation records through inspect_rule_review without opening the analytical database.

## Acceptance record

The opt-in browser test is backend/tests/test_live_supervisor.py. It builds the actual frontend into a temporary directory, serves it with FastAPI on a loopback port, uses separate Chrome contexts for the two fixture identities and sends only synthetic data to the configured model. It records provider outputs, tool calls, turn timings, query results, review records and executions. The test uses the authenticated event replay endpoint to capture terminal streaming results. The regular backend suite uses scripted responses for regression coverage.

Run from backend with the project's Python environment, pytest, Playwright and Chrome installed. Set QB_RUN_LIVE_SUPERVISOR=1 and optionally QB_LIVE_TRACE to a new output path. Run python -m pytest tests/test_live_supervisor.py. The test uses the configured OpenRouter model. The trace contains synthetic business data and fixture identifiers.

**Live Chrome acceptance passed** with the configured google/gemini-4-hydrogen model. The local trace (`business_workflow_live_4.json`, not committed) includes the prompts, provider outputs, tool calls, SQL, stored rows, review records, version decisions and run results. Earlier attempts recorded browser-test issues with the streamed response reader, hidden DOM elements and waiting for the list to load. The successful run took 161.76 seconds including fixture setup, build, browser interactions and teardown.

| Scenario | Observed result |
| --- | --- |
| Discovery | 46.531 seconds. The model inspected the schema, profiled and checked the data, and used exact pattern discovery and SQL. Account A had three high alerts, account B two. |
| Proposal and independent review | 52.031 seconds for the proposal turn. The model proposed grouping repeated high alerts by account, minimum two. The owner saved and validated the draft. A separate account inspected the evidence and approved version 1. The browser displayed IDs 2 and 3 together and 4 unmatched for the selected period. |
| Revision | The reviewer returned THRESHOLD-REVIEW v1 with minimum four. The author created v2 with minimum two, revalidated and resubmitted. The reviewer approved v2. The execution returned IDs 2 and 3 together and 4 unmatched. |
| Continuity | Same-chat lookup took 33.438 seconds and used saved review information. A new chat took 7.625 seconds and returned two historical references. Neither turn executed fresh analytical SQL. |

The semantic-entry integration test exercises the same review contract for a rule backed by a published lookup. Alice submits, Bob approves, records `[1,2]` group under `Reviewed`, and record `3` is unmatched. The test still verifies that a column-policy change invalidates term retrieval and the verified join path.

The full backend regression (`uv run --locked pytest -o addopts= -q --tb=short --show-capture=no` from `backend`) reported **343 passed, 14 skipped, 1 warning**. The warning is the Starlette TestClient deprecation for its `httpx` integration. This run does not replace opt-in browser, model, or Oracle acceptance.

## Excel continuation

- Workbook rows can provide an explicit comparison and threshold, or numeric membership points with a cutoff. Membership points accept JSON pairs such as `[[50,0],[150,1]]`; degrees are linearly interpolated, and a value exactly at the cutoff qualifies. A missing or conflicting structured mapping cannot produce a workbook preview or a submitted rule. The agent is directed to clarify instead of treating a guessed threshold as a proposal.
- `Expected Alert Groups` accepts a JSON array of groups, for example `[[2,3],[4,5]]`. Use numbers for integer IDs and quoted text for text IDs. Both member and group ordering are immaterial; group partitions are not. An equal group count and equal set of alert IDs no longer hide a regrouping. Preview and validation compare the complete membership and show bounded missing/extra groups. Submission still requires a rationale for a mismatch or prose-only expected outcome.
- The five-alert API acceptance covers an explicit amount cutoff, an incomplete threshold blocked at preview/submission, and a numeric fuzzy rule that scores alert 2 at 0.5 and alert 3 at 1.0. After independent approval both executable fixture rules produce `[2,3]` and `[4,5]` for the full range, and `[2,3]` with alert 4 unmatched in the dated range. These tests do not establish unattended interpretation of office workbook wording.
- The real-model Excel regression (`QB_RUN_LIVE_GROUPING=1`) passed for both guided synthetic cases. An exact rule grouped `[1,2,3]`, and a numeric fuzzy rule grouped `[2,3]` with degrees 0.5 and 1.0 after independent approval. This evidence covers the API with guided prompts. Workbook authoring in Chrome and unattended interpretation remain unverified.

## Office portability

The rule specification maps the source table, schema, record ID, grouping keys, numeric attributes and event timestamp. Set QB_WORKBOOK_HEADER_ALIASES to a JSON object mapping office headings to supported field keys, for example `{"Reference":"grouping_id","Instructions":"natural_language_grouping_rule"}`. Original XLSX safety checks still apply. The approved output_fields mapping controls the column names on GET /api/grouping-runs/{id}/output. This endpoint returns the reviewed membership, unmatched records, range and version through existing source authorization.

The grouping SQL adapter uses catalog-checked projections and typed binds for SQLite, DuckDB and opt-in Oracle fixtures. Oracle uses native column types, bound TO_TIMESTAMP_TZ comparisons and the existing read-only connector. The simulated-driver test verified the schema, numeric predicate, date binds, transaction mode, exact membership and cleanup. Live Oracle credentials were unavailable and the least-privilege integration test skipped. The registry still requires a configured local fixture, query_enabled for Oracle and schema allowlists. Oracle and DuckDB column-policy restrictions remain in force. An authorized office database, the actual workbook contract and a verified deployment configuration are still required.

## Analytical delivery

The analysis loop reserves actions for the requested calculation. It limits optional tools after schema discovery and prioritizes result queries over preliminary checks. When the main result is missing, the turn publishes a partial response with the available evidence. For grouped counts, an explicitly requested overall distinct count is a separate completion condition. The group table remains the primary result even if a scalar runs later.

The model receives a bounded sample and statistics over stored rows. The application retains the complete saved table, presents the main result first and generates ranked rows directly from query data. The coverage checks use requested output shape, named measures and returned columns. They do not prove every business assumption in an arbitrary query. The tests cover missing measures, terminal timeouts, diagnostics, incorrect arithmetic, rankings and a missing denominator. No tool or context limits were raised.

The original four conversation traces were unavailable from the local application database. The opt-in backend/tests/test_live_answer_coverage.py run uses representative prompts and independent SQL against the read-only AdventureWorks snapshot. Supplier risk in this comparison is defined as average product lead time. Cohorts use first-order month and next-month activity. Historical margin uses matched order-date standard costs. These definitions are recorded with the results rather than inferred from the original conversations.

**Final live analysis run — 4 passed in 87.35 seconds.** The traces contain the prompts, independent reference SQL, model answers, tool events, generated SQL, artifacts and timings. Run with QB_RUN_LIVE_ANALYSIS=1 and QB_ANALYSIS_TRACE_DIR set to a dedicated output directory. The earlier runs exposed two additional cases. An overall row was counted twice in a grouped sum, and a later scalar could displace the main table. The final code separates flagged totals and prioritizes the detailed table.

| Case | Result | Tool calls | Elapsed |
| --- | --- | --- | --- |
| Shipping | 40 groups, zero late orders. 23,205 memberships less 14,244 distinct orders gives 8,961 extra memberships. | 2 of 24 in Deep mode | 18.047 s |
| Suppliers | All ten supplier names appeared in order in the answer. A separate regression checks a saved 12-row table and a model answer containing only ranks 9–12. | 3 of 8 | 30.890 s |
| Cohorts | 12 cohort rows. The retention and revenue calculations matched independent SQL for each month. | 2 of 8 | 18.453 s |
| Margin | Matched revenue 43,643,666.88, gross profit 4,201,879.66, margin 9.63% and 45 unmatched lines. | 2 of 8 | 10.578 s |

The latest targeted backend selection reported 91 passed and one live Oracle skip. It included the agent, conversation APIs, workbook acceptance, supervisor review, grouping, Oracle fixture tests and answer coverage. The frontend TypeScript check and all ten frontend tests passed. An earlier broader 120-test selection also passed with one live Oracle skip. The browser acceptance was recorded before the later analytical-delivery changes. Office readiness remains conditional on live Oracle and actual workbook qualification.
