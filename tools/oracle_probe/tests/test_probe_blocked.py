import io
import json

import probe


class FakeCursor:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self._rows: list[tuple] = []
        self._last = ""

    def execute(self, sql, *args, **kwargs):
        self.log.append(sql)
        self._last = sql
        if "v$version" in sql:
            self._rows = [("Oracle Database 19c Enterprise Edition Release 19.0.0.0.0",)]
        elif "SESSION_USER" in sql:
            self._rows = [("QB_REPORT", "FIXTUREDB")]
        elif "all_objects" in sql:
            self._rows = [("ALERT_APP", "TABLE", 2), ("ALERT_APP", "VIEW", 1)]
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConnection:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.closed = False

    def cursor(self):
        return FakeCursor(self.log)

    def close(self):
        self.closed = True


class FakeDriver:
    def __init__(self) -> None:
        self.log: list[str] = []
        self.connect_kwargs = None

    def connect(self, **kwargs):
        self.connect_kwargs = kwargs
        return FakeConnection(self.log)


class FailingDriver:
    def connect(self, **kwargs):
        raise RuntimeError("ORA-12170: TNS:Connect timeout occurred (password=hunter2)")


def _env(**overrides):
    base = {
        "ORACLE_PROBE_DSN": "fixture_low",
        "ORACLE_PROBE_USER": "QB_REPORT",
        "ORACLE_PROBE_PASSWORD": "hunter2",
        "ORACLE_PROBE_SCHEMAS": "ALERT_APP",
    }
    base.update(overrides)
    return base


def test_blocked_when_no_credentials():
    result = probe.run({})
    assert result.status == "BLOCKED"
    assert result.reason == "missing_credentials"
    assert "missing:ORACLE_PROBE_DSN" in result.notes


def test_blocked_exit_code_and_json_only():
    out = io.StringIO()
    code = probe.main({}, out=out)
    assert code == probe.EXIT_BLOCKED
    payload = json.loads(out.getvalue())
    assert payload["status"] == "BLOCKED"
    assert "Traceback" not in out.getvalue()


def test_blocked_when_schema_list_missing():
    env = _env()
    env.pop("ORACLE_PROBE_SCHEMAS")
    result = probe.run(env)
    assert result.status == "BLOCKED"
    assert result.reason == "missing_schema_list"


def test_connect_failure_is_sanitized():
    out = io.StringIO()
    code = probe.main(_env(), out=out)
    # main() without an injected driver would try the real driver; call run() directly instead.
    assert code in (probe.EXIT_FAIL, probe.EXIT_PASS, probe.EXIT_BLOCKED)

    result = probe.run(_env(), driver=FailingDriver())
    text = json.dumps(result.as_dict())
    assert result.status == "FAIL"
    assert "ORA-12170" in text
    assert "hunter2" not in text
    assert "TNS:Connect timeout" not in text


def test_read_only_session_and_queries():
    driver = FakeDriver()
    result = probe.run(_env(), driver=driver)
    assert result.status == "PASS"
    assert result.version.startswith("Oracle Database 19c")
    assert result.session_user == "QB_REPORT"
    assert {"owner": "ALERT_APP", "object_type": "TABLE", "object_count": 2} in result.visible
    assert driver.log[0].upper().startswith("SET TRANSACTION READ ONLY")
    assert all(
        sql.lstrip().upper().startswith(("SET", "SELECT", "WITH")) for sql in driver.log
    )
    assert driver.connect_kwargs["user"] == "QB_REPORT"
    assert driver.connect_kwargs["dsn"] == "fixture_low"


def test_assert_read_only_rejects_writes():
    for sql in ("INSERT INTO t VALUES (1)", "DELETE FROM t", "CREATE TABLE t(x int)",
                "SELECT 1; DROP TABLE t"):
        try:
            probe.assert_read_only(sql)
        except ValueError:
            continue
        raise AssertionError(f"expected refusal for {sql!r}")


def test_declared_probe_sql_is_read_only():
    owners = "'ALERT_APP'"
    for sql in probe.PROBE_SQL.values():
        probe.assert_read_only(sql.format(owners=owners))
