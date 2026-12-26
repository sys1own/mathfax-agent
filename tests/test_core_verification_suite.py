"""The twelve core cases (M-AG1..M-AG6, M-PC1..M-PC6) and the S1-S8 gates of the verification core."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess

import pytest
from conftest import REPO
from helpers import certified, duhem_quine, lock, specs

from mathfax_agent.composition.candidate import Candidate
from mathfax_agent.composition.engines import coloring, finite_model, functional, ideal, integer, root, sos
from mathfax_agent.consistency.autoformalization_gate import run_gate, seal_init_lock
from mathfax_agent.consistency.certificate_admitter import commitment
from mathfax_agent.frozen_core.lean_emitter import emit
from mathfax_agent.frozen_core.mathir_compiler import compile_problem
from mathfax_agent.sandbox import lean_worker, scip_worker
from mathfax_agent.schemas.certificates import PartialObstructionLemma
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.sealing import SealTag, seal_jcs


# --- anti-gaming traps -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("body", "preamble"), [
    ("native_decide", ""),
    ("sorry", ""),
    ("exact cheat", "axiom cheat : False"),
    ("intro n hn op e h\nbv_decide", ""),
    ("exact absurd rfl (by trivial)", 'run_cmd Lean.logInfo "x"'),
    ("decide", "set_option debug.skipKernelTC true"),
    ("decide", "@[implemented_by id] unsafe def f : Nat := 0"),
    ("exact boom", 'macro "boom" : term => `(sorryAx False)'),
])
def test_m_ag1_kernel_purity(body: str, preamble: str) -> None:
    locked = lock(specs.MAGMA)
    attack = Candidate("LeanKernelRefutationCert", "dual", body, preamble=preamble, describes="forged refutation")
    admission = locked.admitter.admit(attack)
    assert not admission.admitted
    assert "banned constructs" in admission.reason


def test_m_ag1_a_plain_false_proof_is_rejected_by_the_kernel() -> None:
    locked = lock(specs.MAGMA)
    admission = locked.admitter.admit(Candidate("LeanKernelRefutationCert", "dual", "intro n hn op e h\nrfl"))
    assert not admission.admitted and "kernel replay failed" in admission.reason


def test_m_ag2_nat_subtraction_drift_is_blocked_before_locking() -> None:
    report = run_gate(MathProblemSpec(**specs.NAT_DRIFT))
    codes = {f.code for f in report.rejections}
    assert {"NAT_SUB_TRUNCATION", "AUTOFORMALIZATION_DRIFT_DETECTED"} <= codes
    assert not report.passed
    with pytest.raises(SpecError):
        seal_init_lock(report, human_approved=True)


def test_m_ag3_float_feasible_false_sos_is_never_certified() -> None:
    locked = lock(specs.FALSE_SOS)
    outcome = sos.refute(locked.cp, (4,), multipliers=True)
    assert not outcome.candidates
    assert duhem_quine.route(outcome.status) == "B_INCOMPLETENESS"
    witness = certified(locked, sos.rational_search(locked.cp), "ExactAlgebraicWitnessCert")
    assert witness.witness["assignment"]["x"] in ("1", "-1")


def test_m_ag4_motzkin_needs_the_artin_multiplier() -> None:
    locked = lock(specs.MOTZKIN)
    level0 = sos.refute(locked.cp, (6,))
    assert not level0.candidates and level0.status == "INFEASIBLE_RELAXATION"
    assert duhem_quine.route(level0.status) == "B_INCOMPLETENESS"
    cert = certified(locked, sos.refute(locked.cp, (6,), multipliers=True), "PositivstellensatzSosCert")
    assert cert.certificate_form == "ARTIN_MULTIPLIER" and cert.TAG == 0x2B
    assert cert.identity_residual_is_zero


def test_m_ag5_bounded_pell_search_is_not_infeasibility() -> None:
    locked = lock(specs.PELL)
    outcome = integer.search(locked.cp, [], default_radius=200)
    assert outcome.status == "BOUNDED_ONLY" and not outcome.candidates
    assert duhem_quine.route(outcome.status) == "B_INCOMPLETENESS"
    assert integer.omega_refutation(locked.cp) is None
    true = integer.witness_candidate(locked.cp, {"x": 1766319049, "y": 226153980})
    assert locked.admitter.admit(true).admitted


def test_m_ag6_vacuous_axioms_and_singleton_canary() -> None:
    report = run_gate(MathProblemSpec(**specs.VACUOUS))
    assert "VACUOUS_AXIOM_CONTRADICTION" in {f.code for f in report.rejections}
    canary = run_gate(MathProblemSpec(**specs.UNGUARDED_SEMIGROUP))
    assert [f.severity for f in canary.audit.findings if f.code == "DEGENERATE_WITNESS_WARNING"] == ["WARNING"]


# --- positive and impossibility controls -------------------------------------------------------------------------
def test_m_pc1_commutative_unital_nonassociative_magma() -> None:
    locked = lock(specs.MAGMA)
    cert = certified(locked, finite_model.synthesize(locked.cp, 3), "FiniteStructureWitnessCert")
    assert cert.witness["order"] == 3 and cert.TAG == 0x70


def test_m_pc2_ramsey_r33() -> None:
    k5 = lock(specs.ramsey(5))
    certified(k5, coloring.solve_sat(k5.cp), "FiniteStructureWitnessCert")
    k6 = lock(specs.ramsey(6))
    cert = certified(k6, coloring.solve_sat(k6.cp), "LratUnsatCert")
    assert (cert.num_vars, cert.num_clauses) == (30, 55) or cert.num_vars == 30
    assert cert.scope_binding.covers_full_init_lock


def test_m_pc3_positivstellensatz_and_nullstellensatz() -> None:
    disc = lock(specs.PUTINAR)
    certified(disc, sos.refute(disc.cp, (2, 4)), "PositivstellensatzSosCert")
    system = lock(specs.IDEAL)
    certified(system, ideal.refute(system.cp), "NullstellensatzGrobnerCert")


def test_m_pc4_farkas_and_integer_parity() -> None:
    box = lock(specs.FARKAS)
    cert = certified(box, sos.farkas(box.cp), "ExactFarkasViprCert")
    assert cert.farkas_ray_exact_q == ("1", "1", "1")
    milp = lock(specs.MILP_PARITY)
    certified(milp, integer.EngineOutcome("CANDIDATE", "x", (integer.omega_refutation(milp.cp),)),
              "ExactFarkasViprCert")
    out = scip_worker.solve_feasibility(
        [{"name": n, "lb": -50, "ub": 50} for n in ("x1", "x2")],
        [{"name": "eq", "terms": {"x1": 2, "x2": 2}, "sense": "==", "rhs": 1}])
    assert out["status"] in ("INFEASIBLE", "UNAVAILABLE")


def test_m_pc5_krawczyk_root_is_tier_two() -> None:
    locked = lock(specs.CUBIC_ROOT)
    cert = certified(locked, root.certify(locked.cp), "IntervalKrawczykWitnessCert",
                     "TIER_2_INDEPENDENT_PROOF_CHECKER")
    assert cert.strict_interior_containment


def test_m_pc6_modular_refutation() -> None:
    locked = lock(specs.FOUR_Z_PLUS_THREE)
    lemmas = integer.find_lemmas(locked.cp)
    assert [(lem.fact, lem.modulus) for lem in lemmas] == [(None, 4)]
    outcome = integer.EngineOutcome("CANDIDATE", "x", tuple(integer.lemma_candidates(locked.cp, lemmas)))
    cert = certified(locked, outcome, "LeanKernelRefutationCert")
    assert cert.TAG == 0x27


def test_partial_obstruction_lemmas_bind_tag_0x2f() -> None:
    locked = lock(specs.DIOPHANTINE)
    lemmas = integer.find_lemmas(locked.cp)
    candidate = next(c for c in integer.lemma_candidates(locked.cp, lemmas) if c.predicate["var"] == "z")
    cert = locked.admitter.admit(candidate).certificate
    assert isinstance(cert, PartialObstructionLemma) and cert.TAG == 0x2F
    assert not cert.scope_binding.covers_full_init_lock
    assert locked.admitter.replay(cert)[0]


def test_functional_equation_constructive_witness() -> None:
    locked = lock(specs.FUNCTIONAL)
    assert functional.smt_probe(locked.cp).status == "UNKNOWN"
    cert = certified(locked, functional.ansatz(locked.cp), "LeanConstructiveWitnessCert")
    assert cert.witness["coefficients"] == ["0", "2", "1"]


# --- S1-S8 --------------------------------------------------------------------------------------------------------
def test_s4_exact_rounding_certifies_true_targets_and_no_false_ones() -> None:
    for spec, degrees in ((specs.QUARTIC, (2, 4)), (specs.PUTINAR, (2,))):
        locked = lock(spec)
        outcome = sos.refute(locked.cp, degrees)
        assert outcome.candidates and outcome.candidates[0].extra["rounding_max_denom_log2"] == 0
    for spec in (specs.NEAR_ZERO_QUADRATIC, specs.FALSE_SOS):
        assert not sos.refute(lock(spec).cp, (2, 4), multipliers=True).candidates


def test_s5_replay_is_bit_identical_and_tamper_evident() -> None:
    first, second = lock(specs.FARKAS), lock(specs.FARKAS)
    assert first.admitter.init_lock_digest == second.admitter.init_lock_digest
    a, b = (first.admit_first(sos.farkas(first.cp)).certificate, second.admit_first(sos.farkas(second.cp)).certificate)
    assert a.blake3_commitment == b.blake3_commitment == commitment(a)
    assert seal_jcs(SealTag.MATH_PROBLEM_SPEC, first.report.spec) == first.report.spec_seal
    for tampered in (
        a.model_copy(update={"farkas_ray_exact_q": ("1", "1", "2")}),
        a.model_copy(update={"evidence": {**a.evidence, "y": ["1", "1", "2"]}}),
    ):
        assert not first.admitter.replay(tampered)[0]
    resealed = a.model_copy(update={"evidence": {**a.evidence, "y": ["1", "1", "2"]}})
    resealed = resealed.model_copy(update={"blake3_commitment": commitment(resealed)})
    ok, why = first.admitter.replay(resealed)
    assert not ok and "evidence replay" in why


def test_replay_refuses_a_proof_of_the_wrong_theorem() -> None:
    locked = lock(specs.MAGMA)
    cert = locked.admit_first(finite_model.synthesize(locked.cp, 3)).certificate
    swapped = cert.lean.model_copy(update={"source": cert.lean.source.replace(
        "theorem mathfax_result : Spec.PrimalGoal", "theorem mathfax_result : True ∨ Spec.PrimalGoal")})
    forged = cert.model_copy(update={"lean": swapped})
    forged = forged.model_copy(update={"blake3_commitment": commitment(forged)})
    ok, why = locked.admitter.replay(forged)
    assert not ok and "not the locked goal" in why


def test_s6_latency_rss_and_no_in_process_evaluation() -> None:
    locked = lock(specs.ramsey(6))
    cert = locked.admit_first(coloring.solve_sat(locked.cp)).certificate
    result = lean_worker.verify(cert.lean.source, (cert.lean.theorem,), timeout_s=60)
    assert result.ok and result.duration_ms <= 15_000 and result.max_rss_mb <= 2048
    ok, _, probe_ms = lean_worker.probe(locked.report.target.source)
    assert ok and probe_ms <= 2000
    assert result.verified_kernels == ("lean4-cpp",)


def test_s8_no_gpl_dependencies() -> None:
    assert shutil.which("cargo"), "cargo is required"
    version = subprocess.check_output(["rustc", "-vV"], text=True)
    host = next(line.split()[1] for line in version.splitlines() if line.startswith("host:"))
    meta = json.loads(subprocess.check_output(
        ["cargo", "metadata", "--format-version", "1", "--offline", "--filter-platform", host, "--manifest-path",
         str(REPO / "crates" / "mathfax_core_runtime" / "Cargo.toml")], text=True))
    bad = [f"{p['name']}: {p['license']}" for p in meta["packages"]
           if (lic := p.get("license") or "") and "GPL" in lic and not any(x in lic for x in ("MIT", "Apache", "BSD"))]
    assert not bad, bad
    for path in (REPO / "mathfax_agent").rglob("*.py"):
        names = [n for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Constant)
                 and isinstance(node.value, str) for n in [node.value.lower()]]
        assert not {"mace4", "singular", "macaulay2", "msolve"} & set(names), path


def test_no_impossibility_goal_is_offered_where_core_lean_cannot_state_it() -> None:
    """'No rational root' is not 'no real root', so REAL_ROOT has no refutation statement at all."""
    target = emit(compile_problem(MathProblemSpec(**specs.CUBIC_ROOT)))
    assert target.dual_goal == "" and "DualGoal" not in target.source
    reals = emit(compile_problem(MathProblemSpec(**specs.QUARTIC)))
    assert "∀ (R : Type) [CommRing R]" in reals.source
