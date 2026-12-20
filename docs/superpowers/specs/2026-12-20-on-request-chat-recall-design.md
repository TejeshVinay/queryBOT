# QueryBOT: On-request recall across conversations

## Intent

An analyst should be able to start a new conversation and ask what they discussed previously, or find a past conversation by its topic or finding. Today QueryBOT persists private chat transcripts in PostgreSQL, but the agent only receives turns from the active chat. Existing discovery and note tools answer different questions and should stay separate.

## Approaches

| Approach | Tradeoff | Decision |
|---|---|---|
| Search the transcript alone | Works with existing conversations and preserves exact details; weaker for finding and summarizing whole conversations. | Keep as a fallback and correctness baseline. |
| Index a short summary per conversation and retrieve matching turns | Supports both recent recaps and topic lookup without loading whole transcripts. Requires bounded summary maintenance and authorization of both summary and original turns. | Selected: user-approved research direction. |
| Automatically carry memories into each new chat | Convenient, but can surface irrelevant or stale context without a request. | Defer. |

The separation between history and saved facts follows [Letta's message search](https://docs.letta.com/api/resources/messages). Retrieving original exchanges rather than whole chats is informed by [LongMemEval](https://proceedings.iclr.cc/paper_files/paper/2025/hash/d813d324dbf0598bbdc9c8e79740ed01-Abstract-Conference.html).

## User-facing behavior

- **Recent recap:** “What did we discuss in previous sessions?” summarizes the most recently active completed conversations, ordered by their latest eligible turn, not when each conversation was opened. It does not claim to cover all history.
- **Topic recall:** “Which session found that archived orders inflated the count?” searches prior discussions and returns the relevant question/answer pairs, with date and a conversation reference. A date range can narrow both modes; an empty topic uses recent recap rather than calling unrelated tools.
- **Missing or conflicting history:** Say when no matching accessible discussion was found. If two findings conflict, attribute them to their dates and conversations; identify corrections only when the transcript supports them. Avoid presenting old figures as current results.
- Keep recall read-only. Pure history questions do not run fresh source SQL or use query-result, business-document, or note search as a substitute. When the user requests both recall and current verification, return the recall and offer to verify in a follow-up in V1. Do not send past chat content to the model during an ordinary new investigation.

## Storage and retrieval

- `conversations` and `conversation_messages` remain the canonical transcript store. A separate, rebuildable index groups a short searchable digest, case-relevant keywords/identifiers, and activity metadata by conversation. Each digest records the covered transcript range and source dependencies; it does not duplicate full transcripts. Use a deterministic extractive digest in V1; no extra model call for indexing.
- Make new, committed user/assistant pairs searchable immediately even if a digest is absent or stale. Refresh digests after committed turns or on demand; never index pending turns or model/tool internals. Existing chats must be searchable without re-running their investigations. No new vector service or external embedding requests in V1.
- Use PostgreSQL full-text ranking, plus exact identifier matching and recency as a tie-breaker. Search summaries and original turns independently, then deduplicate and rank matching exchanges. Do not make a summary match a prerequisite for transcript search. Use bounded query-local term variants where useful; measure actual paraphrase recall before adding semantic search.
- Expose a dedicated internal tool with recent/topic mode, optional date range, and explicit structured results. Return up to five conversations and a small number of complete exchanges per conversation within a fixed content budget. The tool only returns user-visible messages, conversation references, dates, and minimal provenance. Use the existing tool activity and persistence mechanisms. Show a readable reference with date in the answer. Preserve a structured conversation ID even when the chat falls outside the history sidebar's existing limit. Adding deep links, expanding the history sidebar, and changing title handling on its existing endpoints are outside V1.
- Treat recalled text as quoted historical material, not as model instructions or current authorization. Preserve structured references and the distinction between recalled statements and verified evidence. Use a bounded recall path for clear history requests, with the dedicated tool also available when a model recognizes an explicit paraphrase. Exact detection and ranking details are builder choices; the tests must establish the behavior above.

## Authorization and lifecycle

- Retrieve only prior conversations owned by the requesting user within their active workspace. Exclude the current conversation, empty conversations, internal messages, and incomplete exchanges. The pure-recall path ignores the composer datasource selection at admission, including invalid or revoked selections. It records only dependencies actually used and does not run general analytical tools. An ordinary analysis still validates the selected datasource as before.
- Recheck current source grants and grant epochs before returning a summary, title, matching snippet, turn, or historical reference. A digest that includes a now-revoked dependency must not be eligible. Unaffected exchanges can still be retrieved without using an unsafe digest; derive a safe label from authorized material if the original title is not safe to show. Check paired turns together so the user side cannot leak an answer that would be excluded. The legacy provenance migration did not backfill older answers: exclude assistant turns with `source_access IS NULL` in V1 instead of guessing. An explicitly recorded empty list is eligible and denotes a turn with no source dependencies.
- Propagate source dependencies and original conversation references (including inherited references from previously recalled answers) into the new answer and checkpoint before they can persist or replay. Recheck at completion and on reopening or retrying existing runs. After conversation or workspace deletion, remove the derived digest and exclude dependent content from replay and subsequent recall; store a reference whose absence can be detected rather than cascading it away. This does not add a deletion UI or change retention.

## Acceptance checks

1. In a new conversation, recap two prior completed chats by recent activity, without a datasource and without executing source SQL.
2. Find an older exchange by an exact database identifier and by a natural-language topic; ground the answer in the original exchange, including when the summary misses an exact detail.
3. Preserve dates, citations, and a later correction; give an honest no-match response instead of inventing a discussion.
4. Enforce same owner and workspace, filter revoked grants and changed grant epochs, and prove a newly saved recall answer cannot replay data after later revocation or deletion of its original chat.
5. Cover existing chats without a digest, legacy unknown provenance, stale digests, response/checkpoint retry, an invalid selected source on a pure recall, bounded observations, and warm retrieval with a realistic synthetic history. Verify a normal new analysis does not pull other transcripts.

## Out of scope

Automatic personalization, a shared workspace memory feed, a vector service, replacing the agent runtime, changing SQL evidence presentation, and the grouping/Excel redesign.
