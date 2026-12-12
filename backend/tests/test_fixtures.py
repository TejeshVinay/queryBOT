"""Fixture contract tests (T-19..T-21).

The tests read the committed artefacts and also re-run the generator into a temporary
directory, so the committed files cannot silently drift from ``generate.py``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "alerts"
TEXT_ARTEFACTS = ("alerts.csv", "expected.json", "oracle_setup.sql", "manifest.json")

CONTRACT = {
    "november_total": 6,
    "november_critical": 4,
    "november_critical_by_app": {"Payments": 2, "Auth": 1, "Unknown": 1},
    "october_total": 3,
    "delta_total": 3,
    "delta_pct": 100.0,
    "november_by_app": {"Payments": 3, "Auth": 2, "Unknown": 1},
    "october_by_app": {"Payments": 2, "Auth": 1, "Unknown": 0},
    "contribution_per_app": {"Payments": 1, "Auth": 1, "Unknown": 1},
    "november_active": 5,
    "november_closed": 1,
}


def expected() -> dict[str, Any]:
    return json.loads((FIXTURE_DIR / "expected.json").read_text(encoding="utf-8"))


def run_generator(out_dir: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(FIXTURE_DIR / "generate.py"), "--out", str(out_dir)],
        cwd=FIXTURE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert (out_dir / "alerts.xlsx").exists()


def logical_rows(path: Path) -> list[list[Any]]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        return [
            [name, *row]
            for name in workbook.sheetnames
            for row in workbook[name].iter_rows(values_only=True)
        ]
    finally:
        workbook.close()


def logical_hash(path: Path) -> str:
    payload = json.dumps(logical_rows(path), separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("name", TEXT_ARTEFACTS + ("alerts.xlsx",))
def test_artefacts_exist(name: str):
    assert (FIXTURE_DIR / name).is_file(), f"missing generated artefact {name}"


def test_expected_values():
    payload = expected()
    for name, value in CONTRACT.items():
        assert payload[name] == value, name
    assert payload["november_ids"] == ["0004", "0005", "0006", "0007", "0008", "0009"]
    assert payload["october_ids"] == ["0001", "0002", "0003"]
    assert payload["excluded_from_november"] == ["0010"]
    assert payload["applications"] == {"A": "Payments", "B": "Auth"}
    assert payload["unknown_bucket"] == "Unknown"


def test_leading_zero_preserved():
    with (FIXTURE_DIR / "alerts.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["Alert ID", "Application", "Severity", "Status", "Alert Time"]
    assert rows[1][0] == "0001"
    assert all(isinstance(row[0], str) and len(row[0]) == 4 for row in rows[1:])


def test_xlsx_has_related_sheet():
    workbook = load_workbook(FIXTURE_DIR / "alerts.xlsx", read_only=True)
    try:
        assert workbook.sheetnames == ["alerts", "alert_events"]
        events = list(workbook["alert_events"].iter_rows(values_only=True))
    finally:
        workbook.close()
    header, *body = events
    assert list(header) == [
        "Event ID",
        "Alert ID",
        "Event Type",
        "Event Time",
        "Resolution Minutes",
        "Notes",
    ]
    child_counts: dict[str, int] = {}
    for row in body:
        child_counts[row[1]] = child_counts.get(row[1], 0) + 1
    assert child_counts == {"0004": 2, "0006": 3}


def test_generate_is_deterministic(tmp_path: Path):
    first, second = tmp_path / "first", tmp_path / "second"
    run_generator(first)
    run_generator(second)

    for name in TEXT_ARTEFACTS:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name
    # XLSX zip metadata is not byte-reproducible; compare logical rows instead.
    assert logical_rows(first / "alerts.xlsx") == logical_rows(second / "alerts.xlsx")


def test_committed_artefacts_match_generator(tmp_path: Path):
    generated = tmp_path / "regen"
    run_generator(generated)
    for name in TEXT_ARTEFACTS:
        assert (generated / name).read_bytes() == (FIXTURE_DIR / name).read_bytes(), name
    assert logical_rows(generated / "alerts.xlsx") == logical_rows(FIXTURE_DIR / "alerts.xlsx")


def test_manifest_hashes_describe_committed_files():
    manifest = json.loads((FIXTURE_DIR / "manifest.json").read_text(encoding="utf-8"))
    csv_hash = hashlib.sha256((FIXTURE_DIR / "alerts.csv").read_bytes()).hexdigest()
    expected_hash = hashlib.sha256((FIXTURE_DIR / "expected.json").read_bytes()).hexdigest()
    assert manifest["csv_sha256"] == csv_hash
    assert manifest["expected_sha256"] == expected_hash
    assert manifest["xlsx_logical_sha256"] == logical_hash(FIXTURE_DIR / "alerts.xlsx")
    assert "not byte-reproducible" in manifest["xlsx_hash_note"]


def test_verify_script_recomputes_contract():
    result = subprocess.run(
        [sys.executable, str(FIXTURE_DIR / "verify.py"), "--dir", str(FIXTURE_DIR)],
        cwd=FIXTURE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    for name, value in CONTRACT.items():
        rendered = json.dumps(value, separators=(",", ":"))
        assert f"{name}={rendered}" in result.stdout


def test_oracle_setup_is_read_only_for_reporting_user():
    sql = (FIXTURE_DIR / "oracle_setup.sql").read_text(encoding="utf-8")
    assert "QB_REPORT" in sql
    assert "GRANT SELECT ON ALERT_APP.ALERTS TO QB_REPORT;" in sql
    assert 'GRANT SELECT ON ALERT_APP."Alert Summary" TO QB_REPORT;' in sql
    for forbidden in (
        "GRANT INSERT",
        "GRANT UPDATE",
        "GRANT DELETE",
        "GRANT ALL",
        "IDENTIFIED BY '",
        "IDENTIFIED BY \"?",
    ):
        assert forbidden not in sql
    # Passwords are prompted for, never stored in the fixture.
    assert "ACCEPT qb_report_password CHAR PROMPT" in sql
