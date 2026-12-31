"""Opt-in representative AdventureWorks checks, using only the local read-only snapshot."""
import json
import os
from pathlib import Path
import sqlite3
import time

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.agent.answer_coverage import partition_rows
from app.settings import Settings
from tests.test_supervisor_workflow import alerts, headers

pytestmark = pytest.mark.skipif(os.getenv("QB_RUN_LIVE_ANALYSIS") != "1", reason="real model evaluation is opt-in")

CASES = {
    "shipping": (
        "Show shipping delays for 2024 orders by territory and product category. Count distinct orders in each group, "
        "late orders shipped after the due date, and overall distinct orders. Explain membership overlap.",
        """SELECT h.TerritoryID, s.ProductCategoryID, count(DISTINCT h.SalesOrderID),
           count(DISTINCT CASE WHEN h.ShipDate > h.DueDate THEN h.SalesOrderID END)
           FROM "Sales.SalesOrderHeader" h JOIN "Sales.SalesOrderDetail" d USING(SalesOrderID)
           JOIN "Production.Product" p USING(ProductID) JOIN "Production.ProductSubcategory" s USING(ProductSubcategoryID)
           WHERE h.OrderDate >= '2024-01-01' AND h.OrderDate < '2025-01-01' GROUP BY 1,2"""),
    "supplier": (
        "Rank the top 10 suppliers by risk, defined here as largest average product lead time. Show company name and "
        "average lead time, breaking ties by supplier ID ascending.",
        """SELECT v.Name, avg(p.AverageLeadTime) FROM "Purchasing.ProductVendor" p
           JOIN "Purchasing.Vendor" v USING(BusinessEntityID) GROUP BY v.BusinessEntityID,v.Name
           ORDER BY 2 DESC,v.BusinessEntityID LIMIT 10"""),
    "cohorts": (
        "Calculate retention and revenue by customer cohort. Cohort is the month of the customer's first order in "
        "their entire history. Include the 2024 cohorts. Retention is the fraction of customers buying again in the "
        "following calendar month. Revenue is the sum of order subtotals in that following month.",
        """WITH first_order AS (SELECT CustomerID, min(OrderDate) AS first_date FROM "Sales.SalesOrderHeader" GROUP BY 1),
           cohorts AS (SELECT CustomerID, substr(first_date,1,7) AS month FROM first_order WHERE first_date LIKE '2024%')
           SELECT month, count(DISTINCT h.CustomerID)*1.0/count(DISTINCT c.CustomerID), coalesce(sum(h.SubTotal),0)
           FROM cohorts c LEFT JOIN "Sales.SalesOrderHeader" h ON h.CustomerID=c.CustomerID
           AND substr(h.OrderDate,1,7) = strftime('%Y-%m',date(c.month||'-01','+1 month')) GROUP BY month ORDER BY month"""),
    "margin": (
        "Calculate historical gross margin for 2024 sales lines. Use LineTotal less OrderQty times historical StandardCost "
        "on the order date, inclusive effective dates, null end means still effective. Exclude unmatched lines from both "
        "revenue and cost. Report matched revenue, gross profit, margin percent and unmatched sales lines.",
        """SELECT sum(CASE WHEN c.ProductID IS NOT NULL THEN d.LineTotal END),
           sum(d.LineTotal-d.OrderQty*c.StandardCost),count(*)-count(c.ProductID)
           FROM "Sales.SalesOrderHeader" h JOIN "Sales.SalesOrderDetail" d USING(SalesOrderID)
           LEFT JOIN "Production.ProductCostHistory" c ON c.ProductID=d.ProductID AND c.StartDate<=h.OrderDate
           AND (c.EndDate IS NULL OR c.EndDate>=h.OrderDate)
           WHERE h.OrderDate>='2024-01-01' AND h.OrderDate<'2025-01-01'"""),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(CASES))
async def test_live_analysis_delivery(case, alerts, seed, tmp_path):
    path = Path(__file__).resolve().parents[2] / "adventureworks.sqlite"
    if not path.is_file():
        pytest.skip("requires the local AdventureWorks snapshot")
    prompt, reference = CASES[case]
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as database:
        expected = database.execute(reference).fetchall()
    live = Settings()
    assert live.openrouter_api_key and live.openrouter_model
    config = Path(alerts.source_config_path)
    config.write_text(json.dumps({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(path), "fixture_only": True}}}), encoding="utf8")
    settings = alerts.model_copy(update={"openrouter_api_key": live.openrouter_api_key,
        "openrouter_model": live.openrouter_model, "openrouter_streaming": live.openrouter_streaming,
        "query_timeout_seconds": 15})
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test",
                           headers=headers(seed)) as client:
        chat = (await client.post("/api/conversations", json={"title": case})).json()["id"]
        start = time.monotonic()
        response = await client.post(f"/api/conversations/{chat}/turns", json={
            "message": prompt, "source_id": str(seed.source_active), "effort": "deep" if case == "shipping" else "quick"})
        result = response.json()
        identity = result.get("analytical_state", {}).get("main_artifact_id")
        artifact = (await client.get("/api/artifacts/" + identity)).json() if identity else {}
        record = {"model": live.openrouter_model, "question": prompt, "reference_sql": reference,
                  "elapsed_ms": round(1000 * (time.monotonic() - start)), "result": result, "artifact": artifact}
        output = Path(os.getenv("QB_ANALYSIS_TRACE_DIR", str(tmp_path))) / f"{case}.json"
        output.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8")
        assert result.get("status") == "complete" and identity
        assert not artifact["truncated"]
        rows = artifact["rows"]
        if case == "shipping":
            rows, totals = partition_rows(artifact["columns"], rows)
            if totals:
                assert len(totals) == 1 and 14244 in totals[0]
            assert len(rows) == len(expected) == 40
            assert all(row[next(i for i, c in enumerate(artifact["columns"]) if "late" in c.lower())] == 0 for row in rows)
            assert any(sum(r[i] for r in rows) == 23205 for i, name in enumerate(artifact["columns"])
                       if "order" in name.lower() and all(type(r[i]) == int for r in rows))
            assert "8,961" in result["content"] and "9,757" not in result["content"]
        elif case == "supplier":
            assert all(name in result["content"] for name, _ in expected)
        elif case == "cohorts":
            assert len(rows) == len(expected)
            for row, (_, retention, revenue) in zip(rows, expected):
                assert any(value == pytest.approx(revenue, abs=0.01) for value in row)
                assert any(value == pytest.approx(retention, abs=.0001) or value == pytest.approx(retention*100, abs=.01)
                           for value in row)
        else:
            revenue, profit, missing = expected[0]
            assert missing == 45 and len(rows) == 1
            assert all(any(value == pytest.approx(target, abs=.01) for value in rows[0])
                       for target in (revenue, profit, missing, profit/revenue*100))
