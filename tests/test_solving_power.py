"""Modular proofs for any modulus, pruned search, track sharing, the closing reserve and cost accounting."""

from __future__ import annotations

import json
import random
import re

import pytest
from click.testing import CliRunner

from mathfax_agent.cli import main
from mathfax_agent.composition import probe_executor
from mathfax_agent.composition.engines import integer
from mathfax_agent.control import deepseek_provider
from mathfax_agent.control.live_pipeline import RunOptions, start_run
from mathfax_agent.docs_writer.math_dossier import _audit_table
from mathfax_agent.governance import primal_dual_engine as search
from mathfax_agent.governance.budget_governor import ROLE_CERTIFY, BudgetGovernor
from mathfax_agent.governance.mome_archive import Archive
from mathfax_agent.governance.primal_dual_engine import p_impossible
from mathfax_agent.schemas.control_contracts import MetaControllerState
from mathfax_agent.storage.state_db import StateDB


def system(constraints: list[str], names: str) -> str:
    return json.dumps({
        "spec_id": "s", "problem_class": "INTEGER_SYSTEM", "symbols": [{"name": n, "sort": "Int"} for n in names],
        "constraints": [{"axiom_id": f"c{i}", "expr": c} for i, c in enumerate(constraints)],
        "sanity_cases": [{"case_id": f"k{i}", "expected_satisfies": False,
                          "assignment": dict.fromkeys(names, 1000 + i)} for i in range(3)]})


def run(tmp_path, constraints: list[str], names: str, budget: float = 0.0):
    return start_run(system(constraints, names), tmp_path / "w",
                     RunOptions(budget_usd=budget, provider="scripted"), approve=True)


@pytest.mark.parametrize("constraint,names", [
    ("x^2 + y^2 + z^2 == 8*k + 7", "xyzk"),
    ("x^3 + y^3 + z^3 == 9*k + 4", "xyzk"),
    ("x^4 + y^4 == 16*k + 7", "xyk"),
    ("x^2 == 12*y + 2", "xy"),
    ("2*x + 4*y == 3", "xy"),
])
def test_impossibility_modulo_any_small_modulus_is_certified_for_free(tmp_path, constraint, names) -> None:
    result = run(tmp_path, [constraint], names)
    assert (result.verdict, result.cycles, result.settled_usd) == ("DEFINITIVE_INFEASIBILITY_CERTIFIED", 0, 0.0)
    assert result.exit_code == 2


@pytest.mark.parametrize("text,modulus", [("x^2 % 8 != 3", 8), ("x^3 % 9 != 3", 9), ("x^4 % 16 != 2", 16),
                                          ("(x^2 + 1) % 12 != 0", 12)])
def test_a_conjectured_congruence_is_proved_for_a_composite_modulus(tmp_path, text, modulus) -> None:
    from mathfax_agent.frozen_core.mathir_compiler import compile_problem
    from mathfax_agent.schemas.mathir import MathProblemSpec
    cp = compile_problem(MathProblemSpec.model_validate_json(system(["x == y"], "xy")))
    execution = probe_executor.conjecture(cp, text, probe_executor.Knowledge())
    candidate = execution.outcomes[0].candidates[0]
    assert candidate.evidence["modulus"] == modulus
    false = probe_executor.conjecture(cp, "x^2 % 8 == 1", probe_executor.Knowledge())
    assert false.outcomes[0].status == "REJECTED"


def test_a_box_larger_than_the_budget_is_searched_when_cuts_prune_it(tmp_path) -> None:
    bounds = [f"{v} {op} {b}" for v in "xyzw" for op, b in ((">=", 1), ("<=", 100))]
    result = run(tmp_path, ["x^2 + y^2 == 3*(z^2 + w^2 + 1)", "z^2 + w^2 == 11*u", "x < y", "z < w", *bounds],
                 "xyzwu")
    assert result.verdict == "CERTIFIED_MODEL_FOUND" and result.settled_usd == 0.0
    found = next(c for c in result.certificates if c.cert_kind == "ExactAlgebraicWitnessCert").witness["assignment"]
    x, y, z, w, u = (int(found[v]) for v in "xyzwu")
    assert x * x + y * y == 3 * (z * z + w * w + 1) and z * z + w * w == 11 * u and x < y and z < w


def test_the_primal_track_keeps_a_share_while_impossibility_is_only_moderately_likely() -> None:
    from mathfax_agent.frozen_core.mathir_compiler import compile_problem
    from mathfax_agent.schemas.mathir import MathProblemSpec
    table = search.strategies(compile_problem(MathProblemSpec.model_validate_json(system(["x == y"], "xy"))))
    nodes = {s.node_id: search.new_node(s) for s in table}
    state = MetaControllerState(log_odds_imp=0.5, active_mode="MODE_DUAL_OBSTRUCTION")
    assert 0.5 < p_impossible(state.log_odds_imp) < 0.8
    tracks = []
    for cycle in range(1, 41):
        chosen = search.select_node(nodes, table, state, Archive(()), random.Random(cycle))
        node = nodes[chosen.node_id]
        nodes[chosen.node_id] = node.model_copy(update={"visits": node.visits + 1})
        tracks.append(chosen.track)
    assert "PRIMAL" in tracks[:2] and tracks.count("PRIMAL") >= 5
    certain = MetaControllerState(log_odds_imp=3.0, active_mode="MODE_DUAL_OBSTRUCTION")
    assert search.choose_track(certain, random.Random(1)) == "DUAL"


def test_a_necessary_condition_does_not_argue_for_impossibility() -> None:
    assert "dual_lemma" not in search.SHIFT


def test_the_closing_reserve_funds_one_more_cycle_before_the_checkpoint(tmp_path) -> None:
    events: list[dict] = []
    result = start_run(system(["x^2 - 61*y^2 == 1", "y >= 1", "y <= 50", "x >= 1", "x <= 60"], "xy"),
                       tmp_path / "w", RunOptions(budget_usd=0.012, provider="scripted", max_cycles=40),
                       approve=True, on_event=events.append)
    db = StateDB(tmp_path / "w", read_only=True)
    try:
        roles = [r["payload"].get("role") for r in db.billing_rows() if r["payload"].get("kind") == "SETTLE"]
    finally:
        db.close()
    assert result.verdict == "BUDGET_EXHAUSTED_CHECKPOINTED" and "closing reserve" in result.message
    assert [e["type"] for e in events].count("closing_reserve") == 1
    assert roles[-1] == ROLE_CERTIFY and roles.count(ROLE_CERTIFY) >= 1
    assert 0.012 * 0.875 < result.settled_usd <= 0.012 + 1e-9  # the reserve was really used, the cap never passed


def test_reconciled_holds_are_listed_so_that_the_cost_column_adds_up(tmp_path) -> None:
    db = StateDB(tmp_path)
    try:
        governor = BudgetGovernor(db, 1.0)
        for cycle, amount in ((1, 0.0123456), (2, 0.0000014), (2, 0.0000014)):
            governor.settle(amount, "SEARCH", "m", cycle, usage={"prompt_tokens": 1, "completion_tokens": 1})
        governor.hold(0.0300007, "SEARCH", "m", 3)
        BudgetGovernor(db, 1.0)  # the interrupted hold is booked at its worst case
        table = _audit_table(db)
        total = db.billing_total_usd()
    finally:
        db.close()
    assert "Reconciled worst-case holds | 1 |" in table
    column = [float(line.rsplit("|", 2)[-2]) for line in table.splitlines() if re.match(r"\| [0-9R]", line)]
    assert round(sum(column), 6) == round(total, 6)


def test_the_reasoning_call_has_room_for_reasoning_and_answer() -> None:
    assert deepseek_provider.STAGE_A_MAX_TOKENS >= 16384
    assert deepseek_provider.STAGE_A_RETRY_MAX_TOKENS > deepseek_provider.STAGE_A_MAX_TOKENS


def test_a_point_witness_is_not_described_as_a_family(tmp_path) -> None:
    runner = CliRunner()
    out = runner.invoke(main, ["run", "--spec", system(["2*x == 8"], "x"), "--workspace", str(tmp_path / "w"),
                               "--budget-usd", "0", "--provider", "scripted", "--approve-spec"])
    assert out.exit_code == 0, out.output
    db = StateDB(tmp_path / "w", read_only=True)
    try:
        predicates = [json.loads(r["canonical_predicate_jcs"])
                      for r in db.conn.execute("SELECT * FROM cross_track_cuts")]
    finally:
        db.close()
    assert [p["witness_kind"] for p in predicates if p["kind"] == "model_exists"] == ["integer_point"]
    assert integer.MAX_RESIDUE_CASES >= 12**3
