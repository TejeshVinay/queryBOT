"""Compare stored QueryBOT artifacts to reference SQL without using a model as judge."""
import argparse
import json
import math
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent


def value_matches(expected, actual):
    if isinstance(expected, int):
        return expected == actual
    if isinstance(expected, (float, int)) and isinstance(actual, (float, int)):
        return math.isclose(expected, actual, abs_tol=0.00500001, rel_tol=1e-9)
    return expected == actual


def compare(expected, actual, ordered):
    if len(expected) != len(actual):
        return False
    if not ordered:
        expected = sorted(expected, key=lambda row: tuple(str(x) for x in row))
        actual = sorted(actual, key=lambda row: tuple(str(x) for x in row))
    return all(len(left) == len(right) and all(value_matches(x, y) for x, y in zip(left, right))
               for left, right in zip(expected, actual))


def evaluate(db, case, record, mapping):
    expected = db.execute(case["sql"]).fetchall()
    assert expected and compare(expected, record["expected"], case.get("ordered"))
    result = record["response"]
    artifacts = record["artifacts"]
    report = {"id": case["id"], "status": result.get("status"), "elapsed_ms": result.get("elapsed_ms"),
              "reference_rows": len(expected), "result_match": False,
              "queries": [], "answer": result.get("content"), "error": result.get("error")}
    for i, artifact in enumerate(artifacts):
        sql = artifact["sql"]
        report["queries"].append({"sql": sql, "columns": artifact["columns"], "rows": artifact["row_count"]})
        if artifact.get("truncated") or artifact["row_count"] != len(artifact["rows"]):
            continue
        if mapping and i != mapping["query"]:
            continue
        rows = artifact["rows"]
        if mapping:
            rows = [[row[j] for j in mapping["columns"]] for row in rows]
            if case["id"] == "cohorts":
                # The prompt asks to include 2024. Compare that slice and record the wider scope.
                report["all_cohort_rows"] = len(rows)
                rows = [row for row in rows if str(row[0]).startswith("2024-")]
                report["highest_2024_retention"] = max(rows, key=lambda row: row[1]) if rows else None
            if mapping.get("labels"):
                for row in rows:
                    for column, labels in mapping["labels"].items():
                        index = int(column)
                        row[index] = labels.get(str(row[index]), row[index])
            if mapping.get("percent"):
                for row in rows:
                    row[1] /= 100
        report["compared_rows"] = len(rows)
        if compare(expected, rows, case.get("ordered")):
            if case["id"] == "shipping":
                count = db.execute("""SELECT count(DISTINCT SalesOrderID) FROM [Sales.SalesOrderHeader]
                    WHERE OrderDate >= '2024-01-01' AND OrderDate < '2025-01-01'""").fetchone()[0]
                memberships = sum(row[2] for row in expected)
                totals = (count, memberships, memberships - count)
                report["shipping_totals"] = totals
                if not any(not a.get("truncated") and len(a["rows"]) == 1 and
                           tuple(a["rows"][0][:3]) == totals for a in artifacts):
                    continue
            report.update(result_match=True, matched_query=i)
    return report


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("records", type=Path)
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    mappings = json.loads(args.mapping.read_text(encoding="utf8")) if args.mapping else {}
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf8"))
    reports = []
    with sqlite3.connect((ROOT.parents[1] / "adventureworks.sqlite").as_uri() + "?mode=ro", uri=True) as db:
        for case in cases:
            key = case["id"]
            path = args.records / (key + ".json")
            if not path.exists():
                continue
            record = json.loads(path.read_text(encoding="utf8"))
            report = evaluate(db, case, record, mappings.get(key))
            reports.append(report)
            print(key, report["status"], "MATCH" if report["result_match"] else "UNVERIFIED",
                  report.get("compared_rows", 0), "/", report["reference_rows"], "rows")
    print(sum(r["result_match"] for r in reports), "/", len(reports), "cases matched")
    if args.report:
        args.report.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf8")


if __name__ == "__main__":
    run()
