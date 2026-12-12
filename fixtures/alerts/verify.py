#!/usr/bin/env python3
"""Independent verification of the alert fixture.

Recomputes every expected number straight from ``alerts.csv`` using only the standard
library (``csv``, ``datetime``) and compares it with ``expected.json``. It never imports
``generate.py`` and never touches QueryBOT application code, so a bug in the generator
cannot hide behind the same code path in the checker.

Output prints the eleven values from the task file. Exit code 0 means every value matched;
1 means a mismatch. ``--quiet`` prints only the summary line.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

# The contract from task01.md §5. These literals are asserted in addition to the
# recomputation, so generator and checker drifting together is still caught.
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

NOVEMBER_START = datetime.fromisoformat("2026-11-01T00:00:00+05:30")
NOVEMBER_END = datetime.fromisoformat("2026-12-01T00:00:00+05:30")
OCTOBER_START = datetime.fromisoformat("2026-10-01T00:00:00+05:30")
OCTOBER_END = NOVEMBER_START


class VerificationError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    check(rows, "alerts.csv contains no data rows")
    check(
        list(rows[0]) == ["Alert ID", "Application", "Severity", "Status", "Alert Time"],
        f"unexpected CSV header: {list(rows[0])}",
    )
    return rows


def moment(row: dict[str, str]) -> datetime:
    return datetime.fromisoformat(row["Alert Time"])


def between(rows: list[dict[str, str]], start: datetime, end: datetime) -> list[dict[str, str]]:
    return [row for row in rows if start <= moment(row) < end]


def counts_by_app(rows: list[dict[str, str]], apps: dict[str, str], unknown: str) -> dict[str, int]:
    counts = Counter(apps.get(row["Application"], unknown) for row in rows)
    return {name: counts.get(name, 0) for name in ("Payments", "Auth", unknown)}


def verify(directory: Path, quiet: bool = False) -> dict[str, Any]:
    rows = load_rows(directory / "alerts.csv")
    expected = json.loads((directory / "expected.json").read_text(encoding="utf-8"))

    apps: dict[str, str] = expected["applications"]
    unknown: str = expected["unknown_bucket"]
    active_statuses = set(expected["active_statuses"])

    october = between(rows, OCTOBER_START, OCTOBER_END)
    november = between(rows, NOVEMBER_START, NOVEMBER_END)
    october_by_app = counts_by_app(october, apps, unknown)
    november_by_app = counts_by_app(november, apps, unknown)
    critical = [row for row in november if row["Severity"] == "CRITICAL"]
    delta_total = len(november) - len(october)
    delta_pct = round(delta_total / len(october) * 100, 2) if october else None

    computed = {
        "november_total": len(november),
        "november_critical": len(critical),
        "november_critical_by_app": counts_by_app(critical, apps, unknown),
        "october_total": len(october),
        "delta_total": delta_total,
        "delta_pct": delta_pct,
        "november_by_app": november_by_app,
        "october_by_app": october_by_app,
        "contribution_per_app": {
            name: november_by_app[name] - october_by_app[name]
            for name in ("Payments", "Auth", unknown)
        },
        "november_active": len([row for row in november if row["Status"] in active_statuses]),
        "november_closed": len([row for row in november if row["Status"] == "CLOSED"]),
    }

    # 1. Independent recomputation must equal the shipped expectations.
    for name, value in computed.items():
        check(
            expected.get(name) == value,
            f"expected.json {name}={expected.get(name)!r} != recomputed {value!r}",
        )
    # 2. The shipped expectations must equal the task-file contract.
    for name, value in CONTRACT.items():
        check(
            expected.get(name) == value,
            f"expected.json {name}={expected.get(name)!r} != contract {value!r}",
        )

    # 3. Row-level facts the contract implies.
    ids = [row["Alert ID"] for row in rows]
    check(ids == [f"{n:04d}" for n in range(1, 11)], f"unexpected alert ids: {ids}")
    check(ids[0] == "0001" and isinstance(ids[0], str), "leading zero id is not text")
    check(
        [row["Alert ID"] for row in november] == [f"{n:04d}" for n in range(4, 10)],
        "November rows are not 0004..0009",
    )
    check(
        [row["Alert ID"] for row in october] == ["0001", "0002", "0003"],
        "October rows are not 0001..0003",
    )
    boundary = next(row for row in rows if row["Alert ID"] == "0010")
    check(moment(boundary) == NOVEMBER_END, "0010 is not exactly on the December boundary")
    check(boundary not in november, "0010 leaked into November")
    check(
        expected.get("excluded_from_november") == ["0010"],
        "expected.json must record 0010 as excluded from November",
    )

    # 4. Manifest hashes must describe the shipped files.
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        csv_hash = hashlib.sha256((directory / "alerts.csv").read_bytes()).hexdigest()
        check(manifest["csv_sha256"] == csv_hash, "manifest csv_sha256 does not match alerts.csv")
        expected_hash = hashlib.sha256(
            (directory / "expected.json").read_bytes()
        ).hexdigest()
        check(
            manifest["expected_sha256"] == expected_hash,
            "manifest expected_sha256 does not match expected.json",
        )

    if not quiet:
        for name in CONTRACT:
            rendered = json.dumps(computed[name], separators=(",", ":"))
            print(f"{name}={rendered}")
        print("0010_excluded_from_november=true")

    print(
        f"OK: {len(CONTRACT)} expected values match the independent CSV recomputation "
        f"({len(rows)} rows, {len(november)} in November)"
    )
    return computed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the deterministic alert fixture")
    parser.add_argument("--dir", type=Path, default=HERE, help="fixture directory")
    parser.add_argument("--quiet", action="store_true", help="print only the summary")
    args = parser.parse_args(argv)

    try:
        verify(args.dir, quiet=args.quiet)
    except VerificationError as exc:
        print(f"FAIL: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
