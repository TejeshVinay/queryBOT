"""Opt-in browser acceptance against synthetic alerts and the configured real provider."""
import json
import os
import socket
import subprocess
import threading
import time
from dataclasses import asdict
from pathlib import Path

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles

from app.agent.gateway import OpenRouterGateway
from app.main import create_app
from app.settings import Settings
from tests.test_supervisor_workflow import alerts, headers

pytestmark = pytest.mark.skipif(os.environ.get("QB_RUN_LIVE_SUPERVISOR") != "1", reason="live browser run is opt-in")


def test_supervisor_browser(alerts, seed, tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    live = Settings()
    assert live.openrouter_api_key and live.openrouter_model
    settings = alerts.model_copy(update={"openrouter_api_key": live.openrouter_api_key,
        "openrouter_model": live.openrouter_model, "openrouter_streaming": live.openrouter_streaming,
        "openrouter_temperature": live.openrouter_temperature, "query_timeout_seconds": 15})
    trace = {"model": live.openrouter_model, "provider_calls": [], "turns": [], "records": []}
    target = Path(os.environ.get("QB_LIVE_TRACE", str(tmp_path / "trace.json")))
    original = OpenRouterGateway.complete_with_budget

    def record(self, *args, **kwargs):
        start = time.monotonic()
        entry = {}
        try:
            response = original(self, *args, **kwargs)
            entry.update(asdict(response))
            return response
        except Exception as exc:
            entry["error"] = getattr(exc, "code", type(exc).__name__)
            raise
        finally:
            entry["elapsed_ms"] = round(1000 * (time.monotonic() - start))
            trace["provider_calls"].append(entry)

    monkeypatch.setattr(OpenRouterGateway, "complete_with_budget", record)
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    build = tmp_path / "site"
    subprocess.run(["node", "node_modules/vite/bin/vite.js", "build", "--outDir", str(build)],
                   cwd=frontend, check=True, capture_output=True)
    app = create_app(settings)
    app.mount("/", StaticFiles(directory=build, html=True))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                time.sleep(.05)
            assert server.started
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
                try:
                    exercise(browser, url, seed, trace)
                    trace["status"] = "passed"
                finally:
                    browser.close()
        except Exception as exc:
            trace["status"] = "failed"
            trace["failure"] = str(exc)[:500]
            raise
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            target.write_text(json.dumps(trace, indent=2, ensure_ascii=False), encoding="utf8")


def exercise(browser, url, seed, trace):
    from playwright.sync_api import expect

    def login(user):
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(10000)
        page.goto(url)
        page.get_by_label("Access token").fill(headers(seed, user)["Authorization"].split()[1])
        page.get_by_label("Workspace ID").fill(str(seed.workspace_a))
        page.get_by_role("button", name="Connect", exact=True).click()
        page.get_by_label("Question").wait_for()
        return page

    owner, reviewer = login("alice"), login("bob")
    source = str(seed.source_active)
    base = f"/api/sources/{source}"
    policy = owner.request.put(url + base + "/grouping-review-policy", headers=headers(seed),
        data={"expected_version": 0, "reviewers": [str(seed.alice)], "approvers": [str(seed.bob)]})
    assert policy.ok
    owner.get_by_label("Investigation source").select_option(source)
    owner.get_by_label("Analysis mode").select_option("deep")

    def ask(prompt):
        start = time.monotonic()
        owner.get_by_label("Question").fill(prompt)
        with owner.expect_response(lambda r: r.url.endswith("/turns/stream"), timeout=200000) as request:
            owner.get_by_role("button", name="Send", exact=True).click()
        response = request.value
        owner.get_by_role("button", name="Send", exact=True).wait_for(timeout=200000)
        run_id = response.headers["x-run-id"]
        replay = owner.request.get(url + f"/api/investigations/{run_id}/events", headers=headers(seed))
        frames = [json.loads(line[6:]) for line in replay.text().splitlines() if line.startswith("data: ")]
        result = frames[-1].get("result", frames[-1])
        trace["turns"].append({"prompt": prompt, "elapsed_ms": round(1000 * (time.monotonic() - start)), "result": result})
        assert frames[-1]["type"] == "complete", frames[-1]
        return result

    discovery = ask("Investigate the alerts in this source. What meaningful repeated patterns could help a supervisor triage alerts together? Inspect the available data, choose the analysis and report the evidence and limitations.")
    events = discovery["events"]
    ids = [event["artifact_id"] for event in events if event.get("artifact_id")]
    assert ids
    for identity in ids:
        evidence = owner.request.get(url + "/api/artifacts/" + identity, headers=headers(seed)).json()
        trace["records"].append(evidence)
    proposal = ask("Use the evidence from this investigation to propose and preview a grouping rule for joint triage of repeated alerts. Explain your rationale and the threshold. Include a timestamp mapping for dated runs and cite the supporting artifact IDs in the rule.")
    proposals = [event["rule_proposal"] for event in proposal["events"] if event.get("rule_proposal")]
    assert proposals and proposals[-1]["exact_preview"]["status"] == "previewed"
    spec = proposals[-1]["draft"]
    assert spec["evidence_ids"], "Missing discovery evidence"
    assert spec["rationale"] and spec["timestamp_column"] == "ts"
    assert set(spec["keys"]) in ({"account"}, {"account", "severity"}) and spec["minimum_size"] == 2
    owner.get_by_role("button", name="Review proposed grouping rule").click()
    owner.get_by_role("button", name="Save rule draft").wait_for()

    def action(page, label, suffix):
        with page.expect_response(lambda r: r.url.endswith(suffix) and r.request.method == "POST") as pending:
            page.get_by_role("button", name=label, exact=True).click()
        response = pending.value
        assert response.ok, response.text()
        record = response.json()
        trace["records"].append(record)
        return record

    def submit():
        action(owner, "Save rule draft", "/grouping-rules")
        action(owner, "Validate rule", "/validate")
        owner.get_by_label("Review reason").fill("Review the observed membership and coverage")
        return action(owner, "Submit rule for approval", "/submit")

    def review(label, reason):
        reviewer.get_by_role("button", name="Reviews", exact=True).click()
        reviewer.get_by_text("Pending approval", exact=True).wait_for()
        assert reviewer.locator(".rule-review").first.get_by_text("Sample alerts", exact=True).is_visible()
        reviewer.get_by_label("Review reason").fill(reason)
        return action(reviewer, label, "/decision")

    def execute():
        owner.get_by_role("button", name="Reviews", exact=True).click()
        owner.get_by_role("button", name="Grouping Rules", exact=True).click()
        owner.get_by_label("Start inclusive").fill("2026-11-02T00:00")
        owner.get_by_label("End exclusive").fill("2026-11-05T00:00")
        run = action(owner, "Execute approved rule", "/runs")
        section = owner.get_by_role("region", name="Grouping result")
        section.get_by_text("1 unmatched alerts", exact=True).wait_for()
        section.locator("summary").first.click()
        assert [m["value"] for m in run["groups"][0]["members"]] == [2, 3]
        assert [m["value"] for m in run["unmatched_records"]] == [4]
        assert section.locator("article > ul > li").evaluate_all(
            "items => items.map(item => item.firstChild.textContent.trim())") == ["2", "3"]
        assert "4 ·" in section.inner_text()
        return run

    initial = submit()
    assert initial["validation"]["grouped"] == 5
    assert initial["evidence"]["queries"]
    assert review("Approve rule", "The checked groups match the repeated accounts")["status"] == "approved"
    assert execute()["rule"]["version"] == 1
    owner.get_by_label("Minimum members").fill("4")
    owner.get_by_label("Rule ID").fill("THRESHOLD-REVIEW")
    owner.get_by_label("Grouping columns, separated by commas").fill("account,severity")
    owner.get_by_label("Missing grouping values").select_option("exclude")
    owner.get_by_label("Business description").fill("Joint triage of repeated account alerts")
    owner.get_by_label("Table", exact=True).fill("alerts")
    owner.get_by_label("Unique record ID column").fill("id")
    owner.get_by_label("Alert timestamp column").fill("ts")
    owner.get_by_label("Business rationale").fill("Test whether a minimum of four misses known repetitions.")
    unsuitable = submit()
    assert unsuitable["validation"]["grouped"] == 0
    reviewer.get_by_role("button", name="Grouping Rules", exact=True).click()
    assert review("Request revisions", "The threshold skips both accounts. Use two.")["status"] == "revision_requested"
    owner.get_by_role("button", name="Reviews", exact=True).click()
    owner.get_by_role("button", name="Grouping Rules", exact=True).click()
    owner.get_by_role("button", name="Revise rule").click()
    owner.get_by_label("Minimum members").fill("2")
    revised = submit()
    assert revised["version"] == 2 and revised["specification"]["revision_of"] == unsuitable["id"]
    reviewer.get_by_role("button", name="Grouping Rules", exact=True).click()
    assert review("Approve rule", "The two-account comparison supports the revised threshold")["status"] == "approved"
    owner.get_by_role("button", name="Reviews", exact=True).click()
    owner.get_by_role("button", name="Grouping Rules", exact=True).click()
    expect(owner.get_by_role("button", name="Execute approved rule", exact=True)).to_have_count(2)
    owner.get_by_label("Start inclusive").fill("2026-11-02T00:00")
    owner.get_by_label("End exclusive").fill("2026-11-05T00:00")
    with owner.expect_response(lambda r: r.url.endswith("/runs") and r.request.method == "POST") as pending:
        owner.locator("article").filter(has_text="THRESHOLD-REVIEW · Version 2").get_by_role(
            "button", name="Execute approved rule").click()
    run = pending.value.json()
    trace["records"].append(run)
    assert run["rule"]["id"] == revised["id"]
    assert [m["value"] for m in run["groups"][0]["members"]] == [2, 3]
    assert [m["value"] for m in run["unmatched_records"]] == [4]
    owner.get_by_role("region", name="Grouping result").get_by_text("THRESHOLD-REVIEW · Version 2").wait_for()
    owner.get_by_role("button", name="Chat", exact=True).click()
    recall = ask("In this chat, what pattern did we find, and what threshold and validation evidence did the approved grouping rule record? Use the saved rule review and evidence only, without fresh SQL.")
    assert not any(event.get("source_execution") for event in recall["events"])
    assert any(event.get("name") == "inspect_rule_review" and event.get("status") == "success"
               for event in recall["events"])
    assert "2" in recall["content"] and "5" in recall["content"]
    owner.get_by_role("button", name="New Chat").click()
    prior = ask("What did we discuss in our previous conversation about repeated alerts and their grouping threshold? Cite the earlier investigation without fresh SQL.")
    assert prior.get("historical_references")
    assert not any(event.get("source_execution") for event in prior["events"])
