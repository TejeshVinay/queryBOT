import json

from app.agent.context import compact_observation


def test_evidence_compaction_preserves_scope_and_snapshot_labels():
    labels = {"artifact_id": "artifact", "applicability": "scope_mismatch", "freshness": "fresh",
              "observed_at": "2026-12-28T00:00:00Z", "as_of": "2026-12-28T00:00:00Z", "cache_hit": True}
    message = {"content": json.dumps({**labels, "rows": [["a" * 10000]], "analysis": {"description": "b" * 10000}})}
    compacted = json.loads(compact_observation(message, 120)["content"])
    assert all(compacted.get(key) == value for key, value in labels.items())


def test_recall_compaction_keeps_a_citable_original():
    citation = {"conversation_id": "00000000-0000-0000-0000-000000000000", "assistant_sequence": 7,
                "created_at": "2026-12-28T00:00:00Z", "label": "Original alert count"}
    message = {"content": json.dumps([{**citation, "user": "u" * 5000, "assistant": "a" * 5000}])}
    compacted = json.loads(compact_observation(message, 130)["content"])
    assert all(compacted[0].get(key) == value for key, value in citation.items())
    assert compacted[0]["user"] and compacted[0]["assistant"]
    assert compacted[0]["context_compacted"] is True
