# QueryBOT agent and memory implementation

This guide describes the local implementation and how to verify it. PostgreSQL is the application store; analytical connectors query separate read-only sources. There is no separate vector database for conversation memory. Historical recall and catalog search are separate features.

## From Chat to a saved answer

1. [Chat](frontend/src/App.tsx) creates a conversation if needed and sends the question, selected source and analysis effort to `POST /api/conversations/{id}/turns/stream`.
2. The [conversation routes](backend/app/routes/conversations.py) check conversation and source access, classify the turn's memory policy, and admit a scoped investigation with time and tool budgets. A saved transcript is not sent wholesale to the model: the backend selects relevant, permitted context.
3. The [agent runtime](backend/app/agent/runtime.py) calls the model gateway and dispatches typed tools. [Database tools](backend/app/agent/database_tools.py) search the catalog, inspect approved definitions, run scoped SQL, or inspect saved evidence. The [query service](backend/app/connectors/query_service.py), not the model, applies the connector's read-only rules, permissions, deadlines and output caps. The stored result may be larger than the preview sent to the model.
4. The runtime preserves eligible work in a private [checkpoint](backend/app/agent/checkpoint.py) so a retry can reuse work; provisional artifacts do not become public during provider calls. At publication the backend rechecks dependencies and commits the answer and evidence. The UI streams progress and loads saved artifacts separately. Use **Evidence → SQL** for the saved statement instead of relying on a model quotation.
5. A supported analytical request can return **partial** if the main result is missing. [Deterministic coverage checks](backend/app/agent/answer_coverage.py) look at the shape of results, while Quality mode uses a [second call to the configured model](backend/app/agent/semantic_review.py) to review an answer. Neither establishes that the SQL satisfies every business requirement.

## What memory means here

| Lane | Source of truth | How it is used |
| --- | --- | --- |
| Same-chat continuity | Original messages, investigation state, and authorized artifacts | Continue the active question or follow a reference to an earlier exchange in this chat. The context fitter retains the current objective, shrinking older tool observations to references when needed. |
| Previous chats | Original user/assistant pairs in PostgreSQL | Bounded, scoped search by topic, exact identifiers, dates or recency. Cite the original conversation and answer sequence. This is past evidence, not a new measurement. |
| Explicit facts | `MemoryFact` ledger scoped to the owner and workspace, optionally also to a conversation | `remember`, `update` and `forget` maintain active values and supersession without rewriting the original transcript. Relevant facts are selected by key and scope, including project name. |
| Analytical reuse | Private query/analysis artifacts and published source business knowledge | Prior observations carry provenance, freshness and scope (population, grain, period and filters). An observation is guidance or requires verification if it cannot support the current scope. Publication of a business definition is a separate authorized action. |

[Memory routing](backend/app/agent/memory_coordinator.py) combines user settings, conversation settings and supported turn instructions. A turn can stay on the current task, recall without live SQL, or combine authorized recall with a separately requested live check. Previous chats, personal memory and persistent writes are controlled independently. Temporary chat is API-only and has no persistent transcript or memory retrieval. Disabling memory writes on a saved chat does not delete its existing transcript.

[Historical recall](backend/app/agent/recall.py) searches matched message pairs rather than treating generated summaries as facts. It verifies ownership, membership, inherited citations and live source grants before returning excerpts. Deleted originals or revoked grants invalidate dependent recall. A search that ran out of time is not equivalent to a clean no-match. Early recall prefetch is disabled by default; ordinary recall remains available.

[The facts ledger](backend/app/agent/memory_facts.py) links saved values to originating messages when available. Corrections supersede old values; forget removes a fact from active memory rather than erasing the historical message. A revision check prevents a stale turn from overwriting a newer correction. Supported chat commands are deliberately bounded; test the documented phrases rather than assuming every paraphrase is a write command.

## Verify it with automated tests

From the repository root, run this in PowerShell. The tests use migrated PostgreSQL fixtures; the default fixture starts an embedded server unless `QB_TEST_DATABASE_URL` is set. Use a disposable PostgreSQL environment if overriding the default. This selection uses deterministic assertions and scripted model replies, not a paid live-model run.

```powershell
cd backend
uv sync --locked
uv run --locked pytest -o addopts= -q tests/test_conversation_memory.py tests/test_memory_coordinator.py tests/test_recall_service.py tests/test_memory_compaction.py tests/test_memory_context_budget.py tests/test_reusable_knowledge.py tests/test_conversations_api.py
```

| Test file | Scenario and expected result |
| --- | --- |
| `test_conversation_memory.py` | Remember that Atlas uses FastAPI/PostgreSQL and Orion uses TypeScript/MongoDB; update Atlas to MySQL. A new chat gets the current Atlas value, not Orion's or the superseded value. Forget Neovim: it is no longer injected. A race cannot overwrite a newer correction; temporary chat creates no saved conversation. |
| `test_memory_coordinator.py` | Opt-outs disable the corresponding memory lanes. A known scope mismatch is not passed back as reusable evidence. Unknown or stale applicability is not presented as verification. |
| `test_recall_service.py` | Exact identifiers, topic and date filters find the original exchange. Deleted originals, revoked grants and corrupt citation lineage are excluded. Bounds and excerpts are checked. |
| `test_memory_compaction.py`, `test_memory_context_budget.py` | Compacting older evidence retains citation and scope labels. Large optional memory does not displace the current question. |
| `test_reusable_knowledge.py` | A top-values sample does not become an exhaustive definition. Join validation retains the observed cardinality. |
| `test_conversations_api.py` | Historical-only turns do not run source SQL just because a source is selected. A timeout does not become a clean no-match. Failed turns do not expose provisional evidence; recovery can reuse a saved query artifact. |

The test selection above reported **96 passed** on this implementation. This is automated regression evidence, not a live browser acceptance result.

For the full local backend regression, run `uv run --locked pytest -o addopts= -q --tb=short --show-capture=no` from `backend`. Opt-in live tests are a separate gate. The [AdventureWorks benchmark](evaluations/adventureworks/README.md) tests query outputs, not memory correctness or all aspects of answer quality.

## Manual browser acceptance

Follow [local setup](README.md#quick-start-local-development) with a configured model and synthetic data. Use a fresh workspace or unique test markers. Keep the original question, observed answer and evidence reference for each case. Do not use sensitive production facts in live prompts.

| Case | Steps | Expected result |
| --- | --- | --- |
| Save, correct, isolate | In one chat send `Remember that my project Atlas uses FastAPI and PostgreSQL.` Then send `Remember that Orion uses TypeScript and MongoDB.` Then send `We have migrated Atlas from PostgreSQL to MySQL. Update your memory.` In a new chat ask `What database does Atlas currently use?` | **MySQL**; no MongoDB or old PostgreSQL claim. The original Atlas message still says PostgreSQL. |
| Forget | Send `Remember that my preferred editor is Neovim.` Then send `Forget my editor preference.` Ask for the saved editor preference in a new chat. | No active editor preference and no inference of Neovim from the old save command. |
| Same-chat evidence | In a source chat, run a concrete aggregate. Ask `Recap that analysis without executing SQL.` | The result agrees with the saved artifact and no source SQL runs in the follow-up. The exact original statement is available under **Evidence → SQL**. |
| Previous-chat citation and opt-out | Ask a source question in Chat A using a unique marker in the prompt. In Chat B ask `Recap the previous conversation about <marker>. Do not run a fresh query.` Repeat with **Reference previous chats** disabled. | With history enabled, the answer cites the original exchange and runs no source SQL. With history disabled, there is no cross-chat citation or reuse. |

For temporary chat, use the API test in `test_conversation_memory.py`: save an editor preference, call `POST /api/conversations/temporary/turns`, and verify that the stored editor is absent from model context and the conversation list has not changed.

The automated tests establish the expected storage, routing and permission behavior. Repeat the manual cases with the configured model before claiming live answer consistency. In particular, one successful recall does not establish sustained tail latency or accuracy on unseen questions.
