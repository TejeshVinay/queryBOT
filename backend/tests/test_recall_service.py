from datetime import datetime, timezone
from math import ceil
from statistics import median
from time import perf_counter
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import Conversation, ConversationMessage, Membership, Source


@pytest.fixture
def history(migrated_settings, seed):
    with Session(get_engine(migrated_settings)) as session:
        yield session, seed, RequestScope(
            user_id=seed.alice, workspace_id=seed.workspace_a,
            auth_kind=AuthKind.FIXTURE, roles=frozenset({Role.OWNER}),
        )


def _chat(session, scope, *, owner=None, workspace=None):
    key = uuid4()
    session.add(Conversation(id=key, user_id=owner or scope.user_id,
                             workspace_id=workspace or scope.workspace_id, title="Unsafe stored title"))
    session.flush()
    return key


def _pair(session, key, day, user, assistant, access, *, sequence=1):
    timestamp = datetime(2026, 11, day, 12, tzinfo=timezone.utc)
    question = ConversationMessage(conversation_id=key, sequence=sequence - 1, role="user",
                                   content=user, created_at=timestamp)
    answer = ConversationMessage(conversation_id=key, sequence=sequence, role="assistant",
                                 content=assistant, source_access=access, created_at=timestamp)
    session.add_all([question, answer])
    session.commit()


def _ref(key, sequence=1):
    return {"kind": "recall_exchange", "conversation_id": str(key), "assistant_sequence": sequence}


def test_context_qualified_recall_aliases_preserve_anchor(history):
    from app.agent.recall import RecallArguments, search_exchanges

    session, _, scope = history
    current = _chat(session, scope)
    expected, distractor = _chat(session, scope), _chat(session, scope)
    _pair(session, expected, 4, 'The queue consumer suffered a race condition.', 'We serialized the queue consumer.', [])
    _pair(session, distractor, 8, 'The authentication worker suffered a race condition.', 'We serialized authentication.', [])
    hits = search_exchanges(session, scope, current, RecallArguments(query='concurrency bug queue consumer'))
    assert [hit['conversation_id'] for hit in hits] == [str(expected)]


def test_recent_scopes_ranks_and_filters_entire_pairs(history):
    from app.agent.recall import RecallArguments, search_exchanges

    session, seed, scope = history
    older_created = _chat(session, scope)
    newer_created = _chat(session, scope)
    current = _chat(session, scope)
    _pair(session, older_created, 13, "Visible question", "Visible answer", [])
    _pair(session, older_created, 28, "Revoked question", "Secret", [
        {"source_id": str(seed.source_revoked), "grant_epoch": 1},
    ], sequence=3)
    _pair(session, newer_created, 11, "Other question", "Other answer", [])
    _pair(session, newer_created, 27, "Legacy question", "Secret", None, sequence=3)
    _pair(session, current, 26, "Current question", "Secret", [])
    _pair(session, _chat(session, scope, owner=seed.bob), 25, "Other owner", "Secret", [])
    _pair(session, _chat(session, scope, workspace=seed.workspace_b), 24, "Other workspace", "Secret", [])
    session.add_all([
        ConversationMessage(conversation_id=newer_created, sequence=4, role="tool", content="Hidden tool"),
        ConversationMessage(conversation_id=newer_created, sequence=5, role="user", content="Pending user"),
    ])
    session.commit()

    rows = search_exchanges(session, scope, current, RecallArguments(query="  "))
    assert [(item["conversation_id"], item["assistant_sequence"], item["user"]) for item in rows] == [
        (str(older_created), 1, "Visible question"), (str(newer_created), 1, "Other question"),
    ]
    assert all(row["label"] != "Unsafe stored title" for row in rows)
    assert not search_exchanges(session, scope, current, RecallArguments(query="revoked question"))
    assert not search_exchanges(session, scope, current, RecallArguments(query="hidden tool"))


def test_exact_identifiers_fts_dates_and_no_match(history):
    from app.agent.recall import RecallArguments, search_exchanges

    session, _, scope = history
    older = _chat(session, scope)
    newer = _chat(session, scope)
    _pair(session, older, 5, "Did archived orders inflate totals?", 'Yes: "billing"."orders_archive".', [])
    _pair(session, newer, 6, "Another topic", "billing.orders_archive_v2; billing orders_archive", [])
    _pair(session, newer, 7, "A separate catalog", '"sandbox"."billing"."orders_archive"', [], sequence=3)

    def query(value, **kwargs):
        return search_exchanges(session, scope, uuid4(), RecallArguments(query=value, **kwargs))

    assert [row["conversation_id"] for row in query("BILLING.ORDERS_ARCHIVE")] == [str(older)]
    assert [row["conversation_id"] for row in query("archiving order totals")] == [str(older)]
    assert not query("billing.orders_missing")
    assert not query("billing.orders_archive warranty")
    assert not query("billing.orders_archive", date_from="2026-11-06")
    assert query("billing.orders_archive", date_from="2026-11-05", date_to="2026-11-05")


def test_reference_recursion_rechecks_live_grant_and_deleted_original(history):
    from app.agent.recall import RecallArguments, references_visible, search_exchanges

    session, seed, scope = history
    original = _chat(session, scope)
    derived = _chat(session, scope)
    _pair(session, original, 3, "Initial", "Finding", [{"source_id": str(seed.source_active), "grant_epoch": 1}])
    _pair(session, derived, 4, "Followup", "Historical finding", [_ref(original)])
    assert references_visible(session, scope, [_ref(derived)])
    assert not references_visible(session, scope, [_ref(derived, 0)])
    assert not references_visible(session, scope, [{**_ref(derived), "assistant_sequence": True}])
    result = search_exchanges(session, scope, original, RecallArguments())[0]
    assert result["references"] == [_ref(derived), _ref(original)]
    assert result["source_access"] == [{"source_id": str(seed.source_active), "grant_epoch": 1}]

    session.execute(update(Source).where(Source.id == seed.source_active).values(grant_epoch=2))
    session.commit()
    assert not references_visible(session, scope, [_ref(derived)])
    session.execute(update(Source).where(Source.id == seed.source_active).values(grant_epoch=1))
    session.commit()
    assert references_visible(session, scope, [_ref(derived)])
    session.execute(delete(ConversationMessage).where(ConversationMessage.conversation_id == original,
                                                     ConversationMessage.sequence == 0))
    session.commit()
    assert not references_visible(session, scope, [_ref(derived)])
    session.execute(delete(Conversation).where(Conversation.id == original))
    session.commit()
    assert not references_visible(session, scope, [_ref(derived)])
    assert not search_exchanges(session, scope, uuid4(), RecallArguments(query="historical finding"))


def test_cycle_corrupt_provenance_and_stale_membership_fail_closed(history):
    from app.agent.recall import RecallArguments, references_visible, search_exchanges

    session, seed, scope = history
    cycle = _chat(session, scope)
    corrupt = _chat(session, scope)
    _pair(session, cycle, 1, "Cycle question", "Cycle answer", [_ref(cycle)])
    _pair(session, corrupt, 2, "Corrupt question", "Corrupt answer", [
        {"source_id": str(seed.source_active), "grant_epoch": True},
    ])
    assert not references_visible(session, scope, _ref(cycle))
    assert not references_visible(session, scope, _ref(corrupt))
    assert not search_exchanges(session, scope, uuid4(), RecallArguments())
    assert references_visible(session, scope, [])
    session.execute(delete(Membership).where(Membership.user_id == scope.user_id,
                                              Membership.workspace_id == scope.workspace_id))
    session.commit()
    assert not references_visible(session, scope, [])


def test_limits_are_validated_and_match_is_in_bounded_excerpt(history):
    from app.agent.recall import RecallArguments, search_exchanges

    session, _, scope = history
    key = _chat(session, scope)
    prefix = "🐻" * 4_000
    _pair(session, key, 1, prefix, prefix + " archived_findings proved the old total wrong", [])
    _pair(session, key, 2, "Later", "archived_findings did not change", [], sequence=3)
    rows = search_exchanges(session, scope, uuid4(), RecallArguments(
        query="archived_findings", limit=1, exchanges_per_conversation=2,
    ))
    assert [row["assistant_sequence"] for row in rows] == [3, 1]
    assert "archived_findings" in rows[1]["assistant"]
    assert len(rows[1]["user"].encode()) + len(rows[1]["assistant"].encode()) < 4_000
    with pytest.raises(ValidationError):
        RecallArguments(limit=6)
    with pytest.raises(ValidationError):
        RecallArguments(date_from="2026-11-06", date_to="2026-11-05")


def test_ranked_search_skips_batches_of_inaccessible_exact_hits(history):
    from app.agent.recall import RecallArguments, search_exchanges

    session, seed, scope = history
    target = _chat(session, scope)
    _pair(session, target, 1, "Counted posted alerts", "historical.alert_archive had three duplicates", [])
    inactive = _chat(session, scope)
    distractor = _chat(session, scope)
    for i in range(500):
        for key, answer, access in (
            (inactive, "historical.alert_archive", [{"source_id": str(seed.source_inactive), "grant_epoch": 1}]),
            (distractor, "Another finding about totals", []),
        ):
            session.add_all([
                ConversationMessage(conversation_id=key, sequence=2*i, role="user", content="Review alert totals"),
                ConversationMessage(conversation_id=key, sequence=2*i + 1, role="assistant", content=answer,
                                     source_access=access),
            ])
    session.commit()

    args = RecallArguments(query="historical.alert_archive")
    for _ in range(2):
        assert [result["conversation_id"] for result in search_exchanges(session, scope, uuid4(), args)] == [str(target)]


def test_recall_evaluation_report(history):
    from app.agent.recall import RecallArguments, search_exchanges

    session, seed, scope = history
    archive = _chat(session, scope)
    duplicates = _chat(session, scope)
    current = _chat(session, scope)
    conflict = _chat(session, scope)
    private = _chat(session, scope, owner=seed.bob)
    _pair(session, archive, 4, "Did archived orders inflate totals?", "billing.orders_archive changed the totals.", [])
    _pair(session, duplicates, 5, "Which repeated payments were counted?", "Payment duplicates were reported on November 5.", [])
    _pair(session, archive, 6, "What was the reversal count?", "The reversal count was twenty.", [], sequence=3)
    _pair(session, conflict, 7, "What was the reversal count?", "The reversal count was ten.", [])
    _pair(session, private, 7, "Which ledger?", "private_ops.hidden_ledger was discussed.", [])
    for index in range(400):
        session.add_all([
            ConversationMessage(conversation_id=duplicates, sequence=2 * index + 2, role="user", content="Discuss weekly queue volumes"),
            ConversationMessage(conversation_id=duplicates, sequence=2 * index + 3, role="assistant", content="Weekly volumes increased", source_access=[]),
        ])
    session.commit()
    _pair(session, duplicates, 8, "Which repeated payments were counted?",
          "Payment duplicates were reported on November 5.", [], sequence=803)
    cases = [
        ("exact_identifier", RecallArguments(query="billing.orders_archive"), {str(archive)}),
        ("inflection", RecallArguments(query="archiving order totals"), {str(archive)}),
        ("synonym_paraphrase", RecallArguments(query="duplicate remittances"), {str(duplicates)}),
        ("date_range", RecallArguments(query="repeated payment", date_from="2026-11-05", date_to="2026-11-05"), {str(duplicates)}),
        ("conflicting_statements", RecallArguments(query="reversal count"), {str(archive), str(conflict)}),
        ("long_history", RecallArguments(query="weekly queue volumes"), {str(duplicates)}),
        ("wrong_owner", RecallArguments(query="private_ops.hidden_ledger"), set()),
        ("no_match", RecallArguments(query="unexpected_severe_temperature"), set()),
    ]
    samples = []
    ranks = {}
    empty_passes = set()
    for repeat in range(6):
        for category, args, expected in cases:
            start = perf_counter()
            results = search_exchanges(session, scope, current, args)
            samples.append((perf_counter() - start) * 1000)
            if category == "date_range":
                assert [(row["conversation_id"], row["assistant_sequence"]) for row in results] == [(str(duplicates), 1)]
            if expected:
                rank = next((i for i, row in enumerate(results, 1) if row["conversation_id"] in expected), 0)
                if category == "conflicting_statements":
                    assert expected <= {row["conversation_id"] for row in results}
                    assert {row["assistant"] for row in results} == {
                        "The reversal count was ten.", "The reversal count was twenty."}
                if repeat == 0:
                    ranks[category] = rank
            else:
                assert results == []
                empty_passes.add(category)
    warm = sorted(samples[len(cases):])
    print(f"recall_evaluation: {len(cases)} cases, warm n={len(warm)}, p50={median(warm):.2f}ms, "
          f"p95={warm[ceil(.95 * len(warm)) - 1]:.2f}ms, hit@5={sum(bool(r) for r in ranks.values()) / len(ranks):.3f}, "
          f"MRR={sum(1 / r for r in ranks.values() if r) / len(ranks):.3f}, "
          f"ranks={ranks}, expected_empty={sorted(empty_passes)}")
    for category in ("exact_identifier", "inflection", "date_range", "long_history"):
        assert ranks[category] == 1
