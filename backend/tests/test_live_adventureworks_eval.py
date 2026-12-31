"""Opt-in evaluation. Reference SQL and expected answers never enter the agent context."""
import json
import os
from pathlib import Path
import sqlite3

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.settings import Settings
from tests.test_supervisor_workflow import alerts, headers

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluations" / "adventureworks"


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("QB_EVAL_DIR"), reason="live model evaluation is opt-in")
async def test_adventureworks_eval(alerts, seed):
    output = Path(os.environ["QB_EVAL_DIR"])
    output.mkdir(parents=True, exist_ok=True)
    snapshot = ROOT / "adventureworks.sqlite"
    cases = json.loads((DATA / "cases.json").read_text(encoding="utf8"))
    glossary = json.loads((DATA / "glossary.json").read_text(encoding="utf8"))
    with sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True) as db:
        catalog = {name: {col[1] for col in db.execute("select * from pragma_table_info(?)", (name,))}
                   for name, in db.execute("select name from sqlite_master where type in ('table','view')")}
        assert catalog == {item["table"]: set(item["columns"]) for item in glossary}
        expected = {case["id"]: db.execute(case["sql"]).fetchall() for case in cases}
    live = Settings()
    assert live.openrouter_api_key and live.openrouter_model
    Path(alerts.source_config_path).write_text(json.dumps({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(snapshot), "fixture_only": True}}}), encoding="utf8")
    settings = alerts.model_copy(update={"openrouter_api_key": live.openrouter_api_key,
        "openrouter_model": live.openrouter_model, "openrouter_streaming": live.openrouter_streaming})
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test",
                           headers=headers(seed)) as client:
        source = str(seed.source_active)
        published = await client.post(f"/api/sources/{source}/definitions", json=glossary)
        assert published.status_code == 200, published.text
        assert published.json()["published"] == sum(len(item["columns"]) + 1 for item in glossary)
        for case in cases:
            key = case["id"]
            if os.getenv("QB_EVAL_CASES") and key not in os.environ["QB_EVAL_CASES"].split(","):
                continue
            chat = (await client.post("/api/conversations", json={"title": key})).json()["id"]
            response = await client.post(f"/api/conversations/{chat}/turns", json={
                "message": case["question"], "source_id": source, "effort": "quality"})
            answer = response.json()
            history = (await client.get(f"/api/conversations/{chat}")).json()
            artifacts = [(await client.get("/api/artifacts/" + aid)).json() for aid in history["artifact_ids"]]
            record = {"case": key, "model": live.openrouter_model, "expected": expected[key],
                      "response": answer, "artifacts": artifacts, "http_status": response.status_code}
            (output / f"{key}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8")
            print(key, response.status_code, answer.get("status"), answer.get("elapsed_ms"), flush=True)
