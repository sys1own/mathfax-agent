"""Functional equations: SMT probe, then an exact polynomial ansatz checked by Lean's ring normaliser."""

from __future__ import annotations

from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import value_hash
from mathfax_agent.frozen_core.expr_parser import Node, calls, parse, variables
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_from_ast
from mathfax_agent.sandbox import smt_worker
from mathfax_agent.schemas.errors import SpecError

ENGINE = "SMT_THEORY_SOLVE"
MAX_DEGREE = 4


def _smt(node: Node, sort: str) -> str:
    if node.op == "int":
        return str(node.value) if sort == "Int" else f"{node.value}.0"
    if node.op == "var":
        return str(node.value)
    if node.op == "call":
        return f"({node.value} {' '.join(_smt(a, sort) for a in node.args)})"
    if node.op == "^":
        base = _smt(node.args[0], sort)
        return "1" if node.value == 0 else base if node.value == 1 else f"(* {' '.join([base] * int(node.value))})"
    if node.op == "neg":
        return f"(- {_smt(node.args[0], sort)})"
    if node.op == "!=":
        return f"(distinct {_smt(node.args[0], sort)} {_smt(node.args[1], sort)})"
    name = {"==": "=", "->": "=>", "%": "mod", "/": "div" if sort == "Int" else "/", "not": "not"}.get(node.op, node.op)
    return f"({name} {' '.join(_smt(a, sort) for a in node.args)})"


def smtlib(cp: CompiledProblem) -> str:
    sort = "Real" if any(s.sort == "Real" for s in cp.spec.symbols) else "Int"
    lines = [f"(declare-fun {f.name} ({' '.join([sort] * f.arity)}) {sort})" for f in cp.operations]
    for c in cp.constraints:
        body = _smt(c.ast, sort)
        quantified = c.decl.forall or c.decl.exists
        if quantified:
            binder = "forall" if c.decl.forall else "exists"
            body = f"({binder} ({' '.join(f'({v} {sort})' for v in quantified)}) {body})"
        lines.append(f"(assert {body})")
    return "\n".join([*lines, "(check-sat)"])


def smt_probe(cp: CompiledProblem, timeout_ms: int = 2000) -> EngineOutcome:
    out = smt_worker.check_smtlib(smtlib(cp), solver="z3", timeout_ms=timeout_ms)
    status = out.get("status", "unknown")
    return EngineOutcome("UNKNOWN" if status == "unknown" else "NOT_FOUND", ENGINE,
                         detail=f"SMT solver answered {status} ({out.get('reason', 'no certificate')}); "
                                "quantified arithmetic needs an explicit ansatz")


def _solve_linear(rows: list[list[Fraction]], width: int) -> list[Fraction] | None:
    """Reduced row echelon on augmented rows; free unknowns are set to zero."""
    pivots: list[int] = []
    r = 0
    for col in range(width):
        pivot = next((i for i in range(r, len(rows)) if rows[i][col]), None)
        if pivot is None:
            continue
        rows[r], rows[pivot] = rows[pivot], rows[r]
        rows[r] = [v / rows[r][col] for v in rows[r]]
        for i in range(len(rows)):
            if i != r and rows[i][col]:
                rows[i] = [a - rows[i][col] * b for a, b in zip(rows[i], rows[r], strict=True)]
        pivots.append(col)
        r += 1
    if any(row[-1] for row in rows[r:]):
        return None
    solution = [Fraction(0)] * width
    for i, col in enumerate(pivots):
        solution[col] = rows[i][-1]
    return solution


def fit_polynomial(cp: CompiledProblem, degree: int) -> list[Fraction] | None:
    """Coefficients of f(t) = sum c_i t^i satisfying every equation, for one unary function linear in f."""
    if len(cp.operations) != 1 or cp.operations[0].arity != 1:
        return None
    fname = cp.operations[0].name
    rows: list[list[Fraction]] = []
    for c in cp.constraints:
        if c.ast.op != "==" or c.decl.exists:
            return None
        names = list(c.decl.forall)

        def column(index: int | None, c=c, names=names) -> dict:
            """The equation's polynomial with f replaced by the basis monomial t^index (None: f = 0)."""

            def substitute(node: Node) -> dict:
                if node.op == "call" and node.value == fname:
                    inner = substitute(node.args[0])
                    out = {(0,) * len(names): Fraction(1)} if index is not None else {}
                    for _ in range(index or 0):
                        out = _mul(out, inner)
                    return out
                if not calls(node):
                    return p_from_ast(node, names)
                if node.op == "neg":
                    return {k: -v for k, v in substitute(node.args[0]).items()}
                left, right = (substitute(a) for a in node.args)
                if node.op in ("+", "-"):
                    sign = 1 if node.op == "+" else -1
                    return {k: left.get(k, 0) + sign * right.get(k, 0) for k in {*left, *right}}
                if node.op == "*" and not (calls(node.args[0]) and calls(node.args[1])):
                    return _mul(left, right)
                raise SpecError("the equation is not linear in the unknown function")

            lhs, rhs = (substitute(a) for a in c.ast.args)
            return {k: lhs.get(k, 0) - rhs.get(k, 0) for k in {*lhs, *rhs}}

        base = column(None)
        columns = [column(i) for i in range(degree + 1)]
        keys = {k for p in [base, *columns] for k in p}
        for k in keys:
            rows.append([p.get(k, 0) - base.get(k, 0) for p in columns] + [-base.get(k, Fraction(0))])
    return _solve_linear(rows, degree + 1)


def _mul(a: dict, b: dict) -> dict:
    out: dict = {}
    for ka, va in a.items():
        for kb, vb in b.items():
            k = tuple(x + y for x, y in zip(ka, kb, strict=True))
            out[k] = out.get(k, 0) + va * vb
    return out


def parse_function(text: str) -> list[Fraction]:
    """`f(t) = <polynomial in t>` to coefficients, lowest degree first."""
    body = text.split("=", 1)[-1].strip().rstrip(".")
    node = parse(body)
    names = variables(node)
    if len(names) > 1 or calls(node):
        raise SpecError("expected a polynomial in one variable")
    t = names.pop() if names else "t"
    poly = p_from_ast(node, [t])
    return [poly.get((e,), Fraction(0)) for e in range(max((k[0] for k in poly), default=0) + 1)]


def _lean_polynomial(coeffs: list[Fraction], sort: str) -> str:
    terms = []
    for e, c in enumerate(coeffs):
        if not c:
            continue
        if sort == "Int":
            coeff = f"({int(c)} : Int)"
        else:
            coeff = f"(({c.numerator} : Rat) / {c.denominator})"
        terms.append(coeff if e == 0 else f"{coeff} * t^{e}")
    return " + ".join(terms) or f"(0 : {sort})"


def function_candidate(cp: CompiledProblem, coeffs: list[Fraction]) -> EngineOutcome:
    if len(cp.operations) != 1 or cp.operations[0].arity != 1:
        return EngineOutcome("REJECTED", ENGINE, detail="one unary function is supported")
    sort = "Rat" if any(s.sort == "Real" for s in cp.spec.symbols) else "Int"
    if sort == "Int" and any(c.denominator != 1 for c in coeffs):
        return EngineOutcome("REJECTED", ENGINE, detail="non-integer coefficients for an integer function")
    n = len(cp.constraints)
    split = f"refine ⟨{', '.join(['?_'] * n)}⟩\n" if n > 1 else ""
    body = (f"refine ⟨fun t => {_lean_polynomial(coeffs, sort)}, ?_⟩\nunfold Spec.Sat\n{split}"
            "all_goals (intros; first | grind | decide +kernel)")
    fname = cp.operations[0].name
    shown = " + ".join(f"({c})*t^{e}" for e, c in enumerate(coeffs) if c) or "0"
    candidate = Candidate(
        "LeanConstructiveWitnessCert", "primal", body,
        witness={"function": fname, "coefficients": [str(c) for c in coeffs]},
        isomorphism_hash=value_hash("function", [str(c) for c in coeffs]), describes=f"{fname}(t) = {shown}")
    return EngineOutcome("CANDIDATE", ENGINE, (candidate,), detail=f"{fname}(t) = {shown}")


def ansatz(cp: CompiledProblem, max_degree: int = MAX_DEGREE) -> EngineOutcome:
    for degree in range(max_degree + 1):
        try:
            coeffs = fit_polynomial(cp, degree)
        except SpecError as exc:
            return EngineOutcome("REJECTED", ENGINE, detail=str(exc))
        if coeffs is not None:
            return function_candidate(cp, coeffs)
    return EngineOutcome("NOT_FOUND", ENGINE, detail=f"no polynomial solution of degree <= {max_degree}")
