"""Fully determined linear systems, broken checker binaries, retry after an error, and compiled reflection."""

from __future__ import annotations

import json
import os

import pytest
from click.testing import CliRunner
from test_web_api_and_sse import approval, client_for, post, wait

from mathfax_agent.cli import main
from mathfax_agent.consistency import certificate_admitter
from mathfax_agent.frozen_core import axiom_auditor
from mathfax_agent.sandbox import lean_worker, rust_worker
from mathfax_agent.schemas.errors import ProviderError, ToolchainError
from mathfax_agent.schemas.trust_tiers import TrustTier


def system(constraints: list[str], names=("x",)) -> dict:
    return {"spec_id": "linear", "problem_class": "INTEGER_SYSTEM",
            "symbols": [{"name": n, "sort": "Int"} for n in names],
            "constraints": [{"axiom_id": f"c{i}", "expr": c} for i, c in enumerate(constraints)],
            "sanity_cases": [{"case_id": f"s{i}", "expected_satisfies": False,
                              "assignment": dict.fromkeys(names, 100 + i)} for i in range(3)]}


LINEAR = [
    (["x + 1 == 3"], ("x",), 0, "x=2"), (["2*x == 8"], ("x",), 0, "x=4"), (["2*x == 7"], ("x",), 2, ""),
    (["x + y == 10", "x - y == 4"], ("x", "y"), 0, "x=7, y=3"),
    (["x + y == 10", "x + y == 11"], ("x", "y"), 2, ""),
]


@pytest.mark.parametrize("constraints,names,code,witness", LINEAR)
def test_systems_with_no_free_variable_are_decided(tmp_path, constraints, names, code, witness) -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["run", "--spec", json.dumps(system(constraints, names)), "--workspace",
                                  str(tmp_path / "w"), "--budget-usd", "0", "--provider", "scripted",
                                  "--approve-spec"])
    assert result.exit_code == code, result.output
    client = client_for(tmp_path / "projects")
    payload = {"directive": json.dumps(system(constraints, names)), "fields": {"budget_usd": 0}}
    card = post(client, "/api/v1/plan", payload)
    wait(client, post(client, "/api/v1/runs", approval(card, payload), 202)["run_id"])
    view = client.get(f"/api/v1/projects/{card['project_id']}").json()
    assert view["exit_code"] == code, view["note"]
    if witness:
        found = view["certificates"][0]["witness"]["assignment"]
        assert ", ".join(f"{k}={v}" for k, v in found.items()) == witness


@pytest.mark.parametrize("variable", ["MATHFAX_CORE_CLI", "MATHFAX_LEAN"])
@pytest.mark.parametrize("path", ["/bin/false", "/nonexistent/checker"])
def test_a_broken_override_halts_with_exit_7(tmp_path, monkeypatch, variable, path) -> None:
    monkeypatch.setenv(variable, path)
    result = CliRunner().invoke(main, ["run", "--spec", json.dumps(system(["x == 1"])), "--workspace",
                                       str(tmp_path / "w"), "--budget-usd", "0", "--provider", "scripted"])
    assert result.exit_code == 7 and "FATAL_TOOLCHAIN_HALT" in result.output, result.output
    assert not (tmp_path / "w").exists()
    client = client_for(tmp_path / "projects")
    refused = post(client, "/api/v1/plan", {"directive": json.dumps(system(["x == 1"]))}, 409)
    assert (refused["error"], refused["exit_code"]) == ("FATAL_TOOLCHAIN_HALT", 7)
    assert client.get("/api/v1/projects").json() == []
    report = CliRunner().invoke(main, ["capabilities", "--json"])
    key = "rust_core" if variable == "MATHFAX_CORE_CLI" else "lean"
    assert json.loads(report.output)["tools"][key].startswith("UNAVAILABLE")


def test_a_runtime_that_dies_is_not_a_mathematical_answer(tmp_path, monkeypatch) -> None:
    fake = tmp_path / "mathfax_core_cli"
    fake.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo "mathfax_core_cli 9"; exit 0; fi\nexit 70\n')
    os.chmod(fake, 0o755)
    monkeypatch.setenv("MATHFAX_CORE_CLI", str(fake))
    with pytest.raises(ToolchainError):
        rust_worker.call("farkas_verify", {"a": [], "b": [], "y": []})


def test_a_rejected_request_is_an_error_answer_not_a_halt() -> None:
    assert rust_worker.call("no_such_command", {})["status"] == "ERROR"


class NoKey:
    def complete(self, *args, **kwargs) -> str:
        raise ProviderError("PROVIDER_AUTH_FAILED", "no API key")


class Draft:
    def complete(self, *args, **kwargs) -> str:
        return json.dumps({
            "spec_id": "root", "problem_class": "INTEGER_SYSTEM", "claim_shape": "EXISTS",
            "symbols": [{"name": "x", "sort": "Int"}], "constraints": [{"axiom_id": "a", "expr": "x^2 == 49"}],
            "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": v == 7, "assignment": {"x": v}}
                             for i, v in enumerate((7, 3, 4))]})


REQUEST = "Find an integer x whose square is 49."


def test_a_run_that_failed_before_formalising_can_simply_be_run_again(tmp_path, monkeypatch) -> None:
    from mathfax_agent.control import live_pipeline
    arguments = ["run", "--spec", REQUEST, "--workspace", str(tmp_path / "w"), "--budget-usd", "0.5"]
    real = live_pipeline.start_run
    provider = {"now": NoKey()}
    monkeypatch.setattr("mathfax_agent.cli.start_run", lambda *a, **k: real(*a, provider_factory=lambda *_:
                                                                           provider["now"], **k))
    first = CliRunner().invoke(main, arguments)
    assert first.exit_code == 1 and "PROVIDER_AUTH_FAILED" in first.output
    status = CliRunner().invoke(main, ["audit", "--workspace", str(tmp_path / "w")])
    assert status.exit_code == 1 and "ERRORED_UNSEALED" in status.output
    shown = CliRunner().invoke(main, ["status", "--workspace", str(tmp_path / "w")])
    assert "verdict=ERRORED_UNSEALED reason=PROVIDER_AUTH_FAILED" in shown.output, shown.output
    provider["now"] = Draft()
    second = CliRunner().invoke(main, arguments)
    assert "PAUSED_AWAITING_SPEC_APPROVAL" in second.output, second.output
    third = CliRunner().invoke(main, arguments)
    assert third.exit_code == 1 and "already holds a run" in third.output


def test_a_failed_plan_leaves_no_project_and_a_failed_start_is_reused(tmp_path) -> None:
    provider = {"now": NoKey()}
    client = client_for(tmp_path, provider_factory=lambda *_: provider["now"])
    assert post(client, "/api/v1/plan", {"directive": REQUEST}, 422)["error"] == "PROVIDER_AUTH_FAILED"
    assert client.get("/api/v1/projects").json() == []
    first = post(client, "/api/v1/runs", {"directive": REQUEST}, 202)
    wait(client, first["run_id"])
    assert client.get(f"/api/v1/projects/{first['project_id']}").json()["status"] == "ERRORED_UNSEALED"
    provider["now"] = Draft()
    second = post(client, "/api/v1/runs", {"directive": REQUEST}, 202)
    wait(client, second["run_id"])
    assert second["project_id"] == first["project_id"]
    view = client.get(f"/api/v1/projects/{first['project_id']}").json()
    assert view["status"] == "PAUSED_AWAITING_SPEC_APPROVAL" and len(client.get("/api/v1/projects").json()) == 1


@pytest.mark.parametrize("source", [
    "example : 2 + 2 = 4 := by decide +native", "example : 2 + 2 = 4 := by decide + native",
    "example : 2 + 2 = 4 := by\n  decide\n    +native", "example : 2 + 2 = 4 := by decide +«native»",
    "example : 2 + 2 = 4 := by decide (config := { native := true })",
    "example : 2 + 2 = 4 := by decide (native /- hidden -/ := true)",
])
def test_compiled_evaluation_is_banned_however_it_is_written(source) -> None:
    result = lean_worker.verify("theorem t" + source.removeprefix("example"), ("t",))
    assert not result.ok and result.banned


def test_ordinary_names_containing_native_are_not_banned() -> None:
    assert not lean_worker.banned_constructs("theorem nativeness : alternative + nativeValue = 1 := by sorry_free")


@pytest.mark.parametrize("axiom", ["Lean.ofReduceBool", "Lean.trustCompiler", "t._native.decide.ax_1"])
def test_no_certificate_class_may_rest_on_compiled_reflection(axiom) -> None:
    result = lean_worker.LeanResult(True, (), {"t": ("propext", axiom)})
    verdict = axiom_auditor.audit(result, "t")
    assert verdict.tier is TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER
    assert certificate_admitter.REFLECTION_CERT_KINDS == frozenset()
    assert certificate_admitter._unpermitted_reflection("LratUnsatCert", verdict)
