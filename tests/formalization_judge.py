"""Is a produced specification equivalent to a reference? Compared on models and sample points, not on text.

A difference found here is real. Agreement is only as strong as the samples: it is evidence, not a proof.
"""

import itertools
import random
from fractions import Fraction

from mathfax_agent.composition.engines import finite_model
from mathfax_agent.frozen_core.mathir_compiler import compile_problem
from mathfax_agent.sandbox import sat_worker
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.sim import sanity_evaluator
from mathfax_agent.sim.oracle_exact_q import evaluate

REAL = {"REAL_SEMIALGEBRAIC", "POLYNOMIAL_IDEAL"}


def holds_table(cp, table):
    n = len(table)
    return any(sanity_evaluator.check_table(cp, table, dict(zip(cp.var_names, values, strict=True)))
               for values in itertools.product(range(n), repeat=len(cp.var_names)))


def models(cp, n, k=6):
    enc = finite_model.encode(cp, n)
    out = []
    while len(out) < k:
        res = sat_worker.solve(enc.nvars, enc.clauses, 10)
        if res.status != "SAT":
            break
        true = set(res.model)
        table = [[next(i for i, lit in enumerate(enc.table[a][b]) if lit in true) for b in range(n)] for a in range(n)]
        out.append(table)
        enc.clauses.append([-enc.table[a][b][table[a][b]] for a in range(n) for b in range(n)])
    return out


def variants(spec):
    """The specification and every copy of it with one constraint left out."""
    yield spec
    data = spec.model_dump(mode="json")
    for i in range(len(data["constraints"])):
        kept = data["constraints"][:i] + data["constraints"][i + 1:]
        if kept:
            yield MathProblemSpec.model_validate({**data, "constraints": kept})


def per_constraint(spec, tables):
    data = spec.model_dump(mode="json")
    out = set()
    for constraint in data["constraints"]:
        cp = compile_problem(MathProblemSpec.model_validate({**data, "constraints": [constraint]}))
        vector = tuple(holds_table(cp, t) for t in tables)
        if not all(vector):
            out.add(vector)
    return out


def finite_equal(gen, ref):
    a, b = compile_problem(gen), compile_problem(ref)
    rng = random.Random(1)
    tables = [[[rng.randrange(n) for _ in range(n)] for _ in range(n)] for n in (2, 3) for _ in range(150)]
    for source in (gen, ref):
        for variant in variants(source):
            try:
                cp = compile_problem(variant)
                for n in range(1, 6):
                    tables += models(cp, n)
            except Exception:  # noqa: BLE001 - a variant may be unencodable
                pass
    bad = next((t for t in tables if holds_table(a, t) != holds_table(b, t)), None)
    if bad is not None:
        return False, f"differs on table {bad}"
    # two impossible specifications agree on every table, so the constraints are compared one by one as well
    va, vb = per_constraint(gen, tables), per_constraint(ref, tables)
    return (va == vb, "" if va == vb else f"constraints differ ({len(va - vb)} extra, {len(vb - va)} missing)")


def points(width):
    rng = random.Random(7)
    base = [Fraction(v, 2) for v in range(-6, 13)]
    if width <= 2:
        grid = [Fraction(v) for v in range(-60, 61)] + [Fraction(v, 2) for v in range(-21, 22, 2)]
        out = list(itertools.product(grid, repeat=width))
    else:
        out = list(itertools.product([Fraction(v) for v in range(-6, 13)], repeat=width))
        out += [tuple(rng.choice(base) for _ in range(width)) for _ in range(4000)]
        out += [tuple(Fraction(rng.randrange(-120, 121)) for _ in range(width)) for _ in range(4000)]
    return out


def solutions(cp, limit=60, per_variable=110):
    names, found = cp.var_names, []
    if len(names) > 3:
        return found
    for values in itertools.product(range(1, per_variable if len(names) < 3 else 41), repeat=len(names)):
        if sanity_evaluator.satisfies_case(cp, dict(zip(names, values, strict=True))):
            found.append(tuple(Fraction(v) for v in values))
            if len(found) >= limit:
                break
    return found


def numeric_equal(gen, ref, integral):
    a, b = compile_problem(gen), compile_problem(ref)
    if len(a.var_names) != len(b.var_names):
        return False, f"{len(a.var_names)} unknowns, reference has {len(b.var_names)}"
    if sorted(a.var_names) == sorted(b.var_names):
        renamings = [{v: v for v in b.var_names}]
    else:
        renamings = [dict(zip(b.var_names, p, strict=True)) for p in itertools.permutations(a.var_names)]
    pts = points(len(b.var_names)) + solutions(b)
    if integral:
        pts = [p for p in pts if all(v.denominator == 1 for v in p)]
    for renaming in renamings:
        bad = None
        for p in pts:
            env = dict(zip(b.var_names, p, strict=True))
            mine = {renaming[k]: str(v) for k, v in env.items()}
            want = sanity_evaluator.satisfies_case(b, {k: str(v) for k, v in env.items()})
            if sanity_evaluator.satisfies_case(a, mine) != want:
                bad = {k: str(v) for k, v in env.items()}
                break
        if bad is None:
            return atoms_match(a, b, renaming, pts)
    return False, f"differs at {bad}"


def atoms(cp):
    """Each top-level conjunct and each bound, as a predicate on an assignment."""
    out = []

    def split(node):
        if node.op == "and":
            for child in node.args:
                split(child)
        else:
            out.append(lambda env, n=node: bool(evaluate(n, env)))

    for constraint in cp.constraints:
        split(constraint.ast)
    for name, (lo, hi) in cp.bounds.items():
        if lo is not None:
            out.append(lambda env, n=name, v=lo: env[n] >= v)
        if hi is not None:
            out.append(lambda env, n=name, v=hi: env[n] <= v)
    return out


def atoms_match(a, b, renaming, pts):
    """An infeasible reference makes every infeasible system look alike, so compare the conjuncts one by one too."""
    sample = pts[:: max(1, len(pts) // 2500)]
    mine = [{renaming[k]: v for k, v in zip(b.var_names, p, strict=True)} for p in sample]
    theirs = [dict(zip(b.var_names, p, strict=True)) for p in sample]
    va = {tuple(f(e) for e in mine) for f in atoms(a)}
    vb = {tuple(f(e) for e in theirs) for f in atoms(b)}
    va = {v for v in va if not all(v)}
    vb = {v for v in vb if not all(v)}
    return (va == vb, "" if va == vb else f"conjuncts differ ({len(va - vb)} extra, {len(vb - va)} missing)")


def graph_equal(gen, ref):
    a, b = gen.structure, ref.structure
    if (a.vertices, a.colors) != (b.vertices, b.colors):
        return False, f"{a.vertices} vertices and {a.colors} colours"
    want = {frozenset(e) for e in b.hyperedges}
    for perm in itertools.permutations(range(b.vertices)):
        if {frozenset(perm[v] for v in e) for e in a.hyperedges} == want:
            return True, ""
    return False, "different edges"


def function_equal(gen, ref):
    a, b = compile_problem(gen), compile_problem(ref)
    funcs = [sanity_evaluator.polynomial_function([Fraction(x), Fraction(y), Fraction(z)])
             for x, y, z in itertools.product(range(-4, 5), range(-4, 5), range(-1, 2))]
    for i, f in enumerate(funcs):
        if sanity_evaluator.check_function(a, f) != sanity_evaluator.check_function(b, f):
            return False, f"differs on candidate {i}"
    return True, ""


def equivalent(gen, ref):
    cls, want = gen.problem_class.value, ref.problem_class.value
    if cls != want and not {cls, want} <= REAL:
        return False, f"class {cls}, reference {want}"
    try:
        if want == "FINITE_ALGEBRA":
            return finite_equal(gen, ref)
        if want == "HYPERGRAPH_COLORING":
            return graph_equal(gen, ref)
        if want == "FUNCTIONAL_EQUATION":
            return function_equal(gen, ref)
        if want == "REAL_ROOT":
            if [tuple(Fraction(v) for v in box) for box in gen.root_box] != [(Fraction(2), Fraction(3))]:
                return False, f"root box {gen.root_box}"
        return numeric_equal(gen, ref, want == "INTEGER_SYSTEM")
    except Exception as exc:  # noqa: BLE001 - reported, never counted as equivalent
        return False, f"judge error {type(exc).__name__}: {exc}"
