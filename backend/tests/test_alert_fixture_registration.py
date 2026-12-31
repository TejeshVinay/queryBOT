import json
import time
from datetime import datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.agent.database_tools import PatternArguments, PatternPeriod, ProfileArguments, SequenceArguments, database_tools
from app.connectors.base import QueryRequest
from app.connectors.query_service import execute_scoped_query
from app.connectors.registry import ConnectorRegistry
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.grouping import DraftRule, FixedWindow, ReviewPolicy, configure_review, create_rule, decide_rule, run_rule, submit_rule, validate_rule
from scripts.register_alerts_fixture import FIXTURES, register


@pytest.mark.parametrize("input_format", ["csv", "xlsx"])
def test_registered_alert_fixture_matches_independent_november_ids(migrated_settings, seed, tmp_path, input_format):
    settings = migrated_settings.model_copy(update={"data_root": str(tmp_path / "data"),
                                                     "source_config_path": str(tmp_path / "sources.yaml")})
    source_id = register(settings, seed.workspace_a, seed.alice, input_format)
    expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    with Session(get_engine(settings)) as session:
        registry = ConnectorRegistry(settings)
        request = QueryRequest(uuid4(), 'SELECT "Alert ID" FROM alerts WHERE "Alert Time" >= CAST($start AS TIMESTAMPTZ) '
            'AND "Alert Time" < CAST($end AS TIMESTAMPTZ) ORDER BY "Alert ID"',
            {"start": "2026-11-01T00:00:00+05:30", "end": "2026-12-01T00:00:00+05:30"},
            time.monotonic() + 15, 20, 1000)
        result = execute_scoped_query(registry, scope, session, source_id, request, expected_grant_epoch=1)
        assert [row[0] for row in result.rows] == expected["november_ids"]
        request = QueryRequest(uuid4(), """SELECT coalesce(a.display_name, 'Unknown') AS app, count(*)
            FROM alerts r LEFT JOIN applications a ON r.Application = a.app_code
            WHERE r."Alert Time" >= CAST($start AS TIMESTAMPTZ) AND r."Alert Time" < CAST($end AS TIMESTAMPTZ)
            GROUP BY app ORDER BY app""", request.binds, time.monotonic() + 15, 20, 1000)
        result = execute_scoped_query(registry, scope, session, source_id, request, expected_grant_epoch=1)
        assert dict(result.rows) == expected["november_by_app"]
        if input_format == "xlsx":
            request = QueryRequest(uuid4(), """SELECT count(e."Event ID"), count(DISTINCT e."Alert ID"), count(DISTINCT r."Alert ID")
                FROM alerts r LEFT JOIN alert_events e ON e."Alert ID" = r."Alert ID"
                WHERE r."Alert Time" >= CAST($start AS TIMESTAMPTZ) AND r."Alert Time" < CAST($end AS TIMESTAMPTZ)""",
                request.binds, time.monotonic() + 15, 20, 1000)
            result = execute_scoped_query(registry, scope, session, source_id, request, expected_grant_epoch=1)
            assert list(result.rows[0]) == [expected["row_counts"]["alert_events"], 2, expected["november_total"]]
            sequence = database_tools(settings).permitted(scope)["discover_sequences"]
            observed = sequence.execute(scope, SequenceArguments(source_id=source_id, table="alert_events",
                entity_column="Alert ID", state_column="Event Type", order_column="Event Time", tie_break_column="Event ID"),
                time.monotonic() + 15)
            assert {tuple(row[:4]) for row in observed["rows"]} == {
                ("created", "acknowledged", 1, 1), ("created", "escalated", 1, 1), ("escalated", "closed", 1, 1)}
            assert observed["sequence_summary"]["transition_population"] == 3


def test_alert_fixture_patterns_and_grouping(migrated_settings, seed, tmp_path):
    settings = migrated_settings.model_copy(update={"data_root": str(tmp_path / "data"),
                                                     "source_config_path": str(tmp_path / "sources.yaml")})
    source_id = register(settings, seed.workspace_a, seed.alice, "csv")
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    registry = ConnectorRegistry(settings)
    tools = database_tools(settings).permitted(scope)
    profile = tools["profile_column"].execute(scope, ProfileArguments(source_id=source_id, table="alerts",
        column="Alert Time", metric="date_range"), time.monotonic() + 15)
    assert list(profile["rows"][0][:3]) == [10, 10, 0]
    assert [datetime.fromisoformat(value) for value in profile["rows"][0][3:]] == [
        datetime.fromisoformat("2026-09-30T18:30:00+00:00"),
        datetime.fromisoformat("2026-11-30T18:30:00+00:00"),
    ]
    patterns = tools["discover_patterns"].execute(scope, PatternArguments(source_id=source_id, table="alerts", schema_name="main",
        columns=["Application", "Severity"], limit=1), time.monotonic() + 15)
    assert list(patterns["rows"][0][:3]) == ["A", "CRITICAL", 4]
    assert patterns["pattern_summary"] == {"population": 10, "eligible": 10, "support": 8,
        "missing_attributes": 0, "below_minimum": 2, "qualifying_patterns": 3, "coverage": 0.8}
    november = tools["discover_patterns"].execute(scope, PatternArguments(source_id=source_id, table="alerts",
        columns=["Application", "Severity"], period=PatternPeriod(column="Alert Time",
            start="2026-11-01T00:00:00+05:30", end="2026-12-01T00:00:00+05:30")), time.monotonic() + 15)
    assert list(november["rows"][0][:3]) == ["A", "CRITICAL", 2]
    assert november["pattern_summary"]["population"] == 6
    assert november["pattern_summary"]["coverage"] == pytest.approx(1 / 3)
    draft = DraftRule(rule_key="ALERT-DEMO", description="Group critical alerts by app and fixed 30-day window",
        table="alerts", schema_name="main", record_id="Alert ID", keys=["Application"], null_keys="exclude",
        minimum_size=2, eligibility=[{"column": "Severity", "equals": "CRITICAL"}],
        window=FixedWindow(column="Alert Time", seconds=30 * 86_400, anchor="2026-11-01T00:00:00+05:30"))
    with Session(get_engine(settings)) as session:
        contract_id = UUID(create_rule(session, scope, source_id, draft)["id"])
        validated = validate_rule(session, registry, scope, contract_id, time.monotonic() + 15)
        assert validated["validation"]["coverage"] == pytest.approx(2 / 6)
        configure_review(session, scope, source_id, ReviewPolicy(expected_version=0, reviewers=[seed.alice], approvers=[seed.bob]))
        submit_rule(session, scope, contract_id, "Check the bundled CSV")
        reviewer = RequestScope(user_id=seed.bob, workspace_id=seed.workspace_a,
                                roles=frozenset({Role.MEMBER}), auth_kind=AuthKind.FIXTURE)
        decide_rule(session, reviewer, contract_id, True, "Verified against the bundled CSV")
        run = run_rule(session, registry, scope, contract_id, time.monotonic() + 15)
        assert [[member["value"] for member in group["members"]] for group in run["groups"]] == [["0004", "0005"]]
