"""Polynomial equation systems: exact bounded-degree Nullstellensatz certificates."""

from __future__ import annotations

import math
from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.frozen_core.lean_emitter import poly_to_lean
from mathfax_agent.frozen_core.mathir_compiler import (
    CompiledProblem,
    p_clear,
    p_degree,
    p_from_json,
    p_json,
    p_scale,
)
from mathfax_agent.sandbox import rust_worker

ENGINE = "ALGEBRAIC_IDEAL_GROBNER"


def refute(cp: CompiledProblem, max_degree: int = 3) -> EngineOutcome:
    """Find a_i with sum(a_i f_i) = 1; Lean then derives N = 0 in a characteristic-zero ring."""
    n = len(cp.var_names)
    names = list(cp.var_names)
    atoms = cp.atoms()
    if any(a.rel != "==" for a in atoms):
        return EngineOutcome("REJECTED", ENGINE, detail="the ideal engine takes equations only")
    polys = [p_clear(a.poly)[0] for a in atoms]
    out = rust_worker.call("nullstellensatz", {"nvars": n, "equalities": [p_json(p) for p in polys],
                                               "max_degree": max_degree}, timeout_s=90)
    if out.get("status") != "CERTIFIED":
        return EngineOutcome("NOT_FOUND", ENGINE, detail=f"no cofactors up to degree {max_degree}")
    cofactors = [p_from_json(c, n) for c in out["cofactors"]]
    scale = math.lcm(*(p_clear(c)[1] for c in cofactors))
    scaled = [p_scale(c, Fraction(scale)) for c in cofactors]
    identity = " + ".join(f"({poly_to_lean(a, names)}) * ({poly_to_lean(f, names)})"
                          for a, f in zip(scaled, polys, strict=True) if a)
    hyps = " ".join(f"h{k}" for k in range(len(atoms)))
    used = ", ".join(f"h{k}" for k, a in enumerate(scaled) if a)
    body = "\n".join([
        f"intro R _ _ {' '.join(names)} {hyps}",
        f"have key : ({scale} : R) = {identity} := by grind",
        f"have z : ({scale} : R) = 0 := by rw [key, {used}]; grind",
        f"have := (IsCharP.ofNat_eq_zero_iff (α := R) 0 {scale}).mp z",
        "omega",
    ])
    if scale == 1:
        body = "\n".join([
            f"intro R _ _ {' '.join(names)} {hyps}",
            f"have key : (2 : R) = (2 : R) * ({identity}) := by grind",
            f"have z : (2 : R) = 0 := by rw [key, {used}]; grind",
            "have := (IsCharP.ofNat_eq_zero_iff (α := R) 0 2).mp z",
            "omega",
        ])
    candidate = Candidate(
        "NullstellensatzGrobnerCert", "dual", body,
        evidence={"checker": "nullstellensatz", "nvars": n, "equalities": [p_json(p) for p in polys],
                  "cofactors": out["cofactors"]},
        extra={"characteristic": 0, "cofactor_degree": int(out["degree"])},
        describes=f"1 lies in the ideal (cofactor degree {out['degree']})", predicate={"kind": "empty"})
    return EngineOutcome("CANDIDATE", ENGINE, (candidate,), detail="exact Nullstellensatz identity",
                         diagnostics={"cofactor_degree": float(max(p_degree(c) for c in cofactors))})
