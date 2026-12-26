"""Isolated real roots: exact endpoint sign change (Lean), Arb balls and a Krawczyk enclosure (Tier 2)."""

from __future__ import annotations

from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import value_hash
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_json
from mathfax_agent.sandbox import flint_arb_worker, rust_worker

ENGINE = "RIGOROUS_INTERVAL_AFFINE_DYNAMICAL"


def certify(cp: CompiledProblem) -> EngineOutcome:
    atom = cp.atoms()[0]
    if atom.rel != "==":
        return EngineOutcome("REJECTED", ENGINE, detail="a root problem is one equation")
    lo, hi = (Fraction(x) for x in cp.spec.root_box[0])
    coeffs = [str(atom.poly.get((e,), 0)) for e in range(max((m[0] for m in atom.poly), default=0) + 1)]
    kraw = rust_worker.call("krawczyk", {"nvars": 1, "system": [p_json(atom.poly)], "box": [[str(lo), str(hi)]]})
    if kraw.get("excluded"):
        return EngineOutcome("NOT_FOUND", ENGINE, detail="interval evaluation excludes a root in the box")
    if not kraw.get("strict_interior"):
        return EngineOutcome("UNKNOWN", ENGINE, detail=f"Krawczyk inconclusive: {kraw.get('error', 'no containment')}")
    balls = flint_arb_worker.evaluate_endpoints(coeffs, [str(lo), str(hi)])
    if balls.get("status") != "OK" or not balls.get("sign_change_confirmed"):
        return EngineOutcome("UNKNOWN", ENGINE, detail=f"Arb confirmation failed: {balls.get('detail', balls)}")
    candidate = Candidate(
        "IntervalKrawczykWitnessCert", "primal", "unfold Spec.PrimalGoal Spec.P\ndecide +kernel",
        tier="TIER_2_INDEPENDENT_PROOF_CHECKER",
        witness={"box": [str(lo), str(hi)], "image": kraw["image"]},
        evidence={"checker": "krawczyk", "polynomial": p_json(atom.poly), "box": [[str(lo), str(hi)]],
                  "coefficients": coeffs, "arb": {"precision_bits": balls["precision_bits"],
                                                  "evaluations": balls["evaluations"],
                                                  "sign_change_confirmed": True}},
        extra={"strict_interior_containment": True},
        isomorphism_hash=value_hash("root", [coeffs, str(lo), str(hi)]),
        describes=f"a unique root lies in [{lo}, {hi}]")
    return EngineOutcome("CANDIDATE", ENGINE, (candidate,), detail="Krawczyk containment and Arb sign change",
                         diagnostics={"contraction": float(kraw.get("contraction_upper", 0))})
