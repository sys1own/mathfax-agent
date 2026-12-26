"""Route a compiled problem onto engines by its syntactic fragment."""

from __future__ import annotations

from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_degree
from mathfax_agent.schemas.mathir import EngineId, ProblemClass

E = EngineId


def route(cp: CompiledProblem) -> tuple[EngineId, ...]:
    cls = cp.problem_class
    if cls is ProblemClass.FINITE_ALGEBRA:
        return (E.FINITE_SAT_CP_MODEL, E.SMT_THEORY_SOLVE, E.LEAN_CIC_STRUCTURAL)
    if cls is ProblemClass.HYPERGRAPH_COLORING:
        return (E.CONIC_MILP_EXACT_RATIONAL, E.FINITE_SAT_CP_MODEL, E.LEAN_CIC_STRUCTURAL)
    if cls is ProblemClass.INTEGER_SYSTEM:
        linear = all(p_degree(a.poly) <= 1 for a in cp.atoms(strict=False))
        first = E.CONIC_MILP_EXACT_RATIONAL if linear else E.ALGEBRAIC_IDEAL_GROBNER
        return (first, E.SMT_THEORY_SOLVE, E.LEAN_CIC_STRUCTURAL)
    if cls is ProblemClass.REAL_SEMIALGEBRAIC:
        linear = all(p_degree(a.poly) <= 1 for a in cp.atoms())
        first = E.CONIC_MILP_EXACT_RATIONAL if linear else E.SEMIALGEBRAIC_SOS_PUTINAR
        return (first, E.SMT_THEORY_SOLVE, E.LEAN_CIC_STRUCTURAL)
    if cls is ProblemClass.POLYNOMIAL_IDEAL:
        return (E.ALGEBRAIC_IDEAL_GROBNER, E.LEAN_CIC_STRUCTURAL)
    if cls is ProblemClass.REAL_ROOT:
        return (E.RIGOROUS_INTERVAL_AFFINE_DYNAMICAL, E.LEAN_CIC_STRUCTURAL)
    return (E.SMT_THEORY_SOLVE, E.LEAN_CIC_STRUCTURAL)
