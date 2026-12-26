"""Processing log from the first moment, heartbeats, spend after every billed call, and strict inputs."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from functools import partial
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner
from test_web_api_and_sse import approval, client_for, events, post, wait

from mathfax_agent.cli import main
from mathfax_agent.control.deepseek_provider import LazyDeepSeek
from mathfax_agent.schemas.errors import ProviderError
from mathfax_agent.service import activity as activity_module
from mathfax_agent.service.activity import Activity
from mathfax_agent.storage.state_db import StateDB

SQUARE = {
    "spec_id": "root", "problem_class": "INTEGER_SYSTEM", "claim_shape": "EXISTS",
    "symbols": [{"name": "x", "sort": "Int"}], "constraints": [{"axiom_id": "a", "expr": "x^2 == 49"}],
    "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": v == 7, "assignment": {"x": v}}
                     for i, v in enumerate((7, 3, 4))]}
REQUEST = "Find an integer x whose square is 49."
SYSTEM = json.dumps({
    "spec_id": "sum", "problem_class": "INTEGER_SYSTEM",
    "symbols": [{"name": "x", "sort": "Int"}, {"name": "y", "sort": "Int"}],
    "constraints": [{"axiom_id": "a", "expr": "x + y == 10"}, {"axiom_id": "b", "expr": "x - y == 4"}],
    "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": False, "assignment": {"x": i, "y": i}}
                     for i in range(3)]})


def test_a_silent_step_beats_and_a_busy_one_does_not() -> None:
    now = [0.0]
    lines: list[tuple[str, str, dict]] = []
    activity = Activity(lambda *a: lines.append(a), interval=7.0, clock=lambda: now[0])
    activity.beat()
    assert lines == []  # no step announced yet
    activity.phase("PROPOSE", "STAGE A REASONING", "Stage A reasoning")
    now[0] = 6.9
    activity.beat()
    assert len(lines) == 1
    activity.tokens(1200)
    now[0] = 18.0
    activity.beat()
    assert lines[-1][1] == "Stage A reasoning in progress (18s elapsed, ~1,200 tokens)"
    assert lines[-1][2] == {"phase": "STAGE A REASONING", "heartbeat": True}


def reply(model: str) -> httpx.Response:
    chunks = [{"choices": [{"delta": {"content": json.dumps(SQUARE)}, "finish_reason": "stop"}]},
              {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 300}}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def test_a_billed_call_is_reported_at_once_with_heartbeats_before_it(tmp_path, monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        time.sleep(0.5)  # a slow model: the page must not sit silent
        return reply(json.loads(request.content)["model"])

    monkeypatch.setattr(activity_module, "HEARTBEAT_SECS", 0.1)
    monkeypatch.setattr("mathfax_agent.service.run_manager.LazyDeepSeek",
                        partial(LazyDeepSeek, transport=httpx.MockTransport(handler), api_key="test-key-000000"))
    client = client_for(tmp_path, provider="deepseek")
    started = post(client, "/api/v1/runs", {"directive": REQUEST}, 202)
    wait(client, started["run_id"])
    stream = events(client, started["run_id"])
    steps = [d for _, kind, d in stream if kind == "step_log"]
    assert steps[0]["stage"] == "INIT" and steps[0]["text"].startswith('Starting verification for "Find an integer')
    assert "Cap: $1.00" in steps[0]["text"]  # no cap given: the server's per-run maximum applies
    beats = [d for d in steps if d.get("heartbeat")]
    assert beats and beats[0]["phase"] == "PLANNING WITH FLASH" and "elapsed" in beats[0]["text"]
    kinds = [kind for _, kind, _ in stream]
    assert kinds.index("budget_update") < kinds.index("run_completed")
    billed = next(i for i, (_, kind, _) in enumerate(stream) if kind == "budget_update")
    spent = [d["spent_usd"] for _, kind, d in stream[:billed] if kind == "telemetry"]
    assert spent and spent[-1] > 0
    assert not any("square" in d["text"] and "{" in d["text"] for d in steps)  # no model output in the log
    ids = [i for i, _, _ in stream]
    assert ids == list(range(1, len(ids) + 1))


def test_every_slow_step_is_announced_before_it_runs(tmp_path) -> None:
    client = client_for(tmp_path)
    payload = {"directive": SYSTEM, "fields": {"budget_usd": 0.25}}
    card = post(client, "/api/v1/plan", payload)
    planned = client.get(f"/api/v1/projects/{card['project_id']}/log").json()
    assert [e["stage"] for e in planned][:2] == ["INIT", "AUDIT"]
    run = post(client, "/api/v1/runs", approval(card, payload), 202)
    wait(client, run["run_id"])
    stages = [d["stage"] for _, kind, d in events(client, run["run_id"]) if kind == "step_log"]
    assert stages[0] == "INIT" and stages.index("RECON") < stages.index("VERIFY") < stages.index("VERDICT")


@pytest.mark.parametrize("point", ['{"x": "1e999999999", "y": 1}', '{"x": 1e999, "y": 1}', '{"x": true, "y": 1}',
                                   '{"x": 7, "y": 3, "z": 1}', '{"x": "nan", "y": 1}', '{"x": null, "y": 1}'])
def test_the_command_line_and_the_web_refuse_the_same_points(tmp_path, point) -> None:
    workspace = tmp_path / "w"
    runner = CliRunner()
    made = runner.invoke(main, ["run", "--spec", SYSTEM, "--workspace", str(workspace), "--budget-usd", "0",
                                "--provider", "scripted", "--approve-spec"])
    assert made.exit_code == 0, made.output
    began = time.monotonic()
    refused = runner.invoke(main, ["probe", "--workspace", str(workspace), "--point", point])
    assert refused.exit_code == 1 and time.monotonic() - began < 30, refused.output
    client = client_for(tmp_path / "projects")
    payload = {"directive": SYSTEM, "fields": {"budget_usd": 0}}
    card = post(client, "/api/v1/plan", payload)
    wait(client, post(client, "/api/v1/runs", approval(card, payload), 202)["run_id"])
    url = f"/api/v1/projects/{card['project_id']}/probe"
    answer = client.post(url, content=f'{{"point": {point}}}', headers={"content-type": "application/json"})
    assert answer.status_code == 400, answer.text
    assert post(client, url, {"point": {"x": 7, "y": 3}})["summary"].startswith("point satisfies")


@pytest.mark.parametrize("tag", ["@project:nonexistent", "@project:p-zzzzzzzzzz", "@project:", "@project:p-0000000000"])
def test_an_unknown_project_tag_is_not_found_and_bills_nothing(tmp_path, tag) -> None:
    client = client_for(tmp_path)
    for url in ("/api/v1/plan", "/api/v1/runs"):
        post(client, url, {"directive": f"{tag} decide whether x^2 == 2 has an integer solution"}, 404)
    assert client.get("/api/v1/projects").json() == []


@pytest.mark.parametrize("source", ["missing.json", "specs/absent", "./no such.lean"])
def test_a_mistyped_specification_file_is_refused(tmp_path, source) -> None:
    out = CliRunner().invoke(main, ["run", "--spec", source, "--workspace", str(tmp_path / "w"), "--budget-usd", "0",
                                    "--provider", "scripted"])
    assert out.exit_code != 0 and "no such specification file" in out.output, out.output
    assert not (tmp_path / "w").exists()


def test_an_error_code_is_printed_once() -> None:
    error = ProviderError("PROVIDER_AUTH_FAILED", "HTTP 401")
    assert f"{error.reason_code}: {error}".count("PROVIDER_AUTH_FAILED") == 1


def test_a_new_ledger_appears_with_its_tables_already_in_it(tmp_path, monkeypatch) -> None:
    """A list request that lands while a run is starting must not find a database without tables (HTTP 500)."""
    seen = []
    link = os.link

    def checked(draft, path):
        conn = sqlite3.connect(draft)
        seen.append((Path(path).exists(), {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}))
        conn.close()
        link(draft, path)

    monkeypatch.setattr(os, "link", checked)
    StateDB(tmp_path / "w").close()
    visible_before, tables = seen[0]
    assert not visible_before and "kv_artifacts" in tables
    assert sorted(p.name for p in (tmp_path / "w").iterdir()) == ["state.db"]
    reader = StateDB(tmp_path / "w", read_only=True)
    assert reader.get("verdict") is None
    reader.close()
