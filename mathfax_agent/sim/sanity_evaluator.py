"""Ground evaluation of the MathIR semantics on concrete assignments (sanity cases and witnesses)."""

from __future__ import annotations

import itertools
from fractions import Fraction

from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.sim.oracle_exact_q import evaluate


def table_function(table: list[list[int]]):
    return lambda a, b: table[int(a)][int(b)]


def polynomial_function(coeffs: list[Fraction]):
    return lambda t: sum((c * t**i for i, c in enumerate(coeffs)), Fraction(0))


def check_table(cp: CompiledProblem, table: list[list[int]], constants: dict[str, int],
                roles: tuple[str, ...] | None = None) -> bool:
    """All constraints over a finite carrier, quantifiers expanded."""
    n = len(table)
    if any(len(row) != n or any(not 0 <= v < n for v in row) for row in table):
        return False
    funcs = {cp.operations[0].name: table_function(table)}
    for c in cp.constraints:
        if roles and c.decl.role not in roles:
            continue
        names = c.decl.forall or c.decl.exists
        quantify = any if c.decl.exists else all
        if not quantify(evaluate(c.ast, {**constants, **dict(zip(names, values, strict=True))}, funcs)
                        for values in itertools.product(range(n), repeat=len(names))):
            return False
    return True


def check_function(cp: CompiledProblem, func, sample: tuple[int, ...] = (-3, -2, -1, 0, 1, 2, 3, 5, 7)) -> bool:
    """Every equation on a finite sample of the quantified variables (a falsifier, not a proof)."""
    funcs = {cp.operations[0].name: func}
    for c in cp.constraints:
        names = c.decl.forall or c.decl.exists
        quantify = any if c.decl.exists else all
        if not quantify(evaluate(c.ast, dict(zip(names, values, strict=True)), funcs)
                        for values in itertools.product(sample, repeat=len(names))):
            return False
    return True


def satisfies_case(cp: CompiledProblem, assignment: dict) -> bool:
    """Truth of the whole specification on one sanity-case assignment."""
    cls = cp.problem_class
    if cls is ProblemClass.FINITE_ALGEBRA:
        table = assignment.get("table") or assignment.get(cp.operations[0].name)
        constants = {c: assignment[c] for c in cp.var_names}
        return check_table(cp, [[int(v) for v in row] for row in table], constants)
    if cls is ProblemClass.HYPERGRAPH_COLORING:
        s = cp.spec.structure
        assert s is not None
        colors = [int(v) for v in assignment["coloring"]]
        return (len(colors) == s.vertices and all(0 <= c < s.colors for c in colors)
                and all(len({colors[v] for v in e}) > 1 for e in s.hyperedges))
    if cls is ProblemClass.FUNCTIONAL_EQUATION:
        coeffs = [Fraction(str(v)) for v in assignment["coefficients"]]
        return check_function(cp, polynomial_function(coeffs))
    missing = [v for v in cp.var_names if v not in assignment]
    if missing:
        raise SpecError(f"sanity case is missing {missing}")
    env = {v: Fraction(str(assignment[v])) for v in cp.var_names}
    for name in cp.var_names:
        lo, hi = cp.bounds.get(name, (None, None))
        if (lo is not None and env[name] < lo) or (hi is not None and env[name] > hi):
            return False
    return all(evaluate(c.ast, env) for c in cp.constraints)


def explain(cp: CompiledProblem, assignment: dict) -> str:
    """Why exact evaluation rejects an assignment: the conditions that fail, each at its first failing instance."""
    cls = cp.problem_class
    if cls is ProblemClass.HYPERGRAPH_COLORING:
        s = cp.spec.structure
        assert s is not None
        colors = [int(v) for v in assignment["coloring"]]
        if len(colors) != s.vertices or not all(0 <= c < s.colors for c in colors):
            return f"the colouring needs {s.vertices} entries, each from 0 to {s.colors - 1}"
        flat = [list(e) for e in s.hyperedges if len({colors[v] for v in e}) == 1]
        return f"edge {flat[0]} has a single colour" if flat else "every constraint holds"
    failed: list[str] = []
    if cls in (ProblemClass.FINITE_ALGEBRA, ProblemClass.FUNCTIONAL_EQUATION):
        if cls is ProblemClass.FINITE_ALGEBRA:
            table = [[int(v) for v in row] for row in assignment.get("table") or assignment.get(cp.operations[0].name)]
            if any(len(row) != len(table) or any(not 0 <= v < len(table) for v in row) for row in table):
                return "the table is not n by n with entries 0 to n-1"
            func, domain = table_function(table), range(len(table))
            constants = {c: assignment[c] for c in cp.var_names}
        else:
            func = polynomial_function([Fraction(str(v)) for v in assignment["coefficients"]])
            domain, constants = (-3, -2, -1, 0, 1, 2, 3, 5, 7), {}
        for c in cp.constraints:
            names = c.decl.forall or c.decl.exists
            instances = (dict(zip(names, values, strict=True))
                         for values in itertools.product(domain, repeat=len(names)))
            truths = ((env, evaluate(c.ast, {**constants, **env}, {cp.operations[0].name: func})) for env in instances)
            if c.decl.exists:
                if not any(holds for _, holds in truths):
                    failed.append(f"`{c.decl.expr}` holds for no choice of {', '.join(names)}")
                continue
            bad = next((env for env, holds in truths if not holds), None)
            if bad is not None:
                at = ", ".join(f"{k}={v}" for k, v in bad.items())
                failed.append(f"`{c.decl.expr}` is false" + (f" at {at}" if at else ""))
    else:
        env = {v: Fraction(str(assignment[v])) for v in cp.var_names}
        for name in cp.var_names:
            lo, hi = cp.bounds.get(name, (None, None))
            if (lo is not None and env[name] < lo) or (hi is not None and env[name] > hi):
                failed.append(f"{name}={env[name]} is outside its bounds")
        failed += [f"`{c.decl.expr}` is false" for c in cp.constraints if not evaluate(c.ast, env)]
    return "; ".join(failed) or "every constraint holds"
