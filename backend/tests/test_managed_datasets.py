import base64
import hashlib
import os
import time
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from sqlalchemy.orm import Session

from app import managed_datasets
from app.connectors.base import QueryRequest
from app.connectors.query_service import execute_scoped_query
from app.connectors.registry import ConnectorRegistry
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.main import create_app
from app.persistence.models import Source
from app.tabular_input import parse_table
from tests.support import fixture_token


CSV = b'Alert ID,Notes\r\n0001,"alpha, beta"\r\n0002,@literal\r\n'
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook(value):
    stream = BytesIO()
    book = Workbook()
    table = book.active
    table.title = "Alerts"
    table.append(["Alert ID", "Notes"])
    table.append(["0001", value])
    book.save(stream)
    book.close()
    return stream.getvalue()


def parse_fixture(input_format, payload, sheet):
    return parse_table(input_format, base64.b64encode(payload).decode(), sheet, [32, 256_000, 1_048_576, 3, 50])


def test_bounded_literal_analytical_parsers():
    assert parse_fixture("csv", CSV, None)["rows"] == [["0001", "alpha, beta"], ["0002", "@literal"]]
    assert parse_fixture("xlsx", workbook("alpha"), "Alerts")["rows"] == [["0001", "alpha"]]
    with pytest.raises(ValueError, match="literal"):
        parse_fixture("xlsx", workbook("=1+1"), "Alerts")
    with pytest.raises(ValueError, match="header"):
        parse_fixture("csv", b"ID,id\n001,004\n", None)
    with pytest.raises(ValueError, match="column count"):
        parse_fixture("csv", b"id,notes\n0001\n", None)


def test_managed_import_passes_its_own_io_and_memory_budgets(migrated_settings, monkeypatch):
    requests = []

    class IsolatedFixture:
        def __init__(self, image):
            assert image == "fixture"

        def analyze(self, code, columns, rows, **limits):
            requests.append(limits)
            assert "parse_table(*rows[0])" in code and columns == []
            format_name, encoded, sheet, _ = rows[0]
            return parse_fixture(format_name, base64.b64decode(encoded), sheet)

    monkeypatch.setattr(managed_datasets, "PythonSandbox", IsolatedFixture)
    settings = migrated_settings.model_copy(update={"python_sandbox_image": "fixture", "ingestion_worker_memory_limit": "768MB"})
    assert managed_datasets.parse_isolated(settings, CSV, "csv", None)["rows"][0][0] == "0001"
    options, = requests
    assert options["input_cap"] >= (settings.upload_max_bytes * 4) // 3
    assert options["output_cap"] == settings.worker_ipc_max_bytes and options["memory"] == "768m"


@pytest.mark.asyncio
async def test_dataset_upload_query_and_revoke(migrated_settings, seed, tmp_path, monkeypatch):
    # Emulate only the unavailable container boundary. The worker parser, database,
    # request authorization and scoped execution run on real test fixtures.
    monkeypatch.setattr(managed_datasets, "parse_isolated",
        lambda _settings, content, input_format, sheet: parse_fixture(input_format, content, sheet))
    settings = migrated_settings.model_copy(update={"data_root": str(tmp_path), "python_sandbox_image": "pinned-fixture"})
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        created = await client.post("/api/datasets?name=Fixture", content=CSV,
                                    headers={**alice, "Content-Type": "text/csv"})
        assert created.status_code == 201
        source_id = UUID(created.json()["id"])
        source_path = f"/api/sources/{source_id}/probe"
        assert (await client.post(source_path, headers=bob)).status_code == 404
        assert (await client.get("/api/datasets", headers=bob)).json()["datasets"] == []
        assert (await client.post("/api/datasets?name=Hidden", content=CSV,
                                  headers={**bob, "Content-Type": "text/csv"})).status_code == 403
        owned, = (await client.get("/api/datasets", headers=alice)).json()["datasets"]
        assert owned["sha256"] == hashlib.sha256(CSV).hexdigest()
        assert (await client.post(source_path, headers=alice)).json()["available"]
        with Session(get_engine(settings)) as session:
            request = QueryRequest(uuid4(), 'SELECT "Alert ID" FROM data ORDER BY "Alert ID"', {},
                                   time.monotonic() + 10, 20, 1000)
            result = execute_scoped_query(ConnectorRegistry(settings), scope, session, source_id, request, expected_grant_epoch=1)
            file = managed_datasets.path_for(settings, session.get(Source, source_id))
            assert result.rows == (("0001",), ("0002",)) and file.is_file()
        excel = await client.post("/api/datasets?name=Excel&sheet=Alerts", content=workbook("literal"),
                                  headers={**alice, "Content-Type": XLSX})
        assert excel.status_code == 201 and excel.json()["row_count"] == 1
        assert (await client.delete(f"/api/datasets/{source_id}", headers=alice)).status_code == 204
        assert not file.exists()
        assert (await client.post(source_path, headers=alice)).status_code == 404
    with Session(get_engine(settings)) as session:
        active_file = managed_datasets.path_for(settings, session.get(Source, UUID(excel.json()["id"])))
    abandoned = file.with_suffix(".pending")
    abandoned.write_bytes(b"orphan fixture")
    unrelated = abandoned.with_name("manual-backup.duckdb")
    unrelated.write_bytes(b"operator file")
    old = time.time() - 2 * settings.import_staging_ttl_seconds
    for path in [active_file, abandoned, unrelated]:
        os.utime(path, (old, old))
    assert managed_datasets.cleanup_orphans(settings, limit=2, apply=False) == 1
    assert abandoned.exists()
    assert managed_datasets.cleanup_orphans(settings, limit=2, apply=True) == 1
    assert not abandoned.exists() and active_file.exists() and unrelated.exists()


@pytest.mark.asyncio
async def test_upload_fails_closed_without_isolation_configuration(migrated_settings, seed):
    settings = migrated_settings.model_copy(update={"python_sandbox_image": None})
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a),
               "Content-Type": "text/csv"}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        assert (await client.post("/api/datasets?name=Unavailable", headers=headers, content=CSV)).status_code == 503


@pytest.mark.skipif(not os.getenv("QB_TEST_SANDBOX_IMAGE"), reason="requires an approved pinned local Docker image")
def test_real_container_parses_fixture_csv(migrated_settings):
    settings = migrated_settings.model_copy(update={"python_sandbox_image": os.environ["QB_TEST_SANDBOX_IMAGE"]})
    parsed = managed_datasets.parse_isolated(settings, CSV, "csv", None)
    assert parsed["rows"] == [["0001", "alpha, beta"], ["0002", "@literal"]]


@pytest.mark.skipif(not os.getenv("QB_TEST_XLSX_SANDBOX_IMAGE"), reason="requires an approved pinned Excel-capable image")
def test_real_container_parses_fixture_excel(migrated_settings):
    settings = migrated_settings.model_copy(update={"python_sandbox_image": os.environ["QB_TEST_XLSX_SANDBOX_IMAGE"]})
    parsed = managed_datasets.parse_isolated(settings, workbook("literal"), "xlsx", "Alerts")
    assert parsed["rows"] == [["0001", "literal"]]
