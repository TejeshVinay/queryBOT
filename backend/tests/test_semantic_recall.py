"""Fixed lexical evaluation. Code under test sees only the query, not the answer key."""
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter

import pytest
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.agent.memory_coordinator import classify_memory_policy
from app.agent.recall import RecallArguments, search_exchanges
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from tests.test_recall_service import _chat, _pair


# Category, past user text, full follow-up, fixed candidate query. The final
# two cases deliberately lack a useful lexical anchor; don't guess their topic.
CASES = [
    ('synonym', 'Finance flagged repeated payments to suppliers.', 'Did we discuss duplicate remittances?', 'duplicate remittances'),
    ('synonym', 'The warehouse measured late deliveries.', 'Recall our discussion about delayed shipments.', 'delayed shipments'),
    ('synonym', 'The onboarding walkthrough was cancelled.', 'Recall the cancelled onboarding walkthrough.', 'cancelled onboarding walkthrough'),
    ('paraphrase', 'Support measured how long tickets wait before resolution.', 'Recall the time until tickets are resolved.', 'tickets resolution time'),
    ('business', 'The scorecard measures customer churn.', 'Recall our discussion about customer attrition.', 'customer attrition'),
    ('business', 'The audit measured unpaid supplier invoices.', 'Recall the overdue vendor bills.', 'unpaid vendor invoices'),
    ('business', 'Finance tracked operating expenses by region.', 'Recall our previous discussion about operating costs.', 'operating costs'),
    ('business', 'Finance monitored net revenue by market.', 'Recall the sales after deductions.', 'sales after deductions'),
    ('technical', 'The job used keyset pagination for the export.', 'Recall the cursor-based pagination decision.', 'cursor pagination'),
    ('technical', 'We ran database failover drills in staging.', 'Recall the database failover drills.', 'database failover drills'),
    ('technical', 'A race condition affected the queue consumer.', 'Recall the concurrency bug in the queue consumer.', 'race condition queue consumer'),
    ('technical', 'The data pipeline backfills missed partitions.', 'Recall the historical partition reprocessing.', 'historical partition reprocessing'),
    ('acronym', 'The agreement includes a service level agreement for support.', 'Recall the support SLA.', 'support SLA'),
    ('acronym', 'We recorded mean time to recovery for the incident.', 'Recall the incident MTTR.', 'incident MTTR'),
    ('acronym', 'The dashboard includes quarterly recurring revenue.', 'Recall the QRR dashboard.', 'quarterly recurring revenue dashboard'),
    ('abbreviation', 'The team migrated the service to Kubernetes.', 'Recall the service migration to K8s.', 'service K8s'),
    ('indirect', 'We chose the Emerald label for the morning dashboard.', 'What did we decide about the morning dashboard?', 'morning dashboard'),
    ('indirect', 'We named the consolidated report Glacier.', 'What did we name the consolidated report?', 'consolidated report'),
    ('ambiguous', 'The offsite moved to September.', 'What did we decide about that?', 'that'),
    ('ambiguous', 'The cold storage policy moved to quarterly review.', 'Remind me what came out of it.', 'outcome'),
]
# Cases 0, 1, 4, 5, 6, 8, 12, 13, 15 exercise bounded domain aliases.
ALIAS_TARGETS = {0, 1, 4, 5, 6, 8, 12, 13, 15}


def test_semantic_recall_evaluation(migrated_settings, seed):
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a, auth_kind=AuthKind.FIXTURE,
                         roles=frozenset({Role.OWNER}))
    with Session(get_engine(migrated_settings)) as session:
        print('pgvector available:', bool(session.scalar(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'"))))
        current = _chat(session, scope)
        expected = []
        for index, (_, source_text, _, _) in enumerate(CASES):
            chat = _chat(session, scope)
            _pair(session, chat, 4, source_text, f'Confirmed. The recorded decision code is MARKER-{index:02d}.', [])
            expected.append(str(chat))
        controls = [_chat(session, scope, owner=seed.bob), _chat(session, scope, workspace=seed.workspace_b),
                    _chat(session, scope)]
        for chat, access in zip(controls, ([], [], [{'source_id': str(seed.source_revoked), 'grant_epoch': 1}])):
            _pair(session, chat, 8, 'Finance flagged duplicate remittances and repeated payments to suppliers.', 'Private marker.', access)
        rows = []
        for index, (category, _, prompt, query) in enumerate(CASES):
            timings = []
            for _ in range(5):
                start = perf_counter()
                candidates = search_exchanges(session, scope, current, RecallArguments(query=query))
                timings.append((perf_counter() - start) * 1000)
            ids = [item['conversation_id'] for item in candidates]
            assert not set(ids) & set(map(str, controls))
            rows.append(dict(case=index + 1, category=category, prompt=prompt, query=query,
                route=classify_memory_policy(prompt).mode, rank=ids.index(expected[index]) + 1 if expected[index] in ids else None,
                candidate_count=len(ids), warm_samples_ms=timings[1:]))
    output = os.environ.get('QB_SEMANTIC_EVAL_OUTPUT')
    if output:
        Path(output).write_text(json.dumps(rows, indent=2), encoding='utf-8')
    print(f'lexical: {sum(row["rank"] is not None for row in rows)}/20 hit@5; warm median {median(t for row in rows for t in row["warm_samples_ms"]):.2f} ms')
    assert all(rows[index]['rank'] == 1 for index in ALIAS_TARGETS)
    assert rows[17]['route'] == 'recall'
    assert rows[18]['route'] == rows[19]['route'] == 'current'


@pytest.mark.asyncio
async def test_live_semantic_recall_trace(migrated_settings, seed, monkeypatch):
    """Optional paid run. Capture real queries, authorized candidates and fitted model inputs."""
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from app.agent import recall
    from app.agent.gateway import OpenRouterGateway
    from app.main import create_app
    from app.settings import Settings
    from tests.support import fixture_token
    from app.persistence.models import Membership, User, Workspace

    output = os.environ.get('QB_SEMANTIC_LIVE_OUTPUT')
    if not output:
        pytest.skip('opt-in real model evaluation')
    concurrency = int(os.environ.get('QB_SEMANTIC_LIVE_CONCURRENCY', '4'))
    assert concurrency in (1, 4)
    prefetch = os.environ.get('QB_SEMANTIC_LIVE_PREFETCH', '0') == '1'
    heldout = os.environ.get('QB_SEMANTIC_LIVE_SPLIT') == 'heldout'
    cases = CASES if not heldout else [
        ('business', 'The renewal analysis counted unsubscribed accounts as customer churn.',
         'Recall what we said about customer attrition in the renewal analysis.', 'customer attrition renewal analysis'),
        ('technical', 'We discussed a race condition between the settlement worker threads.',
         'Recall the concurrency bug in the settlement worker.', 'concurrency bug settlement worker'),
        ('business', 'The audit sampled supplier invoices in the education division.',
         'Did we discuss vendor bills in the education division?', 'vendor bills education division'),
        ('acronym', 'The support contract defined a service level agreement for outages.',
         'Recall the SLA for contract outages.', 'sla contract outages'),
    ]
    corpus = cases if not heldout else [*cases, *CASES]
    config = Settings()
    assert config.openrouter_api_key and config.openrouter_model
    settings = migrated_settings.model_copy(update={'openrouter_api_key': config.openrouter_api_key,
        'openrouter_model': config.openrouter_model, 'openrouter_temperature': config.openrouter_temperature,
        'openrouter_streaming': config.openrouter_streaming, 'recall_prefetch_enabled': prefetch})
    searches, seen, expected, chats, credentials = {}, {}, [], [], []
    with Session(get_engine(settings)) as session:
        for index in range(len(cases)):
            subject = f'semantic-eval-{index}'
            user = User(issuer='fixture', subject=subject)
            workspace = Workspace(name=subject)
            session.add_all([user, workspace])
            session.flush()
            scope = RequestScope(user_id=user.id, workspace_id=workspace.id, auth_kind=AuthKind.FIXTURE,
                                 roles=frozenset({Role.OWNER}))
            session.add(Membership(workspace_id=workspace.id, user_id=user.id, role='owner'))
            session.flush()
            credentials.append({'Authorization': f'Bearer {fixture_token(subject)}', 'X-Workspace-Id': str(workspace.id)})
            for candidate, (_, body, _, _) in enumerate(corpus):
                original = _chat(session, scope)
                _pair(session, original, 4, body, f'The recorded decision code is MARKER-{candidate:02d}.', [])
                if candidate == index:
                    expected.append(str(original))
            chats.append(_chat(session, scope))
        session.commit()
    original_search = recall.search_exchanges

    def capture(session, scope, current_id, args, **kwargs):
        record = {'query': args.query, 'mode': args.mode, 'candidate_ids': []}
        searches.setdefault(str(current_id), []).append(record)
        started = perf_counter()
        try:
            hits = original_search(session, scope, current_id, args, **kwargs)
        finally:
            record['retrieval_ms'] = (perf_counter() - started) * 1000
        record['candidate_ids'] = [item['conversation_id'] for item in hits]
        return hits

    class ObservedGateway(OpenRouterGateway):
        def complete_with_budget(self, messages, tools, **kwargs):
            prompt = next(message['content'] for message in reversed(messages) if message['role'] == 'user')
            record = {'evidence': '\n'.join(message['content'] for message in messages
                                            if message['role'] in {'tool', 'system'}),
                      'offered_tools': len(tools), 'provider_error': None}
            seen.setdefault(prompt, []).append(record)
            started = perf_counter()
            try:
                response = super().complete_with_budget(messages, tools, **kwargs)
                record['requested_tools'] = [call.name for call in response.tool_calls]
                return response
            except Exception as exc:
                record['provider_error'] = getattr(exc, 'code', type(exc).__name__)
                raise
            finally:
                record['model_ms'] = (perf_counter() - started) * 1000

    monkeypatch.setattr(recall, 'search_exchanges', capture)
    monkeypatch.setattr('app.routes.conversations.OpenRouterGateway', ObservedGateway)
    limit = asyncio.Semaphore(concurrency)
    rows = []
    def save():
        Path(output).write_text(json.dumps({'model': config.openrouter_model, 'temperature': config.openrouter_temperature,
            'streaming': config.openrouter_streaming, 'effort': 'quick', 'concurrency': concurrency, 'prefetch': prefetch,
            'split': 'heldout' if heldout else 'fixed', 'completed': len(rows),
            'cases': sorted(rows, key=lambda row: row['case'])}, indent=2), encoding='utf-8')
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url='http://test') as client:
        async def run(index):
            category, _, prompt, _ = cases[index]
            async with limit:
                start = perf_counter()
                response = await client.post(f'/api/conversations/{chats[index]}/turns/stream', headers=credentials[index],
                                             json={'message': prompt, 'effort': 'quick'})
            frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
            terminal = frames[-1] if frames else {}
            result = terminal.get('result', {})
            trace = searches.get(str(chats[index]), [])
            marker = f'MARKER-{index:02d}'
            model = seen.get(prompt, [])
            refs = result.get('historical_references', [])
            answer = result.get('content')
            row = dict(case=index + 1, category=category, prompt=prompt, status=response.status_code,
                        turn_ms=(perf_counter() - start) * 1000, expected_id=expected[index], searches=trace,
                        candidate_found=any(expected[index] in entry['candidate_ids'] for entry in trace),
                        in_model_context=any(marker in attempt['evidence'] for attempt in model),
                        model_calls=len(model), model_attempts=[{k: v for k, v in item.items() if k != 'evidence'} for item in model],
                        tool_calls=[event['name'] for event in frames if event['type'] == 'tool_started'],
                        embedding_ms=0, answer=answer, references=refs,
                        correct_marker=bool(answer and marker in answer),
                        correct_citation=any(ref['conversation_id'] == expected[index] for ref in refs),
                        error=terminal.get('code') if frames else response.json().get('error'),
                        harness_error=response.status_code != 200 or not frames)
            rows.append(row)
            save()
        await asyncio.gather(*(run(index) for index in range(len(cases))))
    assert not any(row['harness_error'] for row in rows)


def test_disposable_hybrid_probe(migrated_settings, seed):
    """Opt-in experiment only; no product migrations, writes or embeddings."""
    from app.agent.embeddings import OpenRouterEmbeddings
    from app.settings import Settings

    model = os.environ.get('QB_SEMANTIC_PROBE_MODEL')
    output = os.environ.get('QB_SEMANTIC_PROBE_OUTPUT')
    if not model or not output:
        pytest.skip('opt-in synthetic embedding experiment')
    cfg = Settings()
    assert cfg.openrouter_api_key
    provider = OpenRouterEmbeddings(cfg.openrouter_api_key.get_secret_value(), model)
    started = perf_counter()
    document_vectors = provider.embed([case[1] for case in CASES], timeout=30)
    batch_ms = (perf_counter() - started) * 1000
    query_vectors, embed_times = [], []
    for _, _, _, query in CASES:
        started = perf_counter()
        query_vectors.extend(provider.embed([query], timeout=30))
        embed_times.append((perf_counter() - started) * 1000)
    lexical = json.loads(Path('../semantic-recall-lexical.json').read_text(encoding='utf-8'))
    rows = []
    with Session(get_engine(migrated_settings)) as session:
        session.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
        session.execute(text('CREATE TEMP TABLE semantic_probe (case_id integer, embedding vector)'))
        session.execute(text('INSERT INTO semantic_probe VALUES (:id, CAST(:v AS vector))'),
                        [{'id': i, 'v': json.dumps(vector)} for i, vector in enumerate(document_vectors)])
        for index, vector in enumerate(query_vectors):
            started = perf_counter()
            ranks = list(session.scalars(text('SELECT case_id FROM semantic_probe ORDER BY embedding <=> CAST(:v AS vector), case_id LIMIT 5'),
                                         {'v': json.dumps(vector)}))
            score = {item: 1 / (60 + rank) for rank, item in enumerate(ranks, 1)}
            if lexical[index]['rank']:
                # All fixed queries that hit have exactly one lexical candidate.
                assert lexical[index]['candidate_count'] == 1
                score[index] = score.get(index, 0) + 1 / (60 + lexical[index]['rank'])
            fused = sorted(score, key=score.get, reverse=True)[:5]
            rows.append({'case': index + 1, 'vector_rank': ranks.index(index) + 1 if index in ranks else None,
                         'rrf_rank': fused.index(index) + 1 if index in fused else None,
                         'vector_ms': (perf_counter() - started) * 1000, 'query_embedding_ms': embed_times[index]})
    Path(output).write_text(json.dumps({'model': model, 'dimension': len(document_vectors[0]),
        'document_batch_ms': batch_ms, 'cases': rows}, indent=2), encoding='utf-8')
