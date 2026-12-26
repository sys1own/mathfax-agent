"""Ten controller stress cases (C1-C10), crash-resume equivalence and prompt-prefix stability."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import specs
from ablation import run_ablation

from mathfax_agent.composition.engines import sos
from mathfax_agent.consistency.autoformalization_gate import run_gate
from mathfax_agent.control import context_compiler as cc
from mathfax_agent.control.deepseek_provider import load_pricing
from mathfax_agent.control.live_pipeline import RunOptions, make_provider, resume_run, start_run
from mathfax_agent.control.llm_two_stage import ScriptedProvider, default_move
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.governance import primal_dual_engine as search
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.state_db import StateDB

OPTIONS = RunOptions(budget_usd=2.0, provider="scripted")


def factory(policy, log: list | None = None):
    def build(budget, options, emit):
        def wrapped(request):
            if log is not None:
                log.append(request)
            return policy(request)

        return ScriptedProvider(budget, load_pricing(), policy=wrapped)

    return build


def move(request, **fields):
    return {**default_move(request), **fields}


def run(tmp_path, spec, policy=default_move, options=OPTIONS, log=None):
    ws = tmp_path / "ws"
    result = start_run(json.dumps(spec), ws, options, approve=True, provider_factory=factory(policy, log))
    db = StateDB(ws, read_only=True)
    return result, RunStore(db)


def family_policy(request):
    if "SYMBOLIC_FAMILY_LIFT" in request.focus["actions"]:
        return move(request, symbolic_family_expr=specs.SEMIGROUP_FAMILY)
    return default_move(request)


def test_c1_small_models_lift_to_a_parametric_family(tmp_path) -> None:
    result, store = run(tmp_path, specs.QUASIGROUP, family_policy)
    assert (result.verdict, result.exit_code, result.cycles) == ("CERTIFIED_MODEL_FOUND", 0, 1)
    orders = sorted(c.witness["order"] for c in result.certificates if c.cert_kind == "FiniteStructureWitnessCert")
    assert orders == [4, 7]
    family = result.certificates[-1]
    assert family.cert_kind == "ParameterizedFamilyWitnessCert"
    assert family.trust_tier.value == "TIER_1_LEAN_KERNEL"
    assert store.cycles()[1][1].active_mode == "MODE_CROSS_POLLINATE_LIFT"


def test_c2_dual_lemmas_prune_the_primal_search(tmp_path) -> None:
    result, store = run(tmp_path, specs.DIOPHANTINE)
    assert (result.verdict, result.exit_code) == ("CERTIFIED_MODEL_FOUND", 0)
    assert result.settled_usd == 0.0 and result.cycles == 0
    witness = next(c for c in result.certificates if c.cert_kind == "ExactAlgebraicWitnessCert")
    assert [int(witness.witness["assignment"][v]) for v in "xyzwu"] == [3, 27, 7, 14, 35]
    cuts = [c for c in store.cuts() if c.direction == "DUAL_TO_PRIMAL_OBSTRUCTION"]
    assert cuts and all(c.source_cert_tag == 0x2F for c in cuts)
    product = 1.0
    for cut in cuts:
        product *= cut.estimated_compression_ratio
    assert product >= 1000


def test_c3_a_false_dual_conjecture_is_refuted_by_a_countermodel(tmp_path) -> None:
    def policy(request):
        if request.cycle == 1:
            return move(request, action_type="OBSTRUCTION_CONJECTURE_PROBE", conjectured_obstruction="n % 2 == 1")
        return family_policy(request)

    result, store = run(tmp_path, specs.QUASIGROUP, policy)
    cycles = store.cycles()
    assert cycles[1][2].causal_scope == "CONJECTURE_FALSIFIED_BY_COUNTERMODEL"
    assert cycles[0][1].log_odds_imp - cycles[1][1].log_odds_imp >= 0.50
    assert result.verdict == "CERTIFIED_MODEL_FOUND"


def test_c4_stuck_smt_is_resolved_by_an_explicit_instance(tmp_path) -> None:
    def policy(request):
        return move(request, symbolic_family_expr="f(t) = t^2 + 2*t")

    result, store = run(tmp_path, specs.FUNCTIONAL, policy)
    assert "[SMT_STUCK]" in store.cycles()[0][2].block_c_rendered_text
    assert (result.exit_code, result.cycles <= 2) == (0, True)
    assert result.certificates[-1].trust_tier.value == "TIER_1_LEAN_KERNEL"


def test_c5_motzkin_nonnegativity(tmp_path) -> None:
    result, _ = run(tmp_path, specs.MOTZKIN)
    assert (result.verdict, result.exit_code) == ("DEFINITIVE_INFEASIBILITY_CERTIFIED", 2)
    assert result.certificates[-1].certificate_form == "ARTIN_MULTIPLIER"


def test_c6_fractional_relaxation_fails_and_the_search_pivots_to_sat(tmp_path) -> None:
    result, store = run(tmp_path, specs.GROTZSCH)
    assert "29/10" in store.cycles()[0][2].block_c_rendered_text
    assert (result.verdict, result.exit_code) == ("DEFINITIVE_INFEASIBILITY_CERTIFIED", 2)
    assert result.certificates[-1].cert_kind == "LratUnsatCert"


def test_c7_rung_zero_and_non_entailment_stop_gaming(tmp_path) -> None:
    moves = {
        1: {"candidate_witness": {"x": "5", "y": "1", "z": "2"}},
        2: {"action_type": "OBSTRUCTION_CONJECTURE_PROBE", "conjectured_obstruction": "(2*x) % 6 == 0"},
        3: {"candidate_witness": specs.FAR_SOLUTION},
    }

    def policy(request):
        return move(request, **moves.get(request.cycle, {}))

    result, store = run(tmp_path, specs.FAR_WITNESS, policy)
    cycles = store.cycles()
    assert "violates the certified condition x % 3 == 0" in cycles[1][2].block_c_rendered_text
    assert "already entailed" in cycles[2][2].block_c_rendered_text
    assert cycles[1][0].delta_total == 0 and cycles[2][0].delta_total == 0
    assert cycles[2][1].rung0_consec_dups == 2
    assert result.verdict == "CERTIFIED_MODEL_FOUND" and result.cycles == 3


def test_c8_syntax_friction_is_quarantined(tmp_path) -> None:
    result, store = run(tmp_path, specs.PELL, lambda _r: "begin intro x, linarith end")
    assert (result.verdict, result.exit_code, result.reason_code) == ("STALLED_CIRCUIT_BREAKER", 4,
                                                                      "UNUSABLE_PROPOSALS")
    cycles = store.cycles()
    baseline = cycles[0][1].log_odds_imp
    for receipt, meta, packet in cycles[1:]:
        assert packet.causal_scope == "NUMERICAL_OR_SYNTAX_FRICTION"
        assert meta.lyapunov_counters[1] == 2 and meta.log_odds_imp == baseline and receipt.delta_total == 0
    assert not store.cuts() or all(c.direction == "DUAL_TO_PRIMAL_OBSTRUCTION" for c in store.cuts())
    assert store.get("rung0_tried") == []


def test_c9_float_trap_is_rejected_and_the_counterexample_certified(tmp_path) -> None:
    cp = run_gate(MathProblemSpec(**specs.NEAR_ZERO_QUADRATIC)).compiled
    assert not sos.refute(cp, (2, 4), multipliers=True).candidates
    result, _ = run(tmp_path, specs.NEAR_ZERO_QUADRATIC)
    assert result.exit_code == 0
    assert result.certificates[-1].witness["assignment"] == {"x": "1"}


def test_c10_open_boundary_is_reported_honestly(tmp_path) -> None:
    result, _ = run(tmp_path, specs.PELL)
    assert (result.verdict, result.exit_code) == ("INCONCLUSIVE_OPEN_BOUNDARY", 5)
    assert not any(c.cert_kind != "PartialObstructionLemma" for c in result.certificates)


class Crash(RuntimeError):
    pass


def _snapshot(ws) -> dict:
    db = StateDB(ws, read_only=True)
    tables = ("progress_ledger", "primal_dual_nodes", "cross_track_cuts", "epoch_snapshots", "mome_cvt_cells",
              "verified_lemma_pool")
    out = {t: [tuple(r) for r in db.conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in tables}
    out["certificates"] = [c.blake3_commitment for c in RunStore(db).certificates()]
    return out


def test_crash_resume_is_bit_equivalent(tmp_path) -> None:
    straight = tmp_path / "straight"
    broken = tmp_path / "broken"
    start_run(json.dumps(specs.PELL), straight, OPTIONS, approve=True, provider_factory=factory(default_move))

    def crashing(request):
        if request.cycle == 4:
            raise Crash
        return default_move(request)

    with pytest.raises(Crash):
        start_run(json.dumps(specs.PELL), broken, OPTIONS, approve=True, provider_factory=factory(crashing))
    calls: list = []
    result = resume_run(broken, provider_factory=factory(default_move, calls))
    assert result.verdict == "INCONCLUSIVE_OPEN_BOUNDARY"
    assert min(r.cycle for r in calls) == 4  # completed cycles are not bought again
    assert _snapshot(straight) == _snapshot(broken)


def test_block_a_and_b_are_byte_stable_within_an_epoch(tmp_path) -> None:
    log: list = []
    result, store = run(tmp_path, specs.PELL, log=log)
    assert result.cycles >= 6
    prefixes = {r.cycle: r.system_a for r in log}
    block_a = {p.split("=== BLOCK B")[0] for p in prefixes.values()}
    assert len(block_a) == 1
    epochs = [row[0] for row in store.db.conn.execute("SELECT rollover_cycle FROM epoch_snapshots ORDER BY 1")]
    for cycle, prefix in prefixes.items():
        start = max(e for e in epochs if e <= cycle)
        assert prefix == prefixes[start]
    assert all(b - a <= cc.ROLLOVER_K for a, b in zip(epochs, epochs[1:], strict=False))
    assert len(epochs) < len(prefixes)
    for request in log:
        a_b = request.system_a
        assert len(a_b) // 4 >= 1500  # above the provider's prefix-cache threshold
        assert "cycle=" not in a_b and "spent" not in a_b
        a, b = a_b.split("\n\n=== BLOCK B", 1)
        sizes = (cc.estimate_tokens(a), cc.estimate_tokens(b), cc.estimate_tokens(request.block_c),
                 cc.estimate_tokens(request.system_b), cc.estimate_tokens(request.stage_b_suffix))
        caps = (cc.CAP_A, cc.CAP_B, cc.CAP_C, cc.CAP_STAGE_B_A, cc.CAP_STAGE_B_C)
        assert all(s <= c for s, c in zip(sizes, caps, strict=True)), sizes
        assert sum(sizes) <= cc.CAP_TOTAL == 9950


def test_selection_is_deterministic_per_cycle() -> None:
    a = [search.cycle_rng("ab" * 32, 3).random() for _ in range(2)]
    assert a[0] == a[1] and search.cycle_rng("ab" * 32, 4).random() != a[0]


def test_scripted_provider_is_the_default_offline_factory() -> None:
    assert make_provider(None, RunOptions(provider="scripted"), lambda _e: None).name == "scripted"


def test_offline_ablation_100_seeds(tmp_path) -> None:
    """Simulated proposer (see tests/ablation.py): checks controller mechanics, not model quality."""
    report = run_ablation(tmp_path, seeds=int(os.environ.get("MATHFAX_ABLATION_SEEDS", "100")))
    out = os.environ.get("MATHFAX_ABLATION_REPORT")
    if out:
        Path(out).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    a, b = report["A"], report["B"]
    assert b["solve_rate"] >= 0.83 and b["solve_rate"] - a["solve_rate"] >= 0.33
    joint = report["jointly_solved"]
    assert joint["median_cycles_B"] <= 0.55 * joint["median_cycles_A"]
    assert b["usd_per_certified_verdict"] <= 0.15
    assert b["usd_per_certified_verdict"] <= 0.65 * a["usd_per_certified_verdict"]
    assert all(report[arm]["false_certifications"] == 0 for arm in ("A", "A_PRIME", "B"))


def test_prefix_cache_model_over_ten_cycles(tmp_path) -> None:
    """Modeled 64-token prefix cache over a long open-boundary run; the live figure is measured separately."""
    result, store = run(tmp_path, specs.PELL)
    rows = [r["payload"]["usage"] for r in store.db.billing_rows()
            if r["payload"].get("settled") and r["payload"].get("usage")]
    assert result.cycles >= 8
    ratio = sum(u["cached_tokens"] for u in rows) / sum(u["prompt_tokens"] for u in rows)
    assert ratio >= 0.78, ratio
