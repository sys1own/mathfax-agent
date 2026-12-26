"""Zero-token checks on a finished run: exact evaluation of a point, a small order, or a family instance.

A probe is a convenience check. It never creates a certificate and never changes the workspace.
"""

from __future__ import annotations

import json
from fractions import Fraction

from mathfax_agent.composition.engines import coloring, finite_model
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.schemas.certificates import BaseModelWitnessCert, Certificate
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.sim import sanity_evaluator

MAX_FAMILY_ORDER = 200


def probe_point(cp: CompiledProblem, point_json: str) -> str:
    try:
        point = json.loads(point_json)
        if not isinstance(point, dict):
            raise SpecError("--point must be a JSON object")
        if cp.problem_class is ProblemClass.HYPERGRAPH_COLORING:
            s = cp.spec.structure
            colors = [int(x) for x in point["coloring"]]
            ok = len(colors) == s.vertices and coloring.is_proper(colors, s.colors, s.hyperedges)
        else:
            env = {k: Fraction(str(v)) for k, v in point.items()}
            missing = [v for v in cp.var_names if v not in env]
            if missing:
                raise SpecError(f"--point lacks {missing}")
            ok = sanity_evaluator.satisfies_case(cp, env)
    except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        raise SpecError(f"--point is unusable: {type(exc).__name__}: {exc}") from exc
    return f"point {'satisfies' if ok else 'violates'} the locked constraints (exact arithmetic)"


def probe_order(cp: CompiledProblem, n: int, certs: list[Certificate]) -> str:
    if cp.problem_class is not ProblemClass.FINITE_ALGEBRA:
        raise SpecError("--n applies to finite algebra runs; use --point for this problem class")
    family = next((c for c in certs
                   if isinstance(c, BaseModelWitnessCert) and c.cert_kind == "ParameterizedFamilyWitnessCert"), None)
    if family:
        w = family.witness
        if n < w["t0"]:
            raise SpecError(f"the certified family starts at parameter {w['t0']}")
        coeffs = [[Fraction(c) for c in part] for part in w["coefficients"]]
        m = int(sum(Fraction(c) * n**i for i, c in enumerate(w["modulus"])))
        if m > MAX_FAMILY_ORDER:
            raise SpecError(f"the instance has order {m}; probes are limited to {MAX_FAMILY_ORDER}")
        c1, c2, c0 = (int(sum((c * n**i for i, c in enumerate(p)), Fraction(0))) for p in coeffs)
        table = [[(c1 * a + c2 * b + c0) % m for b in range(m)] for a in range(m)]
        ok = sanity_evaluator.check_table(cp, table, {})
        return f"family instance at parameter {n} (order {m}) {'satisfies' if ok else 'VIOLATES'} every axiom"
    outcome = finite_model.synthesize(cp, n)
    if outcome.status == "CANDIDATE":
        return f"a model of order {n} exists: {json.dumps(outcome.candidates[0].witness['table'])}"
    if outcome.status == "BOUNDED_ONLY":
        return f"no model of order {n} (checked LRAT proof; says nothing about other orders)"
    return f"order {n}: {outcome.status.lower()} ({outcome.detail})"
