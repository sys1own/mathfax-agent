"""Three-pass MathIR compiler: parse, scope/type check, normalise to exact polynomials."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from mathfax_agent.frozen_core.expr_parser import COMPARISONS, Node, parse
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import AxiomConstraint, MathProblemSpec, ProblemClass, SymbolDecl

Monomial = tuple[int, ...]
Poly = dict[Monomial, Fraction]

RESERVED = frozenset("""
at by def do end for fun have if in let match open show then with from else theorem lemma example instance class
structure where inductive namespace section import deriving calc this Type Prop Sort True False Nat Int Rat Fin Bool
R N Spec Sat SatQ Proper PrimalGoal DualGoal ParametricGoal and or not gcd
""".split())

FLIP = {"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<"}


# polynomials
def p_const(c: Fraction | int, n: int) -> Poly:
    return {(0,) * n: Fraction(c)} if c else {}


def p_var(i: int, n: int) -> Poly:
    return {tuple(int(j == i) for j in range(n)): Fraction(1)}


def p_add(a: Poly, b: Poly, sign: int = 1) -> Poly:
    out = dict(a)
    for m, c in b.items():
        v = out.get(m, 0) + sign * c
        if v:
            out[m] = v
        else:
            out.pop(m, None)
    return out


def p_mul(a: Poly, b: Poly) -> Poly:
    out: Poly = {}
    if len(a) * len(b) > 40000:
        raise SpecError("polynomial expansion too large")
    for ma, ca in a.items():
        for mb, cb in b.items():
            m = tuple(x + y for x, y in zip(ma, mb, strict=True))
            out[m] = out.get(m, 0) + ca * cb
    return {m: c for m, c in out.items() if c}


def p_scale(a: Poly, k: Fraction | int) -> Poly:
    return {m: c * k for m, c in a.items() if c * k}


def p_eval(a: Poly, point: list[Fraction]) -> Fraction:
    total = Fraction(0)
    for m, c in a.items():
        term = c
        for v, e in zip(point, m, strict=True):
            term *= v**e
        total += term
    return total


def p_degree(a: Poly) -> int:
    return max((sum(m) for m in a), default=0)


def p_json(a: Poly) -> list[list[object]]:
    return [[list(m), str(c)] for m, c in sorted(a.items())]


def p_from_json(data: list, n: int) -> Poly:
    out: Poly = {}
    for exps, coeff in data:
        if len(exps) != n:
            raise SpecError("polynomial arity mismatch")
        out = p_add(out, {tuple(int(e) for e in exps): Fraction(coeff)})
    return out


def p_clear(a: Poly) -> tuple[Poly, int]:
    """Scale by the positive lcm of denominators, giving integer coefficients."""
    k = math.lcm(*(c.denominator for c in a.values())) if a else 1
    return p_scale(a, k), k


def p_from_ast(node: Node, names: list[str]) -> Poly:
    n = len(names)
    if node.op == "int":
        return p_const(int(node.value), n)
    if node.op == "var":
        if node.value not in names:
            raise SpecError(f"unknown variable {node.value!r}")
        return p_var(names.index(str(node.value)), n)
    if node.op == "neg":
        return p_scale(p_from_ast(node.args[0], names), -1)
    if node.op == "^":
        base, out = p_from_ast(node.args[0], names), p_const(1, n)
        for _ in range(int(node.value)):
            out = p_mul(out, base)
        return out
    if node.op in ("+", "-"):
        return p_add(p_from_ast(node.args[0], names), p_from_ast(node.args[1], names), 1 if node.op == "+" else -1)
    if node.op == "*":
        return p_mul(p_from_ast(node.args[0], names), p_from_ast(node.args[1], names))
    if node.op == "/":
        den = p_from_ast(node.args[1], names)
        if set(den) <= {(0,) * n} and den:
            return p_scale(p_from_ast(node.args[0], names), 1 / den[(0,) * n])
        raise SpecError("division is only allowed by a nonzero constant in polynomial constraints")
    raise SpecError(f"`{node.op}` is not a polynomial operation")


@dataclass(frozen=True)
class Atom:
    """`poly rel 0` with rel one of ==, !=, >=, >."""

    axiom_id: str
    rel: str
    poly: Poly


@dataclass(frozen=True)
class Constraint:
    decl: AxiomConstraint
    ast: Node


@dataclass(frozen=True)
class CompiledProblem:
    spec: MathProblemSpec
    constraints: tuple[Constraint, ...]
    var_names: tuple[str, ...]  # free numeric variables, or carrier constants for finite algebra
    operations: tuple[SymbolDecl, ...]
    bounds: dict[str, tuple[int | None, int | None]]

    @property
    def problem_class(self) -> ProblemClass:
        return self.spec.problem_class

    def sort_of(self, name: str) -> str:
        for s in self.spec.symbols:
            if s.name == name:
                return s.sort
        return "Carrier" if self.problem_class is ProblemClass.FINITE_ALGEBRA else "Int"

    def atoms(self, strict: bool = True) -> list[Atom]:
        """Conjunctive polynomial atoms. With `strict`, raises when a constraint is not a conjunction of
        polynomial comparisons; otherwise such constraints (e.g. gcd side conditions) are skipped."""
        names = list(self.var_names)
        out: list[Atom] = []

        def visit(axiom_id: str, node: Node, negate: bool) -> None:
            if node.op == "not":
                visit(axiom_id, node.args[0], not negate)
            elif node.op == "and" and not negate:
                for a in node.args:
                    visit(axiom_id, a, False)
            elif node.op in COMPARISONS:
                rel = FLIP[node.op] if negate else node.op
                poly = p_add(p_from_ast(node.args[0], names), p_from_ast(node.args[1], names), -1)
                if rel in ("<", "<="):
                    rel, poly = {"<": ">", "<=": ">="}[rel], p_scale(poly, -1)
                out.append(Atom(axiom_id, rel, poly))
            else:
                raise SpecError(f"constraint {axiom_id} is not a conjunction of polynomial comparisons")

        for c in self.constraints:
            before = len(out)
            try:
                visit(c.decl.axiom_id, c.ast, False)
            except SpecError:
                if strict:
                    raise
                del out[before:]
        return out


def _check_boolean(node: Node, axiom_id: str) -> None:
    if node.op in ("and", "or", "->"):
        for a in node.args:
            _check_boolean(a, axiom_id)
    elif node.op == "not":
        _check_boolean(node.args[0], axiom_id)
    elif node.op in COMPARISONS:
        for a in node.args:
            _check_term(a, axiom_id)
    else:
        raise SpecError(f"constraint {axiom_id} is not a truth-valued expression")


def _check_term(node: Node, axiom_id: str) -> None:
    if node.op in ("and", "or", "->", "not", *COMPARISONS):
        raise SpecError(f"constraint {axiom_id} uses a truth value as a term")
    for a in node.args:
        _check_term(a, axiom_id)


def compile_problem(spec: MathProblemSpec) -> CompiledProblem:
    cls = spec.problem_class
    finite = cls is ProblemClass.FINITE_ALGEBRA
    symbols = {s.name: s for s in spec.symbols}
    bad = sorted(set(symbols) & RESERVED) + (["n"] if finite and "n" in symbols else [])
    if bad:
        raise SpecError(f"reserved symbol names: {bad}")
    operations = tuple(s for s in spec.symbols if s.kind in ("OPERATION", "FUNCTION"))
    for s in operations:
        if s.arity < 1:
            raise SpecError(f"{s.name} needs arity >= 1")
    if finite and [s.arity for s in operations] != [2]:
        raise SpecError("FINITE_ALGEBRA supports exactly one binary operation plus carrier constants")
    var_names = tuple(s.name for s in spec.symbols if s.kind == "VARIABLE")
    bounds: dict[str, tuple[int | None, int | None]] = {}
    for s in spec.symbols:
        if s.lower is not None or s.upper is not None:
            try:
                lo = None if s.lower is None else int(s.lower)
                hi = None if s.upper is None else int(s.upper)
            except ValueError as exc:
                raise SpecError(f"bounds of {s.name} must be integers") from exc
            bounds[s.name] = (lo, hi)

    constraints = []
    for decl in spec.constraints:
        ast = parse(decl.expr)
        _check_boolean(ast, decl.axiom_id)
        quantified = set(decl.forall) | set(decl.exists)
        if quantified & (set(symbols) | RESERVED) or (decl.forall and decl.exists):
            raise SpecError(f"{decl.axiom_id}: invalid quantified variables")
        for node in ast.walk():
            if node.op == "var" and node.value not in quantified and node.value not in var_names:
                raise SpecError(f"{decl.axiom_id}: undeclared variable {node.value!r}")
            if node.op == "call":
                if node.value == "gcd":
                    if len(node.args) < 2 or cls is not ProblemClass.INTEGER_SYSTEM:
                        raise SpecError("gcd takes 2+ integer arguments in INTEGER_SYSTEM only")
                    continue
                sym = symbols.get(str(node.value))
                if sym is None or sym.kind == "VARIABLE" or sym.arity != len(node.args):
                    raise SpecError(f"{decl.axiom_id}: {node.value!r} is not a declared {len(node.args)}-ary symbol")
        constraints.append(Constraint(decl, ast))

    if finite:
        if any(s.kind == "VARIABLE" and s.sort != "Carrier" for s in spec.symbols):
            raise SpecError("FINITE_ALGEBRA constants must have sort Carrier")
    elif any(c.decl.forall or c.decl.exists for c in constraints) and cls is not ProblemClass.FUNCTIONAL_EQUATION:
        raise SpecError("quantified constraints are supported for FINITE_ALGEBRA and FUNCTIONAL_EQUATION only")
    if cls is ProblemClass.REAL_ROOT and (len(var_names) != 1 or len(constraints) != 1 or len(spec.root_box) != 1):
        raise SpecError("REAL_ROOT takes one variable, one equation and one root_box interval")
    if cls is ProblemClass.HYPERGRAPH_COLORING and (spec.symbols or constraints):
        raise SpecError("HYPERGRAPH_COLORING is described by `structure` alone")
    return CompiledProblem(spec, tuple(constraints), var_names, operations, bounds)
