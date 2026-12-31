from io import BytesIO

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from app.main import create_app
from app.rule_workbooks import parse_workbook
from tests.support import fixture_token

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_office_header_mapping(settings):
    book = Workbook()
    book.active.append(["Reference", "Instructions"])
    book.active.append(["A1", "Group by account"])
    content = BytesIO()
    book.save(content)
    settings = settings.model_copy(update={"workbook_header_aliases": {
        "Reference": "grouping_id", "Instructions": "natural_language_grouping_rule"}})
    row, = parse_workbook(content.getvalue(), settings)
    assert row["fields"] == {"grouping_id": "A1", "natural_language_grouping_rule": "Group by account"}


def workbook(rule="Group alerts with the same account and channel"):
    book = Workbook()
    book.active.append(["Grouping ID", "Natural Language Grouping Rule", "Minimum Confidence Level", "Approved By"])
    book.active.append(["DEMO-01", rule, 0.9, "Example"])
    output = BytesIO()
    book.save(output)
    return output.getvalue()


@pytest.mark.asyncio
async def test_import_rule_workbook_is_literal_idempotent_and_private(migrated_settings, seed):
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a),
             "Content-Type": XLSX}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a),
           "Content-Type": XLSX}
    async with AsyncClient(transport=ASGITransport(app=create_app(migrated_settings)), base_url="http://test") as client:
        sample = await client.get("/api/rule-imports/example.xlsx", headers=alice)
        assert sample.status_code == 200
        imported_sample = await client.post("/api/rule-imports", headers=alice, content=sample.content)
        assert imported_sample.status_code == 201
        data = workbook()
        invalid = await client.post("/api/rule-imports", headers=alice, content=workbook("=1+1"))
        assert invalid.status_code == 422
        assert (await client.post("/api/rule-imports", headers=bob, content=data)).status_code == 403
        created = await client.post("/api/rule-imports", headers=alice, content=data)
        assert created.status_code == 201 and created.json()["row_count"] == 1
        retried = await client.post("/api/rule-imports", headers=alice, content=data)
        assert retried.json()["id"] == created.json()["id"]
        path = "/api/rule-imports/" + created.json()["id"]
        assert (await client.get(path, headers=bob)).status_code == 404
        row = (await client.get(path, headers=alice)).json()["rows"][0]["fields"]
        assert row["minimum_confidence_level"] == "0.9" and row["approved_by"] == "Example"
