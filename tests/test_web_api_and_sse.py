"""The web service end to end with the offline provider or a mock transport: no network, no spend."""

from __future__ import annotations

import io
import json
import re
import sqlite3
import zipfile
from pathlib import Path

import httpx
import pytest
import specs
from click.testing import CliRunner
from fastapi.testclient import TestClient

from mathfax_agent.cli import main
from mathfax_agent.control.deepseek_provider import LazyDeepSeek
from mathfax_agent.control.llm_two_stage import ScriptedProvider, default_move
from mathfax_agent.service.config import ServerConfig
from mathfax_agent.service.sse_v2 import EventBroker
from mathfax_agent.web.app import CSP, create_app

BASE = "http://127.0.0.1:8000"


def client_for(projects: Path, **config) -> TestClient:
    config.setdefault("provider", "scripted")
    config.setdefault("max_run_usd", 1.0)
    return TestClient(create_app(ServerConfig(projects, **config)), base_url=BASE)


def body(spec: dict, **fields) -> dict:
    return {"directive": json.dumps(spec), "fields": {"budget_usd": 0.5, **fields}}


def post(client: TestClient, path: str, payload: dict | None = None, status: int = 200) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code == status, f"{path}: {response.status_code} {response.text}"
    return response.json()


def wait(client: TestClient, run_id: str) -> None:
    client.app.state.runs.wait(run_id)
    assert not client.app.state.runs.is_alive(run_id)


def events(client: TestClient, run_id: str, last: int | None = None) -> list[tuple[int, str, dict]]:
    headers = {} if last is None else {"Last-Event-ID": str(last)}
    response = client.get(f"/api/v1/runs/{run_id}/events", headers=headers)
    assert response.status_code == 200, response.text
    found = re.findall(r"id: (\d+)\nevent: (\w+)\ndata: (.*)\n\n", response.text)
    return [(int(i), kind, json.loads(data)) for i, kind, data in found]


def approval(card: dict, payload: dict) -> dict:
    return {**payload, "project_id": card["project_id"], "spec_digest": card["spec_digest"],
            "assumptions_digest": card["assumptions_digest"]}


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    """One planned, approved and certified infeasibility, shared by the read-only tests."""
    client = client_for(tmp_path_factory.mktemp("web") / "projects")
    payload = body(specs.QUARTIC)
    card = post(client, "/api/v1/plan", payload)
    run = post(client, "/api/v1/runs", approval(card, payload), 202)
    wait(client, run["run_id"])
    return client, card, run


def test_headers_static_files_and_favicon(tmp_path) -> None:
    client = client_for(tmp_path)
    for path in ("/", "/app.js", "/styles.css", "/mathfax-emblem.svg", "/favicon.svg", "/favicon-32x32.png",
                 "/favicon.ico", "/vendor/katex/katex.min.js", "/vendor/marked.min.js", "/api/v1/capabilities"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["content-security-policy"] == CSP, path
        assert response.headers["x-content-type-options"] == "nosniff"
    assert "unsafe" not in CSP and "http" not in CSP
    caps = client.get("/api/v1/capabilities").json()
    assert caps["max_run_usd"] == 1.0 and len(caps["frozen_core_merkle"]) == 64


def test_only_this_page_may_ask_for_work(tmp_path) -> None:
    client = client_for(tmp_path)
    assert client.get("/api/v1/projects", headers={"Host": "evil.example"}).status_code == 403
    blocked = client.post("/api/v1/plan", json=body(specs.QUARTIC), headers={"Origin": "http://evil.example"})
    assert blocked.status_code == 403 and client.get("/api/v1/projects").json() == []


@pytest.mark.parametrize("path", ["/api/v1/plan", "/api/v1/runs"])
@pytest.mark.parametrize("directive", ["Write a recipe for sourdough bread", "", "x\x00 == 1"])
def test_preflight_refuses_at_zero_cost_and_creates_nothing(tmp_path, path, directive) -> None:
    client = client_for(tmp_path)
    result = post(client, path, {"directive": directive})
    assert (result["refused"], result["reason_code"], result["exit_code"]) == (True, "PREFLIGHT_REFUSED", 5)
    assert result["spent_usd"] == 0.0 and client.get("/api/v1/projects").json() == []


def test_a_directive_is_never_read_as_a_server_file(tmp_path) -> None:
    secret = tmp_path / "spec_1.json"
    secret.write_text(json.dumps(specs.QUARTIC))
    client = client_for(tmp_path / "projects")
    result = post(client, "/api/v1/plan", {"directive": str(secret)})
    assert result["refused"] and client.get("/api/v1/projects").json() == []


def test_plan_formalises_and_checks_but_never_searches(tmp_path) -> None:
    client = client_for(tmp_path)
    card = post(client, "/api/v1/plan", body(specs.QUARTIC))
    assert card["passed"] and card["status"] == "PAUSED_AWAITING_SPEC_APPROVAL"
    assert card["spec_digest"] and card["assumptions_digest"] and "theorem" not in card["primal_goal"]
    assert [c["id"] for c in card["constraints"]] == ["curve", "product"] and "{x}^{4}" in card["constraints"][0]["tex"]
    view = client.get(f"/api/v1/projects/{card['project_id']}").json()
    assert (view["cycles"], view["certificates"], view["locked"], view["settled_usd"]) == (0, [], False, 0)
    frontier = client.get(f"/api/v1/projects/{card['project_id']}/frontier").json()
    assert frontier["nodes"] == [] and frontier["billing"] == []
    workspace = client.app.state.store.workspace(card["project_id"])
    assert not (workspace / "certificates").exists() or not list((workspace / "certificates").iterdir())


def test_drifting_formalisation_is_rejected_and_cannot_be_approved(tmp_path) -> None:
    client = client_for(tmp_path)
    payload = body(specs.NAT_DRIFT)
    card = post(client, "/api/v1/plan", payload)
    assert not card["passed"] and card["spec_digest"] is None
    assert card["reason_code"] == "AUTOFORMALIZATION_REJECTED" and card["spent_usd"] == 0
    assert "NAT_SUB_TRUNCATION" in {f["code"] for f in card["findings"]}
    refused = post(client, "/api/v1/runs", {**payload, "project_id": card["project_id"], "spec_digest": "a" * 64,
                                            "assumptions_digest": "b" * 64}, 409)
    assert refused["error"] == "NOT_AWAITING_APPROVAL"


def test_approval_is_bound_to_the_reviewed_digests(tmp_path) -> None:
    client = client_for(tmp_path)
    payload = body(specs.QUARTIC)
    card = post(client, "/api/v1/plan", payload)
    base = {**payload, "project_id": card["project_id"]}
    assert post(client, "/api/v1/runs", base, 400)["error"] == "SPEC_DIGEST_REQUIRED"
    wrong = {**approval(card, payload), "spec_digest": "0" * 64}
    assert post(client, "/api/v1/runs", wrong, 409)["error"] == "SPEC_DIGEST_MISMATCH"
    for edited in (body(specs.QUARTIC, budget_usd=0.4), body(specs.PUTINAR), body(specs.QUARTIC, recon_max_n=5)):
        assert post(client, "/api/v1/runs", approval(card, edited), 409)["error"] == "SPEC_DIGEST_MISMATCH"
    post(client, f"/api/v1/plan/{card['project_id']}/invalidate")
    stale = post(client, "/api/v1/runs", approval(card, payload), 409)
    assert stale["error"] == "SPEC_DIGEST_INVALIDATED"
    assert client.get(f"/api/v1/plan/{card['project_id']}").json()["spec_digest"] is None


def test_an_approved_run_certifies_and_seals(solved) -> None:
    client, card, _ = solved
    view = client.get(f"/api/v1/projects/{card['project_id']}").json()
    assert (view["status"], view["exit_code"], view["group"]) == (
        "DEFINITIVE_INFEASIBILITY_CERTIFIED", 2, "INFEASIBILITY_PROOF")
    dossier = client.get(f"/api/v1/projects/{card['project_id']}/dossier").json()
    assert dossier["seal_ok"] and dossier["locked"]
    assert dossier["certificates"][0]["tier"] == "TIER_1_LEAN_KERNEL" and dossier["certificates"][0]["lean_source"]
    for replay, status in ((False, "SEALS_OK"), (True, "VERIFIED")):
        assert post(client, f"/api/v1/projects/{card['project_id']}/audit", {"replay": replay})["status"] == status


def test_stream_is_replayable_and_ends_exactly_once(solved) -> None:
    client, card, run = solved
    all_events = events(client, run["run_id"])
    ids = [i for i, _, _ in all_events]
    assert ids == list(range(1, len(ids) + 1))
    assert [k for _, k, _ in all_events].count("run_completed") == 1 and all_events[-1][1] == "run_completed"
    assert all(d["run_id"] == run["run_id"] and d["id"] == i for i, _, d in all_events)
    assert [i for i, _, _ in events(client, run["run_id"], last=ids[2])] == ids[3:]
    assert events(client, run["run_id"], last=ids[-1]) == []
    kinds = {k for _, k, _ in all_events}
    assert {"state", "step_log", "telemetry", "certificate"} <= kinds
    headers = client.get(f"/api/v1/runs/{run['run_id']}/events").headers
    assert headers["x-accel-buffering"] == "no" and "no-transform" in headers["cache-control"]
    log = client.get(f"/api/v1/projects/{card['project_id']}/log").json()
    searched = [(e["run_id"], e["id"]) for e in log if e["run_id"] == run["run_id"]]
    assert searched == [(run["run_id"], i) for i, k, _ in all_events if k == "step_log"]
    planned = log[:len(log) - len(searched)]  # the planning steps stay in the log, so a reload still shows them
    assert planned[0]["stage"] == "INIT" and len({e["run_id"] for e in planned}) == 1
    assert client.get("/api/v1/runs/r-000000000000/events").status_code == 404


def test_broker_closes_an_orphaned_run_and_accepts_nothing_after_it(tmp_path) -> None:
    broker = EventBroker(tmp_path / "events.db")
    broker.publish("r-a", "step_log", {"text": "one"})

    async def drain() -> str:
        return "".join([chunk async for chunk in broker.stream("r-a", poll_secs=0.001, is_alive=lambda: False)])

    import asyncio

    wire = asyncio.run(drain())
    assert wire.count("event: run_failed") == 1 and "RUN_INTERRUPTED" in wire
    assert broker.publish("r-a", "step_log", {"text": "late"}) is None


def test_run_verification_stops_at_the_approval_checkpoint(tmp_path) -> None:
    client = client_for(tmp_path)
    payload = body(specs.QUARTIC)
    run = post(client, "/api/v1/runs", payload, 202)
    wait(client, run["run_id"])
    seen = events(client, run["run_id"])
    assert "spec_approval" in [k for _, k, _ in seen] and seen[-1][2]["reason_code"] != "CERTIFIED"
    card = client.get(f"/api/v1/plan/{run['project_id']}").json()
    assert card["status"] == "PAUSED_AWAITING_SPEC_APPROVAL" and card["spec_digest"]
    approved = post(client, f"/api/v1/runs/{run['run_id']}/approve", approval(card, payload), 202)
    wait(client, approved["run_id"])
    assert client.get(f"/api/v1/runs/{run['run_id']}").json()["exit_code"] == 2


@pytest.mark.parametrize("verb,reason", [("pause", "OPERATOR_PAUSED"), ("stop", "OPERATOR_STOPPED")])
def test_pause_and_stop_leave_a_resumable_checkpoint(tmp_path, verb, reason) -> None:
    holder: dict = {}

    def factory(budget, _options, _emit):
        def policy(request):
            if holder.pop("armed", False):
                assert holder["client"].post(f"/api/v1/runs/{holder['run_id']}/{verb}").status_code == 202
            return default_move(request)
        return ScriptedProvider(budget, None, policy)

    client = holder["client"] = client_for(tmp_path, provider_factory=factory)
    payload = body(specs.PELL)
    card = post(client, "/api/v1/plan", payload)
    original = client.app.state.runs._on_event

    def arm(run_id, project_id, event):
        if event["type"] == "cycle_completed" and "run_id" not in holder:
            holder.update(run_id=run_id, armed=True)
        original(run_id, project_id, event)

    client.app.state.runs._on_event = arm
    run = post(client, "/api/v1/runs", approval(card, payload), 202)
    wait(client, run["run_id"])
    view = client.get(f"/api/v1/projects/{card['project_id']}").json()
    assert (view["reason_code"], view["group"], view["resumable"]) == (reason, "CHECKPOINTED", True)
    assert post(client, f"/api/v1/runs/{run['run_id']}/pause", status=409)["error"] == "RUN_NOT_RUNNING"
    client.app.state.runs._on_event = original
    raised = post(client, f"/api/v1/runs/{run['run_id']}/resume", {"budget_usd": 0.9}, 409)
    assert raised["error"] == "CAP_INCREASE_NOT_CONFIRMED"
    resumed = post(client, f"/api/v1/runs/{run['run_id']}/resume", {}, 202)
    wait(client, resumed["run_id"])
    after = client.get(f"/api/v1/projects/{card['project_id']}").json()
    assert after["cycles"] > view["cycles"] and after["reason_code"] == "OPEN_BOUNDARY_STALL"
    assert not after["resumable"]


def test_probe_is_exact_free_and_guarded(solved) -> None:
    client, card, _ = solved
    url = f"/api/v1/projects/{card['project_id']}/probe"
    result = post(client, url, {"point": {"x": "1", "y": 0}})
    assert "violates" in result["summary"] and result["spent_usd"] == 0.0
    assert {(r["constraint"], r["residual"], r["holds"]) for r in result["rows"]} == {
        ("curve", "0", True), ("product", "-3/4", False)}
    for bad in ({"point": {"x": "nan"}}, {"point": {"x": "1e999", "y": 1}}, {"point": {}}, {"n": 0}, {"n": True},
                {}, {"n": 2, "point": {"x": 1}}, {"point": {"x": "9" * 400, "y": 1}}, {"point": {"x": "1/0", "y": 1}}):
        assert post(client, url, bad, 400)["error"] == "BAD_PROBE", bad
    for raw in ('{"point": {"x": NaN, "y": 1}}', '{"point": {"x": Infinity, "y": 1}}'):
        response = client.post(url, content=raw, headers={"Content-Type": "application/json"})
        assert response.status_code == 400, response.text


def test_tampering_is_reported_and_blocks_probe_and_export(tmp_path) -> None:
    client = client_for(tmp_path)
    payload = body(specs.QUARTIC)
    card = post(client, "/api/v1/plan", payload)
    wait(client, post(client, "/api/v1/runs", approval(card, payload), 202)["run_id"])
    base = f"/api/v1/projects/{card['project_id']}"
    dossier = client.app.state.store.workspace(card["project_id"]) / "MATH_DOSSIER.md"
    dossier.write_text(dossier.read_text().replace("Mathematical dossier", "Mathematical dossieR"))
    assert post(client, f"{base}/audit", {"replay": False})["status"] == "TAMPERED"
    assert client.get(f"{base}/dossier").json()["seal_ok"] is False
    assert post(client, f"{base}/probe", {"point": {"x": 1, "y": 0}}, 409)["error"] == "AUDIT_FAILED"
    assert client.get(f"{base}/export/bundle").status_code == 409


def test_draft_projects_cannot_be_probed(tmp_path) -> None:
    client = client_for(tmp_path)
    card = post(client, "/api/v1/plan", body(specs.QUARTIC))
    refused = post(client, f"/api/v1/projects/{card['project_id']}/probe", {"point": {"x": 1, "y": 0}}, 422)
    assert refused["error"] == "NOT_PROBEABLE"


def test_export_bundle_reaudits_and_leaks_nothing(solved, tmp_path, monkeypatch) -> None:
    client, card, _ = solved
    base = f"/api/v1/projects/{card['project_id']}"
    response = client.get(f"{base}/export/bundle")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        archive.extractall(tmp_path / "bundle")
        names = set(archive.namelist())
        blob = b"".join(archive.read(n) for n in names)
    assert {"MATH_DOSSIER.md", "run_manifest.json", "state.db", "FROZEN_CORE.lock", "mathir.json",
            "lean_target.lean"} <= names
    assert str(client.app.state.store.root).encode() not in blob
    result = CliRunner().invoke(main, ["audit", "--workspace", str(tmp_path / "bundle")])
    assert result.exit_code == 0, result.output
    assert client.get(f"{base}/export/mathir").json()["spec_id"] == "quartic_circle"
    assert "namespace" in client.get(f"{base}/export/lean").text
    monkeypatch.setenv("DEEPSEEK_API_KEY", "quartic_circle")  # any bundled text standing in for a key
    assert client.get(f"{base}/export/bundle").json()["error"] == "LEAK_DETECTED"


def test_exploration_spec_is_unsealed_and_free_without_commentary(solved) -> None:
    client, card, _ = solved
    base = f"/api/v1/projects/{card['project_id']}"
    made = post(client, f"{base}/spec", {})
    assert not made["sealed"] and "UNSEALED" in made["markdown"] and made["spent_usd"] == 0.0
    assert post(client, f"{base}/audit", {"replay": False})["status"] == "SEALS_OK"
    asked = post(client, f"{base}/spec", {"commentary": True})  # the offline provider cannot write prose
    assert asked["note"].startswith("no commentary") and asked["spent_usd"] == 0.0


def test_commentary_is_billed_outside_the_sealed_ledger(tmp_path) -> None:
    def handle(_request: httpx.Request) -> httpx.Response:
        chunks = [{"choices": [{"delta": {"content": '{"commentary": "Open: nothing."}'}, "finish_reason": "stop"}]},
                  {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 40}}]
        return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n")

    def factory(budget, _options, _emit):
        return LazyDeepSeek(budget, api_key="test-key", transport=httpx.MockTransport(handle))

    client = client_for(tmp_path, provider="deepseek", provider_factory=factory)
    payload = body(specs.QUARTIC)
    card = post(client, "/api/v1/plan", payload)
    wait(client, post(client, "/api/v1/runs", approval(card, payload), 202)["run_id"])
    base = f"/api/v1/projects/{card['project_id']}"
    ledger = client.app.state.store.workspace(card["project_id"]) / "state.db"

    def head() -> tuple:
        with sqlite3.connect(ledger) as db:
            return db.execute("SELECT COUNT(*) FROM billing_hash_chain").fetchone()

    before = head()
    made = post(client, f"{base}/spec", {"commentary": True})
    assert "Model commentary (unverified, not evidence)" in made["markdown"] and made["spent_usd"] > 0
    assert head() == before and post(client, f"{base}/audit", {"replay": False})["status"] == "SEALS_OK"


def test_budget_is_clamped_to_the_server_cap_and_bad_fields_are_400(tmp_path) -> None:
    client = client_for(tmp_path, max_run_usd=0.25)
    card = post(client, "/api/v1/plan", body(specs.QUARTIC, budget_usd=50))
    assert card["request"]["fields"]["budget_usd"] == 0.25
    for fields in ({"budget_usd": -1}, {"budget_usd": "1"}, {"recon_max_n": 40}, {"task_mode": "EXTREMAL"},
                   {"paradigm_hint": "MAGIC"}):
        response = client.post("/api/v1/plan", json=body(specs.QUARTIC, **fields))
        assert response.status_code == 400, (fields, response.text)


def test_trash_undo_and_iteration_links(tmp_path) -> None:
    client = client_for(tmp_path)
    first = post(client, "/api/v1/plan", body(specs.QUARTIC))["project_id"]
    second = post(client, "/api/v1/plan", {"directive": f"@project:{first} " + json.dumps(specs.PUTINAR)})
    assert client.get(f"/api/v1/projects/{second['project_id']}").json()["parent_id"] == first
    summary = client.get(f"/api/v1/projects/{first}/summary").json()
    assert summary["tokens_used"] == 0 and any("PAUSED_AWAITING_SPEC_APPROVAL" in x for x in summary["lines"])
    assert client.delete(f"/api/v1/projects/{first}").status_code == 200
    assert [p["project_id"] for p in client.get("/api/v1/projects").json()] == [second["project_id"]]
    assert client.get(f"/api/v1/projects/{first}").status_code == 404
    post(client, f"/api/v1/projects/{first}/restore")
    assert client.get(f"/api/v1/projects/{first}").status_code == 200
    for bad in ("p-../../etc", "p-0000000000", "nothing"):
        assert client.get(f"/api/v1/projects/{bad}").status_code == 404
