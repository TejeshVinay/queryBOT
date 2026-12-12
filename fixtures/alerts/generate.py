#!/usr/bin/env python3
"""Deterministic QueryBOT alert fixture generator.

One fixed table of rows is the single source for every artefact:

* ``alerts.csv``        — 10 rows, UTF-8, LF, leading-zero ids as text
* ``alerts.xlsx``       — sheets ``alerts`` and ``alert_events`` (one-to-many)
* ``oracle_setup.sql``  — ``ALERT_APP`` schema + read-only ``QB_REPORT`` grants
* ``expected.json``     — expected answers computed from the fixture, not from the app
* ``manifest.json``     — SHA-256 of the CSV, the expected JSON and the XLSX *logical* rows

Design data only. No randomness, no clock reads: running this twice produces
byte-identical text artefacts. XLSX zip timestamps are not byte-reproducible, so the
manifest hashes logical sheet rows (values only) for the workbook.

Timestamps are Asia/Kolkata local (fixed ``+05:30``) written as ISO-8601 strings and
interpreted as half-open periods. ``0010`` sits exactly on the December boundary and is
therefore excluded from November.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

ALERT_HEADER = ["Alert ID", "Application", "Severity", "Status", "Alert Time"]
EVENT_HEADER = [
    "Event ID",
    "Alert ID",
    "Event Type",
    "Event Time",
    "Resolution Minutes",
    "Notes",
]

# id, application code, severity, status, local timestamp
ROWS: list[tuple[str, str, str, str, str]] = [
    ("0001", "A", "CRITICAL", "OPEN", "2026-10-01T00:00:00+05:30"),
    ("0002", "B", "HIGH", "CLOSED", "2026-10-15T12:00:00+05:30"),
    ("0003", "A", "LOW", "CLOSED", "2026-10-31T23:59:00+05:30"),
    ("0004", "A", "CRITICAL", "OPEN", "2026-11-01T00:00:00+05:30"),
    ("0005", "A", "CRITICAL", "IN_PROGRESS", "2026-11-02T13:00:00+05:30"),
    ("0006", "B", "CRITICAL", "CLOSED", "2026-11-03T10:00:00+05:30"),
    ("0007", "B", "HIGH", "OPEN", "2026-11-10T09:00:00+05:30"),
    ("0008", "A", "LOW", "OPEN", "2026-11-20T09:00:00+05:30"),
    ("0009", "X", "CRITICAL", "OPEN", "2026-11-30T23:59:00+05:30"),
    ("0010", "A", "CRITICAL", "OPEN", "2026-12-01T00:00:00+05:30"),
]

# id, alert id, type, local timestamp, resolution minutes (nullable), notes (nullable)
EVENTS: list[tuple[str, str, str, str, float | None, str | None]] = [
    ("EV-0004-1", "0004", "created", "2026-11-01T00:00:00+05:30", None, "Alert opened"),
    (
        "EV-0004-2",
        "0004",
        "acknowledged",
        "2026-11-01T00:05:00+05:30",
        5.0,
        "Acknowledged by on-call",
    ),
    ("EV-0006-1", "0006", "created", "2026-11-03T10:00:00+05:30", None, "Alert opened"),
    (
        "EV-0006-2",
        "0006",
        "escalated",
        "2026-11-03T10:15:00+05:30",
        15.0,
        "Escalated to payments",
    ),
    (
        "EV-0006-3",
        "0006",
        "closed",
        "2026-11-03T11:00:00+05:30",
        60.25,
        "Resolved; literal cell text follows =SUM(A1:A2)",
    ),
]

APPS = {"A": "Payments", "B": "Auth"}
UNKNOWN_APP = "Unknown"
PERIODS = {
    "october": ("2026-10-01T00:00:00+05:30", "2026-11-01T00:00:00+05:30"),
    "november": ("2026-11-01T00:00:00+05:30", "2026-12-01T00:00:00+05:30"),
}


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def in_period(row: tuple[str, str, str, str, str], period: str) -> bool:
    start, end = PERIODS[period]
    return parse_time(start) <= parse_time(row[4]) < parse_time(end)


def rows_in(period: str) -> list[tuple[str, str, str, str, str]]:
    return [row for row in ROWS if in_period(row, period)]


def app_counts(rows: list[tuple[str, str, str, str, str]]) -> dict[str, int]:
    counts = Counter(APPS.get(row[1], UNKNOWN_APP) for row in rows)
    return {name: counts.get(name, 0) for name in ("Payments", "Auth", UNKNOWN_APP)}


def build_expected() -> dict[str, Any]:
    october = rows_in("october")
    november = rows_in("november")
    october_by_app = app_counts(october)
    november_by_app = app_counts(november)
    november_critical = [row for row in november if row[2] == "CRITICAL"]
    delta_total = len(november) - len(october)
    delta_pct = round(delta_total / len(october) * 100, 2) if october else None

    return {
        "fixture": "querybot-alerts",
        "fixture_version": 1,
        "periods": {
            "timezone": "Asia/Kolkata (+05:30)",
            "semantics": "half-open [start, end_exclusive)",
            "october": {"start": PERIODS["october"][0], "end": PERIODS["october"][1]},
            "november": {"start": PERIODS["november"][0], "end": PERIODS["november"][1]},
        },
        "applications": APPS,
        "unknown_bucket": UNKNOWN_APP,
        "application_note": (
            "Application holds codes A/B/X; join to ALERT_APP.APPLICATIONS (LEFT JOIN) "
            "and bucket unmatched codes as Unknown so totals are preserved."
        ),
        "active_statuses": ["OPEN", "IN_PROGRESS"],
        "october_ids": [row[0] for row in october],
        "november_ids": [row[0] for row in november],
        "excluded_from_november": [
            row[0] for row in ROWS if parse_time(row[4]) >= parse_time(PERIODS["november"][1])
        ],
        "november_total": len(november),
        "november_critical": len(november_critical),
        "november_critical_by_app": app_counts(november_critical),
        "october_total": len(october),
        "delta_total": delta_total,
        "delta_pct": delta_pct,
        "november_by_app": november_by_app,
        "october_by_app": october_by_app,
        "contribution_per_app": {
            name: november_by_app[name] - october_by_app[name]
            for name in ("Payments", "Auth", UNKNOWN_APP)
        },
        "november_active": len(
            [row for row in november if row[3] in ("OPEN", "IN_PROGRESS")]
        ),
        "november_closed": len([row for row in november if row[3] == "CLOSED"]),
        "row_counts": {"alerts": len(ROWS), "alert_events": len(EVENTS)},
    }


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def csv_bytes() -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(ALERT_HEADER)
    writer.writerows(ROWS)
    return buffer.getvalue().encode("utf-8")


def sql_timestamp(value: str) -> str:
    moment = parse_time(value)
    return f"FROM_TZ(TIMESTAMP '{moment.strftime('%Y-%m-%d %H:%M:%S')}', '+05:30')"


def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def oracle_sql() -> str:
    lines: list[str] = [
        "-- QueryBOT alert fixture — synthetic design data, not real alerts.",
        "-- Run as a DBA. No password is stored in this file: SQL*Plus prompts for both.",
        "-- ALERT_APP owns the tables; QB_REPORT is a separate SELECT-only identity.",
        "ACCEPT qb_owner_password CHAR PROMPT 'Password for ALERT_APP: ' HIDE",
        "ACCEPT qb_report_password CHAR PROMPT 'Password for QB_REPORT: ' HIDE",
        "WHENEVER SQLERROR EXIT SQL.SQLCODE",
        "",
        "BEGIN",
        "  EXECUTE IMMEDIATE 'CREATE USER ALERT_APP IDENTIFIED BY \"&&qb_owner_password\"';",
        "EXCEPTION",
        "  WHEN OTHERS THEN",
        "    IF SQLCODE != -01920 THEN RAISE; END IF;",
        "END;",
        "/",
        "GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW TO ALERT_APP;",
        "",
        "BEGIN",
        "  EXECUTE IMMEDIATE 'CREATE USER QB_REPORT IDENTIFIED BY \"&&qb_report_password\"';",
        "EXCEPTION",
        "  WHEN OTHERS THEN",
        "    IF SQLCODE != -01920 THEN RAISE; END IF;",
        "END;",
        "/",
        "GRANT CREATE SESSION TO QB_REPORT;",
        "",
        "ALTER SESSION SET CURRENT_SCHEMA = ALERT_APP;",
        "",
        "BEGIN EXECUTE IMMEDIATE 'DROP VIEW \"Alert Summary\"';",
        "EXCEPTION WHEN OTHERS THEN IF SQLCODE != -00942 THEN RAISE; END IF; END;",
        "/",
        "BEGIN EXECUTE IMMEDIATE 'DROP TABLE ALERT_EVENTS';",
        "EXCEPTION WHEN OTHERS THEN IF SQLCODE != -00942 THEN RAISE; END IF; END;",
        "/",
        "BEGIN EXECUTE IMMEDIATE 'DROP TABLE ALERTS';",
        "EXCEPTION WHEN OTHERS THEN IF SQLCODE != -00942 THEN RAISE; END IF; END;",
        "/",
        "BEGIN EXECUTE IMMEDIATE 'DROP TABLE APPLICATIONS';",
        "EXCEPTION WHEN OTHERS THEN IF SQLCODE != -00942 THEN RAISE; END IF; END;",
        "/",
        "",
        "CREATE TABLE APPLICATIONS (",
        "  APP_CODE      VARCHAR2(1)  NOT NULL,",
        "  DISPLAY_NAME  VARCHAR2(50) NOT NULL,",
        "  CONSTRAINT PK_APPLICATIONS PRIMARY KEY (APP_CODE)",
        ");",
        "",
        "CREATE TABLE ALERTS (",
        "  ALERT_ID     VARCHAR2(4)  NOT NULL,",
        "  APPLICATION  VARCHAR2(1)  NOT NULL,",
        "  SEVERITY     VARCHAR2(10) NOT NULL,",
        "  STATUS       VARCHAR2(12) NOT NULL,",
        "  ALERT_TIME   TIMESTAMP WITH TIME ZONE NOT NULL,",
        "  CONSTRAINT PK_ALERTS PRIMARY KEY (ALERT_ID),",
        "  CONSTRAINT CK_ALERTS_SEVERITY CHECK (SEVERITY IN ('CRITICAL','HIGH','LOW')),",
        "  CONSTRAINT CK_ALERTS_STATUS CHECK (STATUS IN ('OPEN','IN_PROGRESS','CLOSED'))",
        ");",
        "",
        "CREATE TABLE ALERT_EVENTS (",
        "  EVENT_ID           VARCHAR2(16) NOT NULL,",
        "  ALERT_ID           VARCHAR2(4)  NOT NULL,",
        "  EVENT_TYPE         VARCHAR2(20) NOT NULL,",
        "  EVENT_TIME         TIMESTAMP WITH TIME ZONE NOT NULL,",
        "  RESOLUTION_MINUTES NUMBER(6,2)  NULL,",
        "  NOTES              VARCHAR2(200) NULL,",
        "  CONSTRAINT PK_ALERT_EVENTS PRIMARY KEY (EVENT_ID),",
        "  CONSTRAINT FK_ALERT_EVENTS_ALERT FOREIGN KEY (ALERT_ID)",
        "    REFERENCES ALERTS (ALERT_ID)",
        ");",
        "",
        "-- Application codes A and B resolve to display names; X is deliberately unmatched",
        "-- so a LEFT JOIN plus an Unknown bucket preserves the November total.",
    ]

    for code, name in APPS.items():
        lines.append(
            f"INSERT INTO APPLICATIONS (APP_CODE, DISPLAY_NAME) VALUES "
            f"({sql_string(code)}, {sql_string(name)});"
        )
    lines.append("")

    for alert_id, code, severity, status, moment in ROWS:
        lines.append(
            "INSERT INTO ALERTS (ALERT_ID, APPLICATION, SEVERITY, STATUS, ALERT_TIME) "
            f"VALUES ({sql_string(alert_id)}, {sql_string(code)}, {sql_string(severity)}, "
            f"{sql_string(status)}, {sql_timestamp(moment)});"
        )
    lines.append("")

    for event_id, alert_id, event_type, moment, minutes, notes in EVENTS:
        minutes_sql = "NULL" if minutes is None else f"{minutes:.2f}"
        notes_sql = "NULL" if notes is None else sql_string(notes)
        lines.append(
            "INSERT INTO ALERT_EVENTS (EVENT_ID, ALERT_ID, EVENT_TYPE, EVENT_TIME, "
            "RESOLUTION_MINUTES, NOTES) VALUES "
            f"({sql_string(event_id)}, {sql_string(alert_id)}, {sql_string(event_type)}, "
            f"{sql_timestamp(moment)}, {minutes_sql}, {notes_sql});"
        )
    lines.append("")

    lines += [
        'CREATE OR REPLACE VIEW "Alert Summary" AS',
        "SELECT a.ALERT_ID,",
        "       a.APPLICATION,",
        "       p.DISPLAY_NAME AS APPLICATION_NAME,",
        "       a.SEVERITY,",
        "       a.STATUS,",
        "       a.ALERT_TIME",
        "FROM ALERTS a",
        "LEFT JOIN APPLICATIONS p ON p.APP_CODE = a.APPLICATION;",
        "",
        "-- Read-only reporting identity: SELECT and nothing else.",
        "GRANT SELECT ON ALERT_APP.APPLICATIONS TO QB_REPORT;",
        "GRANT SELECT ON ALERT_APP.ALERTS TO QB_REPORT;",
        "GRANT SELECT ON ALERT_APP.ALERT_EVENTS TO QB_REPORT;",
        'GRANT SELECT ON ALERT_APP."Alert Summary" TO QB_REPORT;',
        "",
        "COMMIT;",
        "",
    ]
    return "\n".join(lines)


def write_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    alerts = workbook.active
    alerts.title = "alerts"
    alerts.append(ALERT_HEADER)
    for row in ROWS:
        alerts.append(list(row))
    for row in alerts.iter_rows(min_row=2, max_row=alerts.max_row):
        for cell in row:
            # IDs and ISO timestamps stay text; never let Excel re-type them.
            cell.number_format = "@"

    events = workbook.create_sheet("alert_events")
    events.append(EVENT_HEADER)
    for event in EVENTS:
        events.append(list(event))

    workbook.save(path)


def logical_rows(path: Path) -> list[list[Any]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=False)
    rows: list[list[Any]] = []
    for name in workbook.sheetnames:
        for row in workbook[name].iter_rows(values_only=True):
            rows.append([name, *row])
    workbook.close()
    return rows


def logical_hash(path: Path) -> str:
    payload = json.dumps(logical_rows(path), separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def generate(out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    alerts_csv = csv_bytes()
    (out_dir / "alerts.csv").write_bytes(alerts_csv)

    expected = build_expected()
    expected_bytes = canonical_json(expected).encode("utf-8")
    (out_dir / "expected.json").write_bytes(expected_bytes)

    (out_dir / "oracle_setup.sql").write_text(oracle_sql(), encoding="utf-8", newline="\n")

    write_xlsx(out_dir / "alerts.xlsx")

    manifest = {
        "fixture": "querybot-alerts",
        "fixture_version": 1,
        "generated_by": "fixtures/alerts/generate.py",
        "row_counts": {"alerts": len(ROWS), "alert_events": len(EVENTS)},
        "id_column": "text; leading zeros preserved (0001..0010)",
        "timestamp_format": "ISO-8601 with fixed +05:30 (Asia/Kolkata); store UTC downstream",
        "csv_sha256": hashlib.sha256(alerts_csv).hexdigest(),
        "expected_sha256": hashlib.sha256(expected_bytes).hexdigest(),
        "xlsx_hash_note": (
            "XLSX zip timestamps are not byte-reproducible; xlsx_logical_sha256 covers "
            "logical sheet rows (values only), not file bytes."
        ),
        "xlsx_logical_sha256": logical_hash(out_dir / "alerts.xlsx"),
    }
    (out_dir / "manifest.json").write_text(
        canonical_json(manifest), encoding="utf-8", newline="\n"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the deterministic alert fixture")
    parser.add_argument(
        "--out",
        type=Path,
        default=HERE,
        help="output directory (default: this directory)",
    )
    args = parser.parse_args(argv)
    manifest = generate(args.out)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
