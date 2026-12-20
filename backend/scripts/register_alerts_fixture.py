"""Materialize and register the bundled synthetic alert fixtures."""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
from pathlib import Path
from uuid import UUID, uuid4

import duckdb
from openpyxl import load_workbook

from app.settings import Settings
from scripts.register_chinook import register_fixture

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "alerts"
HEADERS = ("Alert ID", "Application", "Severity", "Status", "Alert Time")
EVENT_HEADERS = ("Event ID", "Alert ID", "Event Type", "Event Time", "Resolution Minutes", "Notes")
APPLICATIONS = [("A", "Payments"), ("B", "Auth")]


def read_fixture(path):
    events = []
    if path.suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            header, rows = tuple(next(reader)), list(reader)
    else:
        workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            reader = workbook["alerts"].values
            header, rows = tuple(next(reader)), list(reader)
            reader = workbook["alert_events"].values
            event_header, events = tuple(next(reader)), list(reader)
            if event_header != EVENT_HEADERS or not events or any(len(row) != len(EVENT_HEADERS) for row in events):
                raise ValueError("invalid bundled alert events fixture")
        finally:
            workbook.close()
    if header != HEADERS or not rows or any(len(row) != len(HEADERS) for row in rows):
        raise ValueError("invalid bundled alert fixture")
    return rows, events


def register(settings, workspace_id, user_id, input_format):
    if not settings.is_local:
        raise ValueError("fixture registration is restricted to local/test")
    if input_format not in {"csv", "xlsx"}:
        raise ValueError("unsupported fixture format")
    path = FIXTURES / f"alerts.{input_format}"
    rows, events = read_fixture(path)
    digest = hashlib.sha256(b"alert-fixture-v2:" + path.read_bytes()).hexdigest()[:16]
    target_dir = Path(settings.data_root).resolve() / "_fixtures"
    target_dir.mkdir(parents=True, exist_ok=True)
    database = target_dir / f"alerts-{input_format}-{digest}.duckdb"
    if not database.is_file():
        temporary = target_dir / f"stage-{uuid4().hex}.duckdb"
        try:
            with duckdb.connect(str(temporary)) as connection:
                connection.execute("CREATE TABLE applications (app_code VARCHAR PRIMARY KEY, display_name VARCHAR NOT NULL)")
                connection.executemany("INSERT INTO applications VALUES (?, ?)", APPLICATIONS)
                connection.execute("""CREATE TABLE alerts (
                    "Alert ID" VARCHAR PRIMARY KEY, Application VARCHAR, Severity VARCHAR,
                    Status VARCHAR, "Alert Time" TIMESTAMPTZ
                )""")
                connection.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?, ?)", rows)
                if events:
                    connection.execute("""CREATE TABLE alert_events (
                        "Event ID" VARCHAR PRIMARY KEY, "Alert ID" VARCHAR NOT NULL REFERENCES alerts("Alert ID"),
                        "Event Type" VARCHAR, "Event Time" TIMESTAMPTZ, "Resolution Minutes" DECIMAL(10, 2), Notes VARCHAR
                    )""")
                    connection.executemany("INSERT INTO alert_events VALUES (?, ?, ?, ?, ?, ?)", events)
            os.replace(temporary, database)
        finally:
            temporary.unlink(missing_ok=True)
    return register_fixture(settings, workspace_id, user_id, database, kind="duckdb",
                            alias=f"ALERTS_{input_format.upper()}", display_name=f"Alerts ({input_format.upper()})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=UUID)
    parser.add_argument("--user", required=True, type=UUID)
    parser.add_argument("--format", choices=("csv", "xlsx"), default="csv")
    args = parser.parse_args()
    print(register(Settings(), args.workspace, args.user, args.format))
