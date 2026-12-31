"""Regression tests for main-query priority and complete analytical delivery."""
import json
import sqlite3

import pytest
from httpx import ASGITransport, AsyncClient

from app.agent.gateway import ModelError, ModelResponse, ScriptedGateway, ToolCall
from app.main import create_app
from tests.test_supervisor_workflow import alerts, headers


@pytest.fixture
def analysis_source(alerts, tmp_path):
    with sqlite3.connect(tmp_path / "alerts.sqlite") as db:
        db.execute("CREATE TABLE shipping (territory INT, category INT, orders INT, late_orders INT)")
        db.executemany("INSERT INTO shipping VALUES (?,?,?,?)", [
            (i // 4 + 1, i % 4 + 1, 580 if i < 39 else 585, 0) for i in range(40)])
        db.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO orders VALUES (?)", [(i,) for i in range(14244)])
        db.execute("CREATE TABLE suppliers (name TEXT, risk INT)")
        db.executemany("INSERT INTO suppliers VALUES (?,?)", [(f"Supplier {i}", 100 - i) for i in range(1, 13)])
        db.execute("CREATE TABLE financials (cohort TEXT, retained INT, revenue INT, cost INT)")
        db.executemany("INSERT INTO financials VALUES (?,?,?,?)", [("Jan", 1, 100, 55), ("Feb", 0, 50, None)])
    return alerts


def sql(seed, name, query, purpose="auto"):
    return ToolCall(name, "execute_sql", json.dumps({
        "source_id": str(seed.source_active), "sql": query, "purpose": purpose}))


async def run(settings, seed, monkeypatch, gateway, question, effort="quick"):
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test",
                           headers=headers(seed)) as client:
        chat = (await client.post("/api/conversations", json={"title": "Analysis"})).json()["id"]
        response = await client.post(f"/api/conversations/{chat}/turns", json={
            "message": question, "source_id": str(seed.source_active), "effort": effort})
        assert response.status_code == 200, response.text
        result = response.json()
        artifacts = {}
        for event in result["events"]:
            if event.get("artifact_id"):
                identity = event["artifact_id"]
                artifacts[identity] = (await client.get("/api/artifacts/" + identity)).json()
        return result, artifacts


@pytest.mark.asyncio
async def test_shipping_complete_table_and_checked_difference(analysis_source, seed, monkeypatch):
    gateway = ScriptedGateway([
        ModelResponse(None, (sql(seed, "groups", "SELECT territory, category, orders, late_orders FROM shipping ORDER BY 1,2"),)),
        ModelResponse(None, (sql(seed, "population", "SELECT count(*) AS overall_distinct, 0 AS overall_late_orders FROM orders"),)),
        ModelResponse("Zero late orders. 23,205 category memberships − 14,244 orders = 9,757."),
    ])
    result, artifacts = await run(analysis_source, seed, monkeypatch, gateway,
        "Show shipping delays by territory and category and compare order memberships with overall distinct orders.", "deep")
    assert result["status"] == "complete"
    assert "40 result rows" in result["content"] and "8,961" in result["content"]
    assert "9,757" not in result["content"] and "Zero late orders" in result["content"]
    main = artifacts[result["analytical_state"]["main_artifact_id"]]
    assert main["row_count"] == 40 and not main["truncated"]
    assert sum(row[2] for row in main["rows"]) == 23205
    assert sum(row[3] for row in main["rows"]) == 0
    context = str(gateway.requests[-1][0])
    assert "statistics_over_all_stored_rows" in context and "23205" in context
    assert gateway.requests[-1][1] == []


@pytest.mark.asyncio
async def test_grand_total_row_is_excluded_from_memberships(analysis_source, seed, monkeypatch):
    query = """SELECT territory, category, orders AS distinct_orders, late_orders, 0 AS is_overall FROM shipping
               UNION ALL SELECT NULL, NULL, count(*), 0, 1 FROM orders ORDER BY is_overall"""
    gateway = ScriptedGateway([ModelResponse(None, (sql(seed, "summary", query),)),
                               ModelResponse("No late orders.")])
    result, artifacts = await run(analysis_source, seed, monkeypatch, gateway,
        "Show shipping delays by territory and category and overall distinct orders.")
    assert result["status"] == "complete"
    assert "40 detail rows" in result["content"] and "8,961" in result["content"]
    assert "37,449" not in result["content"]
    assert next(iter(artifacts.values()))["row_count"] == 41
    assert "statistics_over_detail_rows_only" in str(gateway.requests[-1][0])


@pytest.mark.asyncio
async def test_missing_distinct_denominator_is_partial(analysis_source, seed, monkeypatch):
    gateway = ScriptedGateway([
        ModelResponse(None, (sql(seed, "groups", "SELECT territory, category, orders, late_orders FROM shipping"),)),
        ModelResponse("All calculations are complete."),
    ])
    result, artifacts = await run(analysis_source, seed, monkeypatch, gateway,
        "Show shipping delays by territory and category and overall distinct orders.")
    assert result["status"] == "partial" and result["analytical_state"]["missing_distinct_population"]
    assert "overall distinct count" in result["content"] and "All calculations" not in result["content"]
    assert next(iter(artifacts.values()))["row_count"] == 40


@pytest.mark.asyncio
async def test_ranked_answer_uses_first_ten_instead_of_prose_tail(analysis_source, seed, monkeypatch):
    preliminary = tuple(ToolCall(str(i), "search_schema", json.dumps({
        "source_id": str(seed.source_active), "search": f"field{i}"})) for i in range(8))
    gateway = ScriptedGateway([
        ModelResponse(None, preliminary),
        ModelResponse(None, (sql(seed, "ranking",
            "SELECT row_number() OVER (ORDER BY risk DESC) AS rank, name, risk FROM suppliers ORDER BY risk DESC"),)),
        ModelResponse("Only ranks 9–12 are available."),
    ])
    result, artifacts = await run(analysis_source, seed, monkeypatch, gateway, "Rank the top 10 suppliers by risk.")
    assert result["status"] == "complete"
    assert result["analytical_state"]["remaining"]["tools"] == 4
    assert {tool["function"]["name"] for tool in gateway.requests[1][1]} == {"execute_sql", "request_clarification"}
    assert "Only ranks" not in result["content"]
    assert [line.split("|")[2].strip() for line in result["content"].splitlines() if line.startswith("| ")][2:] == [
        f"Supplier {i}" for i in range(1, 11)]
    assert next(iter(artifacts.values()))["row_count"] == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("question,check", [
    ("Calculate retention and revenue by customer cohort.", "SELECT count(*) AS row_count FROM financials"),
    ("Calculate historical margin.", "SELECT count(*) AS unmatched_sales_lines FROM financials WHERE cost IS NULL"),
])
async def test_preliminary_results_cannot_complete_the_answer(analysis_source, seed, monkeypatch, question, check):
    gateway = ScriptedGateway([ModelResponse(None, (sql(seed, "check", check),)),
                              ModelResponse("The requested analysis is complete.")])
    result, artifacts = await run(analysis_source, seed, monkeypatch, gateway, question)
    assert result["status"] == "partial" and result["analytical_state"]["main_analysis_missing"]
    assert "preliminary" in result["content"] and "analysis is complete" not in result["content"]
    assert len(artifacts) == 1


@pytest.mark.asyncio
async def test_timeout_after_checks_publishes_partial_evidence(analysis_source, seed, monkeypatch):
    class Timeout(ScriptedGateway):
        def complete(self, *args, **kwargs):
            if self.requests:
                raise ModelError("timeout")
            return super().complete(*args, **kwargs)

    gateway = Timeout([ModelResponse(None, (sql(seed, "count", "SELECT count(*) AS row_count FROM financials"),
        sql(seed, "missing", "SELECT count(*) AS missing_costs FROM financials WHERE cost IS NULL")))])
    result, artifacts = await run(analysis_source, seed, monkeypatch, gateway, "Calculate retention and revenue by cohort.")
    assert result["status"] == "partial" and result["analytical_state"]["failure_reason"] == "model_timeout"
    assert len(artifacts) == 2 and result["analytical_state"]["main_artifact_id"] is None


@pytest.mark.asyncio
async def test_diagnostics_followed_by_actual_analyses(analysis_source, seed, monkeypatch):
    for question, query in [
        ("Calculate retention and revenue by cohort.",
         "SELECT cohort, avg(retained) AS retention, sum(revenue) AS revenue FROM financials GROUP BY cohort"),
        ("Calculate historical margin and matched revenue.",
         "SELECT sum(revenue-cost) AS margin, sum(revenue) AS matched_revenue FROM financials WHERE cost IS NOT NULL"),
    ]:
        gateway = ScriptedGateway([
            ModelResponse(None, (sql(seed, "diagnostic", "SELECT count(*) AS missing_costs FROM financials WHERE cost IS NULL"),)),
            ModelResponse(None, (sql(seed, "main", query, "answer"),)),
            ModelResponse("See the saved result."),
        ])
        result, artifacts = await run(analysis_source, seed, monkeypatch, gateway, question)
        assert result["status"] == "complete"
        assert artifacts[result["analytical_state"]["main_artifact_id"]]["sql"] == query
        assert [e["analysis_role"] for e in result["events"] if e.get("artifact_id")] == ["diagnostic", "answer"]
