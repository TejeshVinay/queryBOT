"""Standalone Oracle feasibility probe (master plan Phase 00).

Purpose: answer three questions without touching application code:

1. Can this host reach the configured Oracle service at all?
2. What server version is it (so we know whether it is 19c/21c/23ai+)?
3. Which schemas and objects are visible to the *restricted* reporting identity?

Hard rules
----------
* Read-only. Every statement is a ``SELECT`` and the session is put in a read-only
  transaction before any catalog query. ``WRITE_STATEMENTS`` are refused outright.
* No credentials are ever printed, logged or included in an error.
* Missing configuration is ``BLOCKED`` (exit code 2), not a crash. That distinction is
  how the pilot records "external prerequisite not available" without pretending the
  probe passed or failed.
* Output is a single JSON object on stdout so it can be attached to a report.

Exit codes: ``0`` = PASS, ``1`` = FAIL (configured but unusable), ``2`` = BLOCKED.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, TextIO

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_BLOCKED = 2

REQUIRED_ENV = ("ORACLE_PROBE_DSN", "ORACLE_PROBE_USER", "ORACLE_PROBE_PASSWORD")

#: Statements this probe is allowed to run. Anything else is refused before the driver sees it.
PROBE_SQL: dict[str, str] = {
    "version": "SELECT banner FROM v$version FETCH FIRST 1 ROWS ONLY",
    "visible_objects": (
        "SELECT owner, object_type, COUNT(*) AS object_count "
        "FROM all_objects "
        "WHERE owner IN ({owners}) "
        "GROUP BY owner, object_type "
        "ORDER BY owner, object_type"
    ),
    "session_identity": (
        "SELECT SYS_CONTEXT('USERENV', 'SESSION_USER') AS session_user, "
        "SYS_CONTEXT('USERENV', 'DB_NAME') AS db_name FROM dual"
    ),
}

WRITE_STATEMENTS = ("INSERT", "UPDATE", "DELETE", "MERGE", "CREATE", "ALTER", "DROP", "TRUNCATE",
                    "GRANT", "REVOKE", "BEGIN", "COMMIT")

_ORA_CODE = re.compile(r"\b(ORA-\d{5})\b")


class Driver(Protocol):  # pragma: no cover - structural typing only
    def connect(self, **kwargs: Any) -> Any: ...


@dataclass
class ProbeResult:
    status: str
    reason: str | None = None
    version: str | None = None
    session_user: str | None = None
    visible: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"status": self.status}
        if self.reason:
            payload["reason"] = self.reason
        if self.version:
            payload["version"] = self.version
        if self.session_user:
            payload["session_user"] = self.session_user
        if self.visible:
            payload["visible"] = self.visible
        if self.notes:
            payload["notes"] = self.notes
        return payload


def sanitize_error(exc: BaseException) -> str:
    """Return an ORA code or the exception class name. Never the message text."""
    match = _ORA_CODE.search(str(exc))
    if match:
        return match.group(1)
    return type(exc).__name__


def assert_read_only(sql: str) -> None:
    stripped = sql.lstrip().upper()
    if not stripped.startswith(("SELECT", "WITH")):
        raise ValueError("probe refused a non-SELECT statement")
    for keyword in WRITE_STATEMENTS:
        if re.search(rf"\b{keyword}\b", stripped):
            raise ValueError(f"probe refused statement containing {keyword}")


def missing_configuration(environ: Mapping[str, str]) -> list[str]:
    return [name for name in REQUIRED_ENV if not environ.get(name)]


def parse_schemas(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip().upper() for part in raw.split(",") if part.strip()]


def _load_driver() -> Driver:
    import oracledb  # imported lazily so the BLOCKED path needs no driver

    return oracledb


def run(environ: Mapping[str, str] | None = None, driver: Driver | None = None) -> ProbeResult:
    env = dict(os.environ if environ is None else environ)
    missing = missing_configuration(env)
    if missing:
        return ProbeResult(status="BLOCKED", reason="missing_credentials",
                           notes=[f"missing:{name}" for name in missing])

    schemas = parse_schemas(env.get("ORACLE_PROBE_SCHEMAS"))
    if not schemas:
        # No schema list means we cannot answer "what is authorized", so this is configuration
        # to fix rather than a probe failure.
        return ProbeResult(status="BLOCKED", reason="missing_schema_list")

    try:
        oracle = _load_driver() if driver is None else driver
        connect_kwargs: dict[str, Any] = {
            "user": env["ORACLE_PROBE_USER"],
            "password": env["ORACLE_PROBE_PASSWORD"],
            "dsn": env["ORACLE_PROBE_DSN"],
        }
        if env.get("ORACLE_PROBE_WALLET_DIR"):
            connect_kwargs["config_dir"] = env["ORACLE_PROBE_WALLET_DIR"]
            connect_kwargs["wallet_location"] = env["ORACLE_PROBE_WALLET_DIR"]
        connection = oracle.connect(**connect_kwargs)
    except Exception as exc:  # noqa: BLE001 - probe must never leak driver text
        return ProbeResult(status="FAIL", reason="connect_failed", notes=[sanitize_error(exc)])

    try:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")

            assert_read_only(PROBE_SQL["version"])
            cursor.execute(PROBE_SQL["version"])
            row = cursor.fetchone()
            version = str(row[0]).strip() if row else None

            assert_read_only(PROBE_SQL["session_identity"])
            cursor.execute(PROBE_SQL["session_identity"])
            identity = cursor.fetchone()
            session_user = str(identity[0]) if identity else None

            owners = ", ".join(f"'{name}'" for name in schemas)
            sql = PROBE_SQL["visible_objects"].format(owners=owners)
            assert_read_only(sql)
            cursor.execute(sql)
            visible = [
                {"owner": r[0], "object_type": r[1], "object_count": int(r[2])}
                for r in cursor.fetchall()
            ]

        return ProbeResult(status="PASS", version=version, session_user=session_user,
                           visible=visible)
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(status="FAIL", reason="query_failed", notes=[sanitize_error(exc)])
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001 - closing must not mask the probe result
            pass


def main(environ: Mapping[str, str] | None = None, out: TextIO | None = None) -> int:
    stream = sys.stdout if out is None else out
    result = run(environ)
    stream.write(json.dumps(result.as_dict(), sort_keys=True) + "\n")
    if result.status == "PASS":
        return EXIT_PASS
    if result.status == "BLOCKED":
        return EXIT_BLOCKED
    return EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
