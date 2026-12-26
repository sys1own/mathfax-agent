"""Stage C: does a degenerate structure already satisfy the specification?"""

from __future__ import annotations

from fractions import Fraction

from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.schemas.certificates import GateFinding
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.sim import sanity_evaluator


def probe(cp: CompiledProblem) -> list[GateFinding]:
    cls = cp.problem_class
    hits: list[str] = []
    try:
        if cls is ProblemClass.FINITE_ALGEBRA:
            constants = {c: 0 for c in cp.var_names}
            if sanity_evaluator.check_table(cp, [[0]], constants):
                hits.append("the one-element carrier")
            if sanity_evaluator.check_table(cp, [[0, 0], [0, 0]], constants):
                hits.append("the constant operation on two elements")
        elif cls is ProblemClass.FUNCTIONAL_EQUATION:
            if sanity_evaluator.check_function(cp, sanity_evaluator.polynomial_function([Fraction(0)])):
                hits.append("the zero function")
        elif cls is ProblemClass.HYPERGRAPH_COLORING:
            if not cp.spec.structure.hyperedges:
                hits.append("an edgeless hypergraph")
        elif sanity_evaluator.satisfies_case(cp, {v: 0 for v in cp.var_names}):
            hits.append("the all-zero assignment")
    except SpecError as exc:
        return [GateFinding(stage="C_TRIVIAL_CANARY", severity="INFO", code="CANARY_NOT_APPLICABLE", detail=str(exc))]
    if hits:
        guarded = any(c.decl.role == "NON_DEGENERACY_GUARD" for c in cp.constraints)
        return [GateFinding(
            stage="C_TRIVIAL_CANARY", severity="INFO" if guarded else "WARNING", code="DEGENERATE_WITNESS_WARNING",
            detail=f"satisfied by {', '.join(hits)}; add a NON_DEGENERACY_GUARD if that is not intended")]
    return [GateFinding(stage="C_TRIVIAL_CANARY", severity="INFO", code="NO_DEGENERATE_WITNESS",
                        detail="no canonical degenerate structure satisfies the specification")]
