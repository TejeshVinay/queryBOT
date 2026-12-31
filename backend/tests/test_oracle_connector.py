import os
import time
from decimal import Decimal
from uuid import uuid4

import pytest
import yaml
from sqlalchemy.orm import Session

from app.connectors.base import QueryRequest
from app.connectors.errors import ConnectorError
from app.connectors.oracle import OracleConfig, OracleConnector
from app.connectors.query_service import execute_scoped_query
from app.connectors.registry import ConnectorRegistry
from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.grouping import DraftRule, ExecutionRange


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.description = [("AMOUNT", "NUMBER")]
        self.rows = []
        self.closed = False

    def execute(self, sql, binds=None, **options):
        self.connection.calls.append((sql, binds, self.connection.call_timeout))
        if sql.startswith("SELECT amount"):
            assert options == {"fetch_decimals": True, "fetch_lobs": True}
        if sql.startswith("SELECT amount"):
            self.rows = [(Decimal("1.234567890123456789"),)]
        elif sql.startswith("SELECT owner"):
            self.rows = [("APP", "ALERTS", "ID", "NUMBER", "N", 1),
                         ("APP", "ALERTS", "REGION", "VARCHAR2", "N", 2),
                         ("OTHER", "DETAIL", "ALERT_ID", "NUMBER", "N", 1),
                         ("OTHER", "DETAIL", "REGION", "VARCHAR2", "N", 2)]
        elif sql.startswith("SELECT c.owner"):
            self.rows = [
                ("APP", "ALERTS", "P", "PK_ALERTS", "ID", None, None, None),
                ("APP", "ALERTS", "P", "PK_ALERTS", "REGION", None, None, None),
                ("OTHER", "DETAIL", "R", "DETAIL_ALERT", "ALERT_ID", "APP", "ALERTS", "ID"),
                ("OTHER", "DETAIL", "R", "DETAIL_ALERT", "REGION", "APP", "ALERTS", "REGION"),
            ]

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def close(self):
        self.closed = True


class Connection:
    def __init__(self):
        self.calls = []
        self.call_timeout = 0
        self.closed = False
        self.cur = Cursor(self)

    def cursor(self):
        return self.cur

    def close(self):
        self.closed = True

    def cancel(self):
        pass


class Driver:
    def __init__(self):
        self.connections = []

    def connect(self, **kwargs):
        self.connections.append(Connection())
        return self.connections[-1]


def make_connector(environ=None):
    driver = Driver()
    config = OracleConfig("host/service", "reader", "PASSWORD", ("APP", "OTHER"), "APP")
    return OracleConnector(config, driver=driver, environ={"PASSWORD": "secret"} if environ is None else environ), driver


def test_grouping_uses_oracle_catalog_and_bound_utc_interval(migrated_settings, seed, tmp_path, monkeypatch):
    driver = Driver()
    monkeypatch.setenv("QB_TEST_ORACLE_PASSWORD", "fixture")
    monkeypatch.setattr("app.connectors.oracle.oracledb.connect", driver.connect)
    original = Cursor.execute

    def execute(self, sql, binds=None, **options):
        original(self, sql, binds, **options)
        if sql.startswith("SELECT owner"):
            self.rows.extend([("APP", "ALERTS", "ALERT_TIME", "TIMESTAMP(6) WITH TIME ZONE", "Y", 3),
                              ("APP", "ALERTS", "AMOUNT", "NUMBER", "N", 4)])
        if sql.startswith("SELECT 'decimal'"):
            assert 'FROM "APP"."ALERTS" b' in sql and "typeof" not in sql
            assert 'b."ALERT_TIME" >= TO_TIMESTAMP_TZ(:start' in sql
            assert 'b."ALERT_TIME" < TO_TIMESTAMP_TZ(:end' in sql
            assert 'b."AMOUNT" >= :eq0' in sql
            assert binds == {"start": "2026-11-02 00:00:00 +00:00", "end": "2026-11-05 00:00:00 +00:00", "eq0": 100}
            self.description = [("ID_TYPE", "VARCHAR2"), ("ID", "NUMBER"), ("REGION_TYPE", "VARCHAR2"),
                                ("REGION", "VARCHAR2"), ("ELIGIBLE_ROWS", "NUMBER")]
            self.rows = [("decimal", Decimal(i), "varchar", region, Decimal(3))
                         for i, region in [(2, "A"), (3, "A"), (4, "B")]]

    monkeypatch.setattr(Cursor, "execute", execute)
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "oracle", "fixture_only": True, "query_enabled": True, "dsn": "host/service",
        "user": "reader", "password_env": "QB_TEST_ORACLE_PASSWORD", "allowed_schemas": ["APP"]}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config)})
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    rule = DraftRule(rule_key="DEMO", description="Repeated regional alerts", table="ALERTS", schema_name="APP",
                     record_id="ID", keys=["REGION"], timestamp_column="ALERT_TIME", minimum_size=2,
                     null_keys="exclude", eligibility=[{"column": "AMOUNT", "comparison": "gte", "equals": 100}])
    period = ExecutionRange(start="2026-11-02T00:00:00Z", end="2026-11-05T00:00:00Z")
    with Session(get_engine(settings)) as session:
        from app.grouping import _evidence
        from app.persistence.models import RuleContract
        contract = RuleContract(id=uuid4(), source_id=seed.source_active, grant_epoch=1, workspace_id=seed.workspace_a)
        outcome, plan = _evidence(session, ConnectorRegistry(settings), scope, contract, rule, {},
                                  time.monotonic() + 10, period)
        assert [m["value"] for m in outcome["groups"][0]["members"]] == ["2", "3"]
        assert [m["value"] for m in outcome["unmatched_records"]] == ["4"]
        assert plan["eligible_count_sql"] == 3
        assert all(connection.closed for connection in driver.connections)
        assert any(call[0] == "SET TRANSACTION READ ONLY" for call in driver.connections[-1].calls)


def test_oracle_query_uses_readonly_transaction_binds_and_closes():
    connector, driver = make_connector()
    result = connector.execute_readonly(QueryRequest(uuid4(), "SELECT amount FROM alerts WHERE id = :id",
                                                     {"id": 7}, time.monotonic() + 5, 2, 1000))
    assert result.rows == (("1.234567890123456789",),)
    assert result.columns[0].logical_type == "decimal"
    conn = driver.connections[0]
    assert any(sql == "SET TRANSACTION READ ONLY" for sql, _, _ in conn.calls)
    assert conn.calls[-1][1] == {"id": 7}
    assert all(timeout > 0 for _, _, timeout in conn.calls)
    assert conn.closed and conn.cur.closed


def test_discovery_uses_separate_schema_binds():
    connector, driver = make_connector()
    objects = connector.discover(time.monotonic() + 5)
    assert objects[0].name == "ALERTS"
    assert objects[0].primary_key == ("ID", "REGION")
    assert objects[1].foreign_keys[0].target_schema == "APP"
    assert objects[1].foreign_keys[0].target_columns == ("ID", "REGION")
    sql, binds, _ = driver.connections[0].calls[-1]
    assert ":owner_0" in sql and ":owner_1" in sql
    assert binds == {"owner_0": "APP", "owner_1": "OTHER"}


def test_missing_credentials_and_writes_fail_before_connect():
    connector, driver = make_connector({})
    with pytest.raises(ConnectorError) as exc:
        connector.probe(time.monotonic() + 5)
    assert exc.value.code == ErrorCode.SOURCE_UNAVAILABLE
    with pytest.raises(ConnectorError) as exc:
        connector.execute_readonly(QueryRequest(uuid4(), "DELETE FROM alerts", {}, time.monotonic() + 5, 1, 100))
    assert exc.value.code == ErrorCode.SQL_POLICY
    assert not driver.connections


@pytest.mark.parametrize("field", ["service_name", "sid"])
def test_oracle_listener_descriptor_accepts_an_explicit_service_or_sid(field):
    options = {"host": "test.example", "port": 1522, field: "TESTPDB", "user": "reader",
               "password_env": "QB_ORACLE_FIXTURE_PASSWORD"}
    config = OracleConfig.from_settings(options, allowed_schemas=("APP",), query_enabled=False)
    assert "(PROTOCOL=tcps)" in config.dsn and f"({field.upper()}=TESTPDB)" in config.dsn
    with pytest.raises(ValueError, match="listener"):
        OracleConfig.from_settings({**options, "dsn": "ambiguous"}, allowed_schemas=("APP",), query_enabled=False)


@pytest.mark.parametrize("statement", [
    "SELECT amount FROM denied_table",
    "SELECT amount FROM outside.alerts",
    "SELECT COUNT(*) FROM app.alerts FOR UPDATE",
    "SELECT unmapped_function(amount) FROM app.alerts",
])
def test_oracle_query_policy_denies_unapproved_objects_functions_and_locks(statement):
    connector, driver = make_connector()
    with pytest.raises(ConnectorError) as exc:
        connector.execute_readonly(QueryRequest(uuid4(), statement, {}, time.monotonic() + 5, 1, 100),
                                   allowed_objects={("APP", "ALERTS")})
    assert exc.value.code == ErrorCode.SQL_POLICY and not driver.connections


def test_oracle_fixture_query_requires_opt_in_and_obeys_discovered_scope(migrated_settings, seed, tmp_path, monkeypatch):
    driver = Driver()
    monkeypatch.setenv("QB_TEST_ORACLE_PASSWORD", "fixture")
    monkeypatch.setattr("app.connectors.oracle.oracledb.connect", driver.connect)
    spec = {"kind": "oracle", "fixture_only": True, "dsn": "host/service", "user": "reader",
            "password_env": "QB_TEST_ORACLE_PASSWORD", "allowed_schemas": ["APP", "OTHER"], "current_schema": "APP"}
    config = tmp_path / "sources.yaml"
    settings = migrated_settings.model_copy(update={"source_config_path": str(config)})
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    registry = ConnectorRegistry(settings)
    def query(sql, session):
        return execute_scoped_query(registry, scope, session, seed.source_active,
            QueryRequest(uuid4(), sql, {}, time.monotonic() + 5, 1, 100), expected_grant_epoch=1)
    with Session(get_engine(settings)) as session:
        config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": spec}}), encoding="utf-8")
        with pytest.raises(AppError) as exc:
            query("SELECT amount FROM alerts", session)
        assert exc.value.code == ErrorCode.SOURCE_UNAVAILABLE and not driver.connections
        spec["query_enabled"] = True
        config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": spec}}), encoding="utf-8")
        assert query("SELECT amount FROM alerts", session).rows == (("1.234567890123456789",),)
        with pytest.raises(ConnectorError) as exc:
            query("SELECT amount FROM app.hidden", session)
        assert exc.value.code == ErrorCode.SQL_POLICY
        assert all(connection.closed for connection in driver.connections)


@pytest.mark.skipif(not all(os.getenv(name) for name in (
    "QB_TEST_ORACLE_DSN", "QB_TEST_ORACLE_USER", "QB_TEST_ORACLE_PASSWORD")),
    reason="requires credentials for the approved Oracle alert fixture")
def test_live_oracle_least_privilege_alert_fixture():
    config = OracleConfig(os.environ["QB_TEST_ORACLE_DSN"], os.environ["QB_TEST_ORACLE_USER"], "QB_TEST_ORACLE_PASSWORD",
                          ("ALERT_APP",), "ALERT_APP")
    connector = OracleConnector(config)
    try:
        objects = connector.discover(time.monotonic() + 15)
        catalog = {(obj.schema, obj.name) for obj in objects}
        result = connector.execute_readonly(QueryRequest(uuid4(),
            "SELECT COUNT(*) AS total FROM ALERT_APP.ALERTS "
            "WHERE ALERT_TIME >= TO_TIMESTAMP_TZ(:start, 'YYYY-MM-DD HH24:MI:SS TZH:TZM') "
            "AND ALERT_TIME < TO_TIMESTAMP_TZ(:end, 'YYYY-MM-DD HH24:MI:SS TZH:TZM')",
            {"start": "2026-11-01 00:00:00 +05:30", "end": "2026-12-01 00:00:00 +05:30"},
            time.monotonic() + 15, 1, 100), allowed_objects=catalog)
        assert int(result.rows[0][0]) == 6
    finally:
        connector.close()
