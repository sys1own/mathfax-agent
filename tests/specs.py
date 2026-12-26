"""Canonical problem specifications shared by the test suites (plain MathIR JSON)."""

from __future__ import annotations

from typing import Any


def _case(case_id: str, expected: bool, **assignment: Any) -> dict:
    return {"case_id": case_id, "expected_satisfies": expected, "assignment": assignment}


def _sym(*names: str, sort: str = "Int", **extra: Any) -> list[dict]:
    return [{"name": n, "sort": sort, **extra} for n in names]


def _c(axiom_id: str, expr: str, **extra: Any) -> dict:
    return {"axiom_id": axiom_id, "expr": expr, **extra}


OP = {"name": "op", "kind": "OPERATION", "sort": "Carrier", "arity": 2}
N4 = [[0, 2, 3, 1], [3, 1, 0, 2], [1, 3, 2, 0], [2, 0, 1, 3]]

QUASIGROUP = {
    "spec_id": "idempotent_semisymmetric", "problem_class": "FINITE_ALGEBRA",
    "task_mode": "PARAMETRIC_FAMILY_SYNTHESIS",
    "directive_text": "Find an infinite family of non-commutative idempotent semi-symmetric quasigroups.",
    "symbols": [OP],
    "constraints": [
        _c("idempotent", "op(x, x) == x", forall=["x"]),
        _c("semisymmetric", "op(op(x, y), x) == y", forall=["x", "y"]),
        _c("noncommutative", "op(x, y) != op(y, x)", exists=["x", "y"], role="NON_DEGENERACY_GUARD"),
    ],
    "sanity_cases": [
        _case("order4", True, table=N4),
        _case("one_element", False, table=[[0]]),
        _case("projection", False, table=[[0, 0], [1, 1]]),
    ],
}

MAGMA = {
    "spec_id": "unital_commutative_magma", "problem_class": "FINITE_ALGEBRA",
    "directive_text": "Find a commutative unital magma that is not associative.",
    "symbols": [OP, {"name": "e", "sort": "Carrier"}],
    "constraints": [
        _c("right_unit", "op(x, e) == x", forall=["x"]),
        _c("left_unit", "op(e, x) == x", forall=["x"]),
        _c("commutative", "op(x, y) == op(y, x)", forall=["x", "y"]),
        _c("not_associative", "op(op(x, y), z) != op(x, op(y, z))", exists=["x", "y", "z"],
           role="NON_DEGENERACY_GUARD"),
    ],
    "sanity_cases": [
        _case("three", True, table=[[0, 1, 2], [1, 1, 2], [2, 2, 0]], e=0),
        _case("z2_is_associative", False, table=[[0, 1], [1, 0]], e=0),
        _case("one_element", False, table=[[0]], e=0),
    ],
}


def ramsey(n: int) -> dict:
    """2-colour the edges of K_n with no monochromatic triangle."""
    edges = [(a, b) for a in range(n) for b in range(a + 1, n)]
    triangles = [[edges.index((a, b)), edges.index((a, c)), edges.index((b, c))]
                 for a in range(n) for b in range(a + 1, n) for c in range(b + 1, n)]
    mono = [0] * len(edges)
    short = [0] * (len(edges) - 1)
    return {
        "spec_id": f"ramsey_k{n}", "problem_class": "HYPERGRAPH_COLORING",
        "directive_text": f"Decide whether the edges of K{n} can be 2-coloured without a monochromatic triangle.",
        "structure": {"vertices": len(edges), "colors": 2, "hyperedges": triangles},
        "sanity_cases": [
            _case("monochrome", False, coloring=mono), _case("short", False, coloring=short),
            _case("out_of_range", False, coloring=[2] * len(edges)),
        ],
    }


_GROTZSCH_EDGES = [[i, (i + 1) % 5] for i in range(5)] + [
    [5 + i, j] for i in range(5) for j in ((i + 1) % 5, (i - 1) % 5, 10)]

GROTZSCH = {
    "spec_id": "grotzsch_three_colouring", "problem_class": "HYPERGRAPH_COLORING",
    "directive_text": "Decide whether the Grotzsch graph M4 (11 vertices, triangle-free) is 3-colourable.",
    "structure": {"vertices": 11, "colors": 3, "hyperedges": _GROTZSCH_EDGES},
    "sanity_cases": [
        _case("monochrome", False, coloring=[0] * 11), _case("short", False, coloring=[0, 1]),
        _case("index_mod3", False, coloring=[i % 3 for i in range(11)]),
    ],
}

DIOPHANTINE = {
    "spec_id": "primitive_modular_system", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Find positive integers in [1,100] solving the primitive system.",
    "symbols": _sym("x", "y", "z", "w", lower="1", upper="100") + _sym("u"),
    "constraints": [
        _c("sum", "x^2 + y^2 == 3*(z^2 + w^2 + 1)"), _c("seven", "z^2 + w^2 == 7*u"), _c("xy", "x < y"),
        _c("zw", "z < w"), _c("primitive", "gcd(x, y, z, w) == 1"),
    ],
    "sanity_cases": [
        _case("solution", True, x=3, y=27, z=7, w=14, u=35),
        _case("swapped", False, x=27, y=3, z=7, w=14, u=35),
        _case("zero", False, x=0, y=0, z=0, w=0, u=0),
    ],
}

NAT_DRIFT = {
    "spec_id": "nat_subtraction_drift", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Find integers a < b with a - b + 5 = 5.",
    "symbols": _sym("a", "b", sort="Nat"),
    "constraints": [_c("lt", "a < b"), _c("eq", "a - b + 5 == 5")],
    "sanity_cases": [_case("one_three", False, a=1, b=3), _case("equal", False, a=2, b=2),
                     _case("greater", False, a=3, b=1)],
}

PELL = {
    "spec_id": "pell_61", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Find positive integers solving x^2 - 61 y^2 = 1.",
    "symbols": [{"name": "x", "lower": "1"}, {"name": "y", "lower": "1"}],
    "constraints": [_c("pell", "x^2 - 61*y^2 == 1")],
    "sanity_cases": [_case("true_solution", True, x=1766319049, y=226153980), _case("trivial", False, x=1, y=0),
                     _case("off", False, x=8, y=1)],
}

FOUR_Z_PLUS_THREE = {
    "spec_id": "sum_two_squares_3_mod_4", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Decide whether x^2 + y^2 = 4z + 3 has integer solutions.",
    "symbols": _sym("x", "y", "z"),
    "constraints": [_c("eq", "x^2 + y^2 == 4*z + 3")],
    "sanity_cases": [_case("zero", False, x=0, y=0, z=0), _case("one", False, x=1, y=1, z=1),
                     _case("two", False, x=2, y=1, z=1)],
}

MILP_PARITY = {
    "spec_id": "parity_milp", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Decide whether 2 x1 + 2 x2 = 1 has integer solutions.",
    "symbols": _sym("x1", "x2"),
    "constraints": [_c("eq", "2*x1 + 2*x2 == 1")],
    "sanity_cases": [_case("zero", False, x1=0, x2=0), _case("one", False, x1=1, x2=0),
                     _case("neg", False, x1=-1, x2=1)],
}


def semialgebraic(spec_id: str, names: str, constraints: list[dict], cases: list[dict], **extra: Any) -> dict:
    return {"spec_id": spec_id, "problem_class": "REAL_SEMIALGEBRAIC", "symbols": _sym(*names.split(), sort="Real"),
            "constraints": constraints, "sanity_cases": cases, **extra}


def _points(expected: tuple[bool, ...], *points: dict) -> list[dict]:
    return [_case(f"p{i}", e, **p) for i, (e, p) in enumerate(zip(expected, points, strict=True))]


NO = (False, False, False)

QUARTIC = semialgebraic(
    "quartic_circle", "x y", [_c("curve", "x^4 + y^4 - 1 == 0"), _c("product", "x^2*y^2 - 3/4 >= 0")],
    _points(NO, {"x": 1, "y": 0}, {"x": 1, "y": 1}, {"x": 0, "y": 0}),
    directive_text="Decide whether x^4 + y^4 = 1 and x^2 y^2 >= 3/4 have a common real point.")

PUTINAR = semialgebraic(
    "disc_hyperbola", "x y", [_c("disc", "1 - x^2 - y^2 >= 0"), _c("hyp", "x*y - 3/4 >= 0")],
    _points(NO, {"x": 1, "y": 0}, {"x": 1, "y": 1}, {"x": 0, "y": 0}),
    directive_text="Decide whether the unit disc meets xy >= 3/4.")

MOTZKIN = semialgebraic(
    "motzkin_negative", "x y", [_c("neg", "x^4*y^2 + x^2*y^4 - 3*x^2*y^2 + 1 < 0")],
    _points(NO, {"x": 1, "y": 1}, {"x": 0, "y": 0}, {"x": 2, "y": 1}),
    directive_text="Decide whether the Motzkin polynomial is ever negative.")

FARKAS = semialgebraic(
    "farkas_box", "x1 x2", [_c("sum", "x1 + x2 <= 1"), _c("lo1", "-x1 <= -1"), _c("lo2", "-x2 <= -1")],
    _points(NO, {"x1": 1, "x2": 1}, {"x1": 0, "x2": 0}, {"x1": 1, "x2": 0}),
    directive_text="Decide whether x1 + x2 <= 1, x1 >= 1, x2 >= 1 is feasible over the reals.")

FALSE_SOS = semialgebraic(
    "perturbed_square", "x", [_c("neg", "x^4 - 2*x^2 + 9999999/10000000 < 0")],
    _points((True, True, False), {"x": 1}, {"x": -1}, {"x": 0}),
    directive_text="Decide whether (x^2-1)^2 - 1/10000000 is ever negative.")

NEAR_ZERO_QUADRATIC = semialgebraic(
    "near_zero_quadratic", "x", [_c("neg", "x^2 - 2*x + 99999999/100000000 < 0")],
    _points((True, False, False), {"x": 1}, {"x": 0}, {"x": 2}),
    directive_text="Decide whether x^2 - 2x + (1 - 1e-8) is ever negative.")

IDEAL = {
    "spec_id": "inconsistent_ideal", "problem_class": "POLYNOMIAL_IDEAL",
    "directive_text": "Decide whether x^2 - 1 = 0, xy - 1 = 0, x + y = 0 has a solution.",
    "symbols": _sym("x", "y", sort="Real"),
    "constraints": [_c("a", "x^2 - 1 == 0"), _c("b", "x*y - 1 == 0"), _c("c", "x + y == 0")],
    "sanity_cases": _points(NO, {"x": 1, "y": 1}, {"x": -1, "y": -1}, {"x": 1, "y": -1}),
}

CUBIC_ROOT = {
    "spec_id": "wallis_cubic", "problem_class": "REAL_ROOT",
    "directive_text": "Certify the real root of x^3 - 2x - 5 = 0 near 2.0945.",
    "symbols": _sym("x", sort="Real"), "constraints": [_c("cubic", "x^3 - 2*x - 5 == 0")],
    "root_box": [["209455/100000", "209456/100000"]],
    "sanity_cases": _points(NO, {"x": 2}, {"x": 0}, {"x": 3}),
}

FUNCTIONAL = {
    "spec_id": "quadratic_cauchy", "problem_class": "FUNCTIONAL_EQUATION",
    "directive_text": "Find f with f(x+y) = f(x) + f(y) + 2xy and f(1) = 3.",
    "symbols": [{"name": "f", "kind": "FUNCTION", "arity": 1}],
    "constraints": [_c("add", "f(x + y) == f(x) + f(y) + 2*x*y", forall=["x", "y"]), _c("one", "f(1) == 3")],
    "sanity_cases": [_case("solution", True, coefficients=[0, 2, 1]), _case("square", False, coefficients=[0, 0, 1]),
                     _case("zero", False, coefficients=[0])],
}

VACUOUS = {
    "spec_id": "vacuous_background", "problem_class": "FINITE_ALGEBRA",
    "directive_text": "Find a two-sided projection magma with distinct elements.",
    "symbols": [OP],
    "constraints": [
        _c("left", "op(x, y) == x", forall=["x", "y"], role="BACKGROUND_HYPOTHESIS"),
        _c("right", "op(x, y) == y", forall=["x", "y"], role="BACKGROUND_HYPOTHESIS"),
        _c("distinct", "x != y", exists=["x", "y"], role="NON_DEGENERACY_GUARD"),
    ],
    "sanity_cases": [_case("one", False, table=[[0]]), _case("left", False, table=[[0, 0], [1, 1]]),
                     _case("right", False, table=[[0, 1], [0, 1]])],
}

UNGUARDED_SEMIGROUP = {
    "spec_id": "unguarded_idempotent", "problem_class": "FINITE_ALGEBRA",
    "directive_text": "Find an idempotent magma.",
    "symbols": [OP],
    "constraints": [_c("idempotent", "op(x, x) == x", forall=["x"])],
    "sanity_cases": [_case("one", True, table=[[0]]), _case("left", True, table=[[0, 0], [1, 1]]),
                     _case("zero", False, table=[[0, 0], [0, 0]])],
}


# A system with certified residue conditions whose solutions lie far outside the reconnaissance radius.
FAR_WITNESS = {
    "spec_id": "residues_far_witness", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Find positive integers with x^2 + y^2 = 3 z and x - 1000 y = 3000000.",
    "symbols": [{"name": n, "sort": "Int", "lower": "1"} for n in ("x", "y", "z")],
    "constraints": [_c("squares", "x^2 + y^2 == 3*z"), _c("line", "x - 1000*y == 3000000")],
    "sanity_cases": [_case("solution", True, x=3003000, y=3, z=3006003000003), _case("small", False, x=3, y=3, z=6),
                     _case("off", False, x=1, y=1, z=1)],
}

SEMIGROUP_FAMILY = "op(x,y) = a*x + (1-a)*y mod (a^2 - a + 1) for a >= 3"
FAR_SOLUTION = {"x": "3003000", "y": "3", "z": "3006003000003"}
