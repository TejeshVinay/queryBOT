"""Smoke test the real ASGI HTTP server against an initialized fixture database."""
import json
import os
import socket
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from threading import Thread

import httpx
import pytest
import uvicorn
import yaml
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.agent.gateway import ModelResponse, ScriptedGateway, ToolCall
from app.db import get_engine
from app.main import create_app
from app.persistence.models import Source
from tests.support import BACKEND_ROOT


@contextmanager
def running_server(app):
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            worker.join(timeout=5)
        assert not worker.is_alive()


def test_http_startup_and_readiness(migrated_settings):
    with running_server(create_app(migrated_settings)) as url:
        with httpx.Client(base_url=url, timeout=3, trust_env=False) as client:
            assert client.get("/api/healthz").json() == {"status": "ok"}
            readiness = client.get("/api/readyz")
            assert readiness.status_code == 200
            assert readiness.json()["db"] == "ok"


@pytest.mark.skipif(os.getenv("QB_RUN_BROWSER_FLOW") != "1", reason="requires an installed Playwright Chromium and a built frontend")
def test_browser_investigation_exports_and_grouping_workflow(migrated_settings, seed, tmp_path, monkeypatch):
    frontend = BACKEND_ROOT.parent / "frontend"
    database = tmp_path / "alerts.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, account TEXT)")
        connection.executemany("INSERT INTO alerts VALUES (?, ?)", [(1, "A"), (2, "A"), (3, "A"), (4, None)])
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(database), "fixture_only": True}}}), encoding="utf-8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config), "frontend_dist": str(frontend / "dist"),
        "openrouter_api_key": SecretStr("browser-fixture"), "openrouter_model": "browser-fixture"})
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("count", "execute_sql", json.dumps({
        "source_id": str(seed.source_active), "sql": "SELECT count(*) AS total FROM alerts"})),)),
        ModelResponse("There are four alerts.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    with running_server(create_app(settings)) as url:
        run = subprocess.run(["node", str(frontend / "tests" / "browser-flow.cjs"), url,
                              str(seed.workspace_a), str(seed.source_active)], capture_output=True, encoding="utf-8", errors="replace",
                             timeout=60, cwd=frontend, check=False)
    assert run.returncode == 0, run.stderr
