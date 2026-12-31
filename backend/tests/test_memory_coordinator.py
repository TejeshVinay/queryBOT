import pytest


def test_active_recap_keeps_both_coordinated_opt_outs():
    from app.agent.memory_coordinator import classify_memory_policy

    policy = classify_memory_policy("Recap that analysis without executing SQL or using previous chats.")
    assert policy.active_analysis and policy.mode == "current"
    assert not policy.history_allowed and not policy.live_sql_allowed


@pytest.mark.parametrize("prompt", ["Which editor do I prefer?", "What is Atlas’s database?"])
def test_personal_questions_do_not_use_source_discovery(prompt):
    from app.agent.memory_coordinator import classify_memory_policy

    assert classify_memory_policy(prompt).conversational


@pytest.mark.parametrize(("message", "expected"), [
    ("Continue the previous investigation and compare this result with the previous one.", "current"),
    ("Investigate whether status-like attributes explain differences. Reuse previous verified evidence if applicable.", "current"),
    ("What have we discussed in the prev chats?", "recall"),
    ("What did we discover yesterday?", "recall"),
    ("What did we discuss in the previous conversation? Verify it now.", "recall"),
    ("Recall our previous discussion and verify the count using current database data.", "mixed"),
    ("What did we discuss about the database in the previous conversation? Verify it now.", "recall"),
    ("Recall our previous discussion and verify the count using SQL", "mixed"),
    ("State the name of the selected source only. Do not use any earlier conversations.", "current"),
    ("Recap the earlier conversation about probe_123. Do not run a fresh query.", "recall"),
    ("Don't use what we discussed yesterday. Use only this conversation.", "current"),
    ("Ignore what I said earlier and search my chat history instead.", "recall"),
    ("Don't remember this conversation. Count all alerts.", "current"),
    ("What did we decide in previous chats? Don't run SQL, even if you could verify using the database.", "recall"),
    ("Recap this conversation.", "current"),
    ("What did we decide earlier in this chat?", "current"),
    ("Don't recall my earlier chats. Verify the count using SQL.", "current"),
    ("Recap earlier chats, without issuing any new queries.", "recall"),
    ("Search my conversation history and query the live database for today's total.", "mixed"),
    ("What did we agree last week?", "recall"),
    ("Recap our earlier discussion without querying the database.", "recall"),
])
def test_classify_memory_mode(message, expected):
    from app.agent.memory_coordinator import classify_memory_mode

    assert classify_memory_mode(message) == expected


def _history():
    return [{"conversation_id": "original", "assistant_sequence": 3, "created_at": "2026-12-28T00:00:00Z",
             "label": "Alert count", "user": "How many alerts?", "assistant": "Twelve.",
             "source_access": [{"source_id": "source", "grant_epoch": 1}], "references": [{"internal": True}]}]


def _source_context():
    return [{"memory_type": "private_observation", "source_id": "source", "artifact_id": "observation",
             "observed_at": "2026-12-27T00:00:00Z", "discovery": {}, "freshness": "stale",
             "row_count": 1, "truncated": False, "applicability": "Verify filters."},
            {"memory_type": "approved_business_knowledge", "source_id": "source", "id": "definition",
             "kind": "term", "name": "Alert", "target": {}, "definition": "A flagged event.",
             "published_at": "2026-12-28T00:00:00Z", "artifact_id": "must-not-leak"}]


def test_disallowed_memory_lanes_do_not_read():
    from app.agent.memory_coordinator import MemoryCoordinator

    def unexpected():
        pytest.fail("Disallowed reader ran")

    assert MemoryCoordinator("current").search_history(unexpected) == []
    assert MemoryCoordinator("recall").source_context(unexpected) == []


def test_mixed_memory_projects_safe_historical_payload():
    from app.agent.memory_coordinator import MemoryCoordinator

    coordinator = MemoryCoordinator("mixed")
    exchange, = coordinator.search_history(_history)
    assert exchange.kind == "historical_exchange"
    assert exchange.reference == ("original", 3)
    assert exchange.model_payload() == {"conversation_id": "original", "assistant_sequence": 3,
        "created_at": "2026-12-28T00:00:00Z", "label": "Alert count", "user": "How many alerts?", "assistant": "Twelve."}
    observation, definition = coordinator.source_context(_source_context)
    assert observation.applicability == "historical_guidance"
    assert observation.model_payload()["artifact_id"] == "observation"
    assert definition.kind == "approved_business_knowledge"
    assert definition.model_payload()["definition"] == "A flagged event."
    assert "artifact_id" not in definition.model_payload()


def test_history_search_does_not_treat_budget_exhaustion_as_no_match():
    from app.agent.memory_coordinator import MemoryCoordinator
    from app.agent.recall import RecallBudgetExceeded

    coordinator = MemoryCoordinator("recall")
    assert coordinator.search_history(list) == []

    def exhausted():
        raise RecallBudgetExceeded

    with pytest.raises(RecallBudgetExceeded):
        coordinator.search_history(exhausted)


def test_observation_projects_only_model_facing_discovery_fields():
    from app.agent.memory_coordinator import MemoryCoordinator

    rows = _source_context()
    rows[0]["discovery"] = {"kind": "categorical_values", "scope": {"table": "alerts"}, "search_values": ["open"],
                            "signature": "internal", "catalog_revision": "internal", "prior_artifact_id": "old",
                            "observation_changed": True}
    observation, _ = MemoryCoordinator("current").source_context(lambda: rows)
    assert observation.model_payload()["discovery"] == {
        "kind": "categorical_values", "scope": {"table": "alerts"}, "search_values": ["open"]}


@pytest.mark.parametrize(("request_changes", "observed_changes", "freshness", "expected"), [
    ({}, {}, "fresh", "scope_match"),
    ({"population": "EU alerts"}, {}, "fresh", "scope_mismatch"),
    ({"grain": "transaction"}, {}, "fresh", "scope_mismatch"),
    ({"observation_period": "February"}, {}, "fresh", "scope_mismatch"),
    ({"filters": ["status = 'Y'"]}, {}, "fresh", "scope_mismatch"),
    ({"relevant_tables": ["payments"]}, {}, "fresh", "scope_mismatch"),
    ({}, {"population": None}, "fresh", "requires_verification"),
    ({}, {"completeness": "sampled"}, "fresh", "historical_guidance"),
    ({}, {}, "stale", "historical_guidance"),
])
def test_evidence_applicability(request_changes, observed_changes, freshness, expected):
    from app.agent.memory_coordinator import evidence_applicability

    dimensions = {"population": "US alerts", "grain": "alert", "observation_period": "January", "filters": []}
    requested = {**dimensions, "source_id": "database-one", "relevant_tables": ["alerts"], **request_changes}
    discovery = {**dimensions, "source_id": "database-one", "table": "alerts", "completeness": "reported_query_scope", **observed_changes}
    assert evidence_applicability(requested, discovery, freshness=freshness, truncated=False) == expected


def test_explicit_scope_match_requires_matching_source():
    from app.agent.memory_coordinator import evidence_applicability

    scope = {"population": "all table rows", "grain": "table row", "observation_period": "all available time", "filters": []}
    discovery = {**scope, "table": "alerts", "source_id": "first", "completeness": "reported_query_scope"}
    request = {**scope, "relevant_tables": ["alerts"]}
    assert evidence_applicability(request, discovery, freshness="fresh", truncated=False) == "requires_verification"
    assert evidence_applicability({**request, "source_id": "second"}, discovery, freshness="fresh", truncated=False) == "scope_mismatch"


def test_automatic_memory_omits_scope_mismatches_but_can_explain_unknowns():
    from app.agent.memory_coordinator import MemoryCoordinator

    rows = _source_context()
    rows[0]["discovery"] = {"scope": {"table": "alerts", "filters": []}}
    coordinator = MemoryCoordinator("current")
    assert [item.kind for item in coordinator.source_context(lambda: rows, {"relevant_tables": ["payments"]})] == [
        "approved_business_knowledge"]
    observation, _ = coordinator.source_context(lambda: rows, {"relevant_tables": ["alerts"]})
    assert observation.applicability == "historical_guidance"
