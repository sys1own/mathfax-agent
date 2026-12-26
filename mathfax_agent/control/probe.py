"""Zero-token checks on a finished run: exact evaluation of a point, a small order, or a family instance.

A probe is a convenience check. It never creates a certificate and never changes the workspace.
"""

from __future__ import annotations

import json
import math
import re
from fractions import Fraction
from typing import Any

from mathfax_agent.composition.engines import coloring, finite_model
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.schemas.certificates import BaseModelWitnessCert, Certificate
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.sim import sanity_evaluator

MAX_FAMILY_ORDER = 200
MAX_DIGITS = 200
_NUMBER = re.compile(r"\s*-?\d+(\.\d+)?(\s*/\s*\d+)?\s*")


def check_values(value: Any, depth: int = 0) -> None:
    """Only finite numbers, short plain strings and shallow containers may reach the exact evaluator.

    Exponent notation is refused in strings: `1e999999999` would be expanded digit by digit.
    """
    if depth > 3:
        raise SpecError("the point is nested too deeply")
    if isinstance(value, bool) or value is None:
        raise SpecError("the point must hold numbers, not true, false or null")
    if isinstance(value, float) and not math.isfinite(value):
        raise SpecError("the point contains a non-finite number")
    if isinstance(value, str) and (len(value) > MAX_DIGITS or not _NUMBER.fullmatch(value)):
        raise SpecError("write values as integers, fractions such as 3/4, or plain decimals")
    if isinstance(value, int) and abs(value) >= 10**MAX_DIGITS:
        raise SpecError("a value is too large")
    if isinstance(value, dict | list):
        if len(value) > 500:
            raise SpecError("the point has too many entries")
        for item in value.values() if isinstance(value, dict) else value:
            check_values(item, depth + 1)


def probe_point(cp: CompiledProblem, point_json: str) -> str:
    try:
        point = json.loads(point_json)
        if not isinstance(point, dict):
            raise SpecError("--point must be a JSON object")
        check_values(point)
        known = ["coloring"] if cp.problem_class is ProblemClass.HYPERGRAPH_COLORING else list(cp.var_names)
        unknown = sorted(set(point) - set(known))
        if unknown:
            raise SpecError(f"--point has unknown keys {unknown[:5]}; this problem takes {known}")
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
