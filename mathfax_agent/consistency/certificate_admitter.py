"""The only path from a candidate to a certificate: kernel replay, independent evidence replay, eight gates, seal."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate
from mathfax_agent.composition.engines import coloring, finite_model, integer
from mathfax_agent.composition.lemma_wiring import THEOREM, assemble, goal_statement, target_body
from mathfax_agent.frozen_core import axiom_auditor, epistemic_gates
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_add, p_const, p_from_json, p_mul
from mathfax_agent.sandbox import lean_worker, rust_worker, sat_worker
from mathfax_agent.schemas.certificates import (
    CERT_KINDS,
    BaseModelWitnessCert,
    Certificate,
    LeanReplay,
    SolverTranslationReceipt,
)
from mathfax_agent.schemas.lean_spec import LeanTargetSpec
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.schemas.trust_tiers import TrustTier
from mathfax_agent.sim import sanity_evaluator
from mathfax_agent.sim.oracle_exact_q import evaluate
from mathfax_agent.storage.sealing import SealTag, file_blake3, seal_jcs

LEAN_TIMEOUT_S = 120.0


@dataclass(frozen=True)
class Admission:
    certificate: Certificate | None
    reason: str
    lean_errors: tuple[str, ...] = ()
    gates: tuple[epistemic_gates.GateResult, ...] = ()
    lean_ms: float = 0.0

    @property
    def admitted(self) -> bool:
        return self.certificate is not None


def commitment(cert: Certificate) -> str:
    return seal_jcs(cert.TAG, cert.model_dump(mode="json", exclude={"blake3_commitment"}))


def _lean_label(version: str) -> str:
    """"Lean (version 4.36.0, x86_64, commit ...)" shortened to "Lean (version 4.36.0)"."""
    head, cut, _ = version.partition(",")
    return f"{head})" if cut and head.count("(") > head.count(")") else head


# Certificate classes allowed to depend on Lean's compiled evaluator (and then only at Tier 2). No engine
# in this build emits such a proof, so none is listed.
REFLECTION_CERT_KINDS: frozenset[str] = frozenset()


def _unpermitted_reflection(cert_kind: str, verdict: axiom_auditor.AxiomVerdict) -> bool:
    reflected = verdict.tier is TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER
    return reflected and cert_kind not in REFLECTION_CERT_KINDS


def replay_evidence(cp: CompiledProblem, evidence: dict) -> tuple[bool, str]:
    """Re-run the independent (non-Lean) checker named by the evidence."""
    checker = evidence.get("checker")
    if checker is None:
        return True, "no side evidence"
    if checker == "lrat":
        if evidence["encoder"] == "finite_model.v1":
            enc = finite_model.encode(cp, int(evidence["order"]))
            nvars, clauses = enc.nvars, enc.clauses
        else:
            s = cp.spec.structure
            nvars, clauses = s.vertices * s.colors, coloring.clauses(s.vertices, s.colors, s.hyperedges)
        if sat_worker.file_digest(nvars, clauses) != evidence["cnf_digest"]:
            return False, "re-encoded CNF differs from the certified one"
        return sat_worker.verify_lrat_text(clauses, evidence["lrat"]), "LRAT"
    if checker == "farkas":
        out = rust_worker.call("farkas_verify", {k: evidence[k] for k in ("a", "b", "y")})
        return bool(out.get("verified")), "exact Farkas"
    if checker == "exact_sos":
        out = rust_worker.call("sos_verify", {k: evidence[k] for k in (
            "nvars", "target", "equalities", "multipliers", "blocks")})
        return bool(out.get("verified")), "exact SOS identity"
    if checker == "nullstellensatz":
        n = evidence["nvars"]
        total = {}
        for cof, eq in zip(evidence["cofactors"], evidence["equalities"], strict=True):
            total = p_add(total, p_mul(p_from_json(cof, n), p_from_json(eq, n)))
        return total == p_const(1, n), "Nullstellensatz identity"
    if checker == "krawczyk":
        out = rust_worker.call("krawczyk", {"nvars": 1, "system": [evidence["polynomial"]], "box": evidence["box"]})
        return bool(out.get("strict_interior")), "Krawczyk containment"
    return False, f"unknown checker {checker}"


def check_witness(cp: CompiledProblem, witness: dict) -> tuple[bool, int, bool]:
    """(independently satisfied, sample points checked, degenerate) by the exact reference oracle."""
    cls = cp.problem_class
    if "table" in witness:
        table, n = witness["table"], witness["order"]
        degenerate = n < 2 or len({v for row in table for v in row}) == 1
        return sanity_evaluator.check_table(cp, table, witness["constants"]), n ** 2, degenerate
    if "coloring" in witness:
        return sanity_evaluator.satisfies_case(cp, witness), len(witness["coloring"]), False
    if "assignment" in witness:
        env = {k: Fraction(v) for k, v in witness["assignment"].items()}
        degenerate = all(v == 0 for v in env.values())
        return sanity_evaluator.satisfies_case(cp, env), 1, degenerate
    if "function" in witness:
        func = sanity_evaluator.polynomial_function([Fraction(c) for c in witness["coefficients"]])
        degenerate = all(Fraction(c) == 0 for c in witness["coefficients"])
        return sanity_evaluator.check_function(cp, func), 9, degenerate
    if "modulus" in witness:
        coeffs = [[Fraction(c) for c in part] for part in witness["coefficients"]]
        checked, t = 0, witness["t0"]
        while checked < 3:
            m = int(sum(c * t**i for i, c in enumerate(witness["modulus"])))
            if m > 60 and checked:
                break
            if m <= 200:
                c1, c2, c0 = (int(sum((c * t**i for i, c in enumerate(p)), Fraction(0))) for p in coeffs)
                table = [[(c1 * a + c2 * b + c0) % m for b in range(m)] for a in range(m)]
                if not sanity_evaluator.check_table(cp, table, {}):
                    return False, checked, False
                checked += 1
            else:
                break
            t += 1
        return checked > 0, checked, False
    if "box" in witness and cls is ProblemClass.REAL_ROOT:
        lo, hi = (Fraction(x) for x in witness["box"])
        name = cp.var_names[0]
        ends = [evaluate(cp.constraints[0].ast.args[0], {name: v}) - evaluate(cp.constraints[0].ast.args[1], {name: v})
                for v in (lo, hi)]
        return ends[0] * ends[1] < 0, 2, False
    return False, 0, True


class CertificateAdmitter:
    def __init__(self, cp: CompiledProblem, target: LeanTargetSpec, spec_seal: str, init_lock_digest: str,
                 background_consistent: bool = True) -> None:
        self.cp, self.target = cp, target
        self.spec_seal, self.init_lock_digest = spec_seal, init_lock_digest
        self.background_consistent = background_consistent

    def admit(self, candidate: Candidate, seen: frozenset[str] = frozenset(),
              timeout_s: float = LEAN_TIMEOUT_S) -> Admission:
        ok, evidence_name = replay_evidence(self.cp, candidate.evidence)
        if not ok:
            return Admission(None, f"independent evidence replay failed: {evidence_name}")

        lean, tier, lean_ms, statement = None, TrustTier(candidate.tier), 0.0, candidate.describes
        source = ""
        if candidate.body:
            source = assemble(self.target, candidate)
            result = lean_worker.verify(source, (THEOREM,), timeout_s=timeout_s)
            lean_ms = result.duration_ms
            verdict = axiom_auditor.audit(result, THEOREM)
            if verdict.tier is None:
                return Admission(None, verdict.reason, result.errors, lean_ms=lean_ms)
            if _unpermitted_reflection(candidate.cert_kind, verdict):
                return Admission(None, f"{candidate.cert_kind} may not rest on compiled reflection: "
                                 f"{', '.join(verdict.axioms)}", lean_ms=lean_ms)
            lean = LeanReplay(source=source, theorem=THEOREM, axioms_used=verdict.axioms,
                              verified_kernels=result.verified_kernels, lean_version=result.lean_version)
        elif not candidate.evidence.get("checker"):
            return Admission(None, "candidate carries neither a proof nor checkable evidence")
        elif tier is TrustTier.TIER_1_LEAN_KERNEL:
            tier = TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER

        cls = CERT_KINDS[candidate.cert_kind]
        samples, degenerate, independent = 0, False, True
        if issubclass(cls, BaseModelWitnessCert):
            independent, samples, degenerate = check_witness(self.cp, candidate.witness)
            if not independent:
                return Admission(None, "the exact reference oracle rejects the witness (translation drift)",
                                 lean_ms=lean_ms)

        receipt = SolverTranslationReceipt(
            spec_seal=self.spec_seal, encoder=candidate.evidence.get("encoder", "lean_emitter.v1"),
            checker_input_sha256=candidate.evidence.get("cnf_digest") or file_blake3(source.encode("utf-8")),
            sample_points_checked=samples)
        goal = goal_statement(self.target, candidate) if candidate.body else candidate.describes
        evidence = {**candidate.evidence, "goal": candidate.goal, "goal_statement": goal,
                    "translation_receipt": receipt.model_dump(mode="json"), "predicate": candidate.predicate}
        fields = {
            "cert_id": "pending", "init_lock_digest": self.init_lock_digest, "trust_tier": tier,
            "checker_binary_id": " + ".join(x for x in (
                _lean_label(lean.lean_version) if lean else "", evidence_name if candidate.evidence.get("checker")
                else "") if x),
            "lean": lean, "evidence": evidence, **candidate.extra,
        }
        if issubclass(cls, BaseModelWitnessCert):
            fields |= {"non_degeneracy_verified": not degenerate or self._has_guard(),
                       "canonical_isomorphism_hash": candidate.isomorphism_hash, "witness": candidate.witness}
        else:
            fields |= {"scope_binding": candidate.scope, "statement": statement,
                       "minimal_conflict_axiom_ids": tuple(c.decl.axiom_id for c in self.cp.constraints),
                       "translation_receipt_digest": seal_jcs(SealTag.SOLVER_TRANSLATION_RECEIPT, receipt)}
        cert = cls(**fields)
        cert = cert.model_copy(update={"cert_id": f"{candidate.cert_kind}-{commitment(cert)[:12]}"})
        cert = cert.model_copy(update={"blake3_commitment": commitment(cert)})

        ctx = epistemic_gates.GateContext(
            init_lock_digest=self.init_lock_digest, lean_source=target_body(self.target),
            background_consistent=self.background_consistent, residual_is_exact_zero=ok and independent,
            seen_hashes=seen, degenerate=degenerate, has_nondegeneracy_guard=self._has_guard())
        gates = epistemic_gates.evaluate_all(cert, ctx)
        failed = [g for g in gates if not g.passed]
        if failed:
            return Admission(None, "; ".join(f"gate {g.gate}: {g.detail}" for g in failed), gates=gates,
                             lean_ms=lean_ms)
        return Admission(cert, "admitted", gates=gates, lean_ms=lean_ms)

    def _has_guard(self) -> bool:
        return any(c.decl.role == "NON_DEGENERACY_GUARD" for c in self.cp.constraints)

    def replay(self, cert: Certificate) -> tuple[bool, str]:
        """Offline re-verification of a stored certificate against the locked target."""
        if cert.blake3_commitment != commitment(cert):
            return False, "certificate commitment mismatch"
        if cert.init_lock_digest != self.init_lock_digest:
            return False, "certificate is bound to a different INIT_LOCK"
        ok, name = replay_evidence(self.cp, cert.evidence)
        if not ok:
            return False, f"evidence replay failed: {name}"
        if isinstance(cert, BaseModelWitnessCert) and not check_witness(self.cp, cert.witness)[0]:
            return False, "the reference oracle rejects the witness"
        if cert.lean is None:
            return cert.trust_tier is TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER, name
        expected = self._expected_statement(cert)
        if expected is None or target_body(self.target) not in cert.lean.source:
            return False, "replay source does not contain the locked target"
        if f"\ntheorem {cert.lean.theorem} : {expected} := by\n" not in cert.lean.source:
            return False, "replayed theorem is not the locked goal"
        result = lean_worker.verify(cert.lean.source, (cert.lean.theorem,), timeout_s=LEAN_TIMEOUT_S)
        verdict = axiom_auditor.audit(result, cert.lean.theorem)
        if verdict.tier is None:
            return False, f"kernel replay rejected: {verdict.reason}"
        if _unpermitted_reflection(cert.cert_kind, verdict):
            return False, "kernel replay rests on compiled reflection, which this certificate class may not use"
        if cert.trust_tier is TrustTier.TIER_1_LEAN_KERNEL and verdict.tier is not TrustTier.TIER_1_LEAN_KERNEL:
            return False, "Tier 1 claim not reproduced"
        return True, "kernel replay reproduced"

    def _expected_statement(self, cert: Certificate) -> str | None:
        """Recompute, from the certificate class alone, which statement it is allowed to have proved."""
        if isinstance(cert, BaseModelWitnessCert):
            if cert.cert_kind == "ParameterizedFamilyWitnessCert":
                return self.target.parametric_goal
            return self.target.primal_goal
        if cert.cert_kind == "PartialObstructionLemma":
            statement = cert.evidence.get("goal_statement", "")
            pred = cert.evidence.get("predicate", {})
            if pred.get("kind") == "congruence":
                built = integer.congruence_statement(self.cp, pred["lhs"], int(pred["m"]), pred["op"], int(pred["r"]))
                return built if built == statement else None
            if pred.get("kind") != "residue":
                return None
            names = list(self.cp.var_names)
            relation = "=" if pred["zero"] else "≠"
            built = (f"∀ {' '.join(f'({v} : Int)' for v in names)}, Spec.Sat {' '.join(names)} → "
                     f"{pred['var']} % {int(pred['p'])} {relation} 0")
            return built if built == statement else None
        return self.target.dual_goal or None
