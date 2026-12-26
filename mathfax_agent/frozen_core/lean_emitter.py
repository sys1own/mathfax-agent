"""Deterministic MathIR to LeanTargetSpec (tag 0x02) emission, Lean 4 core `Init` only.

The emitted statements are the sole ground truth: proof builders only ever supply tactic bodies for them.
"""

from __future__ import annotations

from fractions import Fraction

from mathfax_agent.frozen_core.expr_parser import Node
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, Poly, p_clear
from mathfax_agent.schemas.lean_spec import LeanTargetSpec
from mathfax_agent.schemas.mathir import ProblemClass

_OPS = {"==": "=", "!=": "≠", "<=": "≤", ">=": "≥", "and": "∧", "or": "∨", "->": "→"}
ORDERED_RING = ("(R : Type) [CommRing R] [LE R] [LT R] [LawfulOrderLT R] [IsLinearOrder R] [OrderedRing R]")
CHAR_ZERO_RING = "(R : Type) [CommRing R] [IsCharP R 0]"


def expr_to_lean(node: Node) -> str:
    if node.op == "int":
        return str(node.value)
    if node.op == "var":
        return str(node.value)
    if node.op == "call":
        if node.value == "gcd":
            acc = f"(Int.natAbs ({expr_to_lean(node.args[0])} : Int))"
            for a in node.args[1:]:
                acc = f"(Nat.gcd {acc} (Int.natAbs ({expr_to_lean(a)} : Int)))"
            return f"(Int.ofNat {acc})"
        return f"({node.value} {' '.join(expr_to_lean(a) for a in node.args)})"
    if node.op == "neg":
        return f"(-{expr_to_lean(node.args[0])})"
    if node.op == "not":
        return f"(¬ {expr_to_lean(node.args[0])})"
    if node.op == "^":
        return f"({expr_to_lean(node.args[0])}^{node.value})"
    left, right = node.args
    return f"({expr_to_lean(left)} {_OPS.get(node.op, node.op)} {expr_to_lean(right)})"


def _numeral(c: Fraction | int) -> str:
    return f"({c})" if c < 0 else str(c)


def poly_to_lean(poly: Poly, names: list[str], ring: str = "R") -> str:
    """Render an integer-coefficient polynomial as a term of the generic ring."""
    if not poly:
        return f"(0 : {ring})"
    terms = []
    for mono, c in sorted(poly.items(), key=lambda kv: (-sum(kv[0]), [-e for e in kv[0]])):
        if c.denominator != 1:
            raise ValueError("clear denominators before emitting a ring polynomial")
        factors = [f"{n}^{e}" if e > 1 else n for n, e in zip(names, mono, strict=True) if e]
        coeff = _numeral(int(c))
        if not factors:
            terms.append(f"({coeff} : {ring})")
        elif c == 1:
            terms.append("*".join(factors))
        else:
            terms.append("*".join([f"({coeff} : {ring})", *factors]))
    return " + ".join(terms)


def _conj(parts: list[str]) -> str:
    return " ∧\n    ".join(parts) if parts else "True"


def _wrap(spec_body: str, opening: str = "") -> str:
    return f"{opening}namespace Spec\n{spec_body}end Spec\n"


def _finite_algebra(cp: CompiledProblem) -> str:
    op = cp.operations[0].name
    consts = list(cp.var_names)
    binders = f"(n : Nat) ({op} : Fin n → Fin n → Fin n)" + (f" ({' '.join(consts)} : Fin n)" if consts else "")
    parts = []
    for c in cp.constraints:
        body = expr_to_lean(c.ast)
        if c.decl.forall:
            body = f"∀ {' '.join(c.decl.forall)} : Fin n, {body}"
        elif c.decl.exists:
            body = f"∃ {' '.join(c.decl.exists)} : Fin n, {body}"
        parts.append(f"({body})")
    args = " ".join(["n", op, *consts])
    exist_consts = f"∃ {' '.join(consts)} : Fin n, " if consts else ""
    all_consts = f"({' '.join(consts)} : Fin n), " if consts else ""
    all_binder = f"∀ ({op} : Fin n → Fin n → Fin n){' ' + all_consts.rstrip(', ') if consts else ''}, "
    model = f"∃ {op} : Fin n → Fin n → Fin n, {exist_consts}Sat {args}"
    return _wrap(
        f"def Sat {binders} : Prop :=\n    {_conj(parts)}\n"
        f"def PrimalGoal : Prop := ∃ n : Nat, 0 < n ∧ {model}\n"
        f"def DualGoal : Prop := ∀ n : Nat, 0 < n → {all_binder}¬ Sat {args}\n"
        f"def ParametricGoal : Prop := ∀ N : Nat, ∃ n : Nat, N ≤ n ∧ {model}\n"
    )


def _coloring(cp: CompiledProblem) -> str:
    s = cp.spec.structure
    assert s is not None
    edges = ", ".join("[" + ", ".join(map(str, e)) + "]" for e in s.hyperedges)
    return _wrap(
        f"def edges : List (List Nat) := [{edges}]\n"
        f"def Proper (c : Nat → Nat) : Prop :=\n"
        f"    (∀ v, v < {s.vertices} → c v < {s.colors}) ∧ (∀ e ∈ edges, ¬ (∀ v ∈ e, ∀ w ∈ e, c v = c w))\n"
        f"def PrimalGoal : Prop := ∃ c : Nat → Nat, Proper c\n"
        f"def DualGoal : Prop := ∀ c : Nat → Nat, ¬ Proper c\n"
    )


def _integer(cp: CompiledProblem) -> str:
    names = list(cp.var_names)
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault("Nat" if cp.sort_of(n) == "Nat" else "Int", []).append(n)
    binders = " ".join(f"({' '.join(v)} : {t})" for t, v in groups.items())
    parts = _bounds(cp, names) + [expr_to_lean(c.ast) for c in cp.constraints]
    ordered = " ".join(x for v in groups.values() for x in v)
    return _wrap(
        f"def Sat {binders} : Prop :=\n    {_conj(parts)}\n"
        f"def PrimalGoal : Prop := ∃ {binders}, Sat {ordered}\n"
        f"def DualGoal : Prop := ∀ {binders}, ¬ Sat {ordered}\n"
    )


def _ring_hypotheses(cp: CompiledProblem, names: list[str], ring: str) -> list[str]:
    out = []
    for atom in cp.atoms():
        poly = poly_to_lean(p_clear(atom.poly)[0], names, ring)
        out.append({"==": f"{poly} = 0", "!=": f"{poly} ≠ 0", ">=": f"0 ≤ {poly}", ">": f"0 < {poly}"}[atom.rel])
    return out


def _bounds(cp: CompiledProblem, names: list[str]) -> list[str]:
    out = []
    for n in names:
        lo, hi = cp.bounds.get(n, (None, None))
        if lo is not None:
            out.append(f"({_numeral(lo)} ≤ {n})")
        if hi is not None:
            out.append(f"({n} ≤ {_numeral(hi)})")
    return out


def _rational_primal(cp: CompiledProblem, names: list[str]) -> str:
    parts = _bounds(cp, names) + [expr_to_lean(c.ast) for c in cp.constraints]
    binders = f"({' '.join(names)} : Rat)"
    return (f"def SatQ {binders} : Prop :=\n    {_conj(parts)}\n"
            f"def PrimalGoal : Prop := ∃ {' '.join(names)} : Rat, SatQ {' '.join(names)}\n")


def _semialgebraic(cp: CompiledProblem, ideal: bool) -> str:
    names = list(cp.var_names)
    hyps = "".join(f"  {h} →\n" for h in _ring_hypotheses(cp, names, "R"))
    ring = CHAR_ZERO_RING if ideal else ORDERED_RING
    dual = f"def DualGoal : Prop := ∀ {ring} ({' '.join(names)} : R),\n{hyps}  False\n"
    return _wrap(_rational_primal(cp, names) + dual, "open Lean.Grind Std\n")


def _real_root(cp: CompiledProblem) -> str:
    name = cp.var_names[0]
    lo, hi = (Fraction(x) for x in cp.spec.root_box[0])
    body = expr_to_lean(cp.constraints[0].ast.args[0])
    rhs = expr_to_lean(cp.constraints[0].ast.args[1])
    a, b = f"({lo} : Rat)", f"({hi} : Rat)"
    return _wrap(
        f"def P ({name} : Rat) : Rat := {body} - {rhs}\n"
        f"def PrimalGoal : Prop := (P {a} < 0 ∧ 0 < P {b}) ∨ (0 < P {a} ∧ P {b} < 0)\n"
    )  # no impossibility goal: core Lean has no reals, and "no rational root" would not mean "no real root"


def _functional(cp: CompiledProblem) -> str:
    fns = cp.operations
    sorts = {s.sort for s in cp.spec.symbols}
    sort = "Rat" if "Real" in sorts else "Int"
    binders = " ".join(f"({f.name} : {' → '.join([sort] * (f.arity + 1))})" for f in fns)
    args = " ".join(f.name for f in fns)
    parts = []
    for c in cp.constraints:
        body = expr_to_lean(c.ast)
        if c.decl.forall:
            body = f"(∀ {' '.join(c.decl.forall)} : {sort}, {body})"
        elif c.decl.exists:
            body = f"(∃ {' '.join(c.decl.exists)} : {sort}, {body})"
        elif c.ast.op in ("==", "!=") and not any(n.op == "var" for n in c.ast.walk()):
            body = f"(({expr_to_lean(c.ast.args[0])} : {sort}) {_OPS[c.ast.op]} {expr_to_lean(c.ast.args[1])})"
        parts.append(body)
    return _wrap(
        f"def Sat {binders} : Prop :=\n    {_conj(parts)}\n"
        f"def PrimalGoal : Prop := ∃ {binders}, Sat {args}\n"
        f"def DualGoal : Prop := ∀ {binders}, ¬ Sat {args}\n"
    )


def emit(cp: CompiledProblem) -> LeanTargetSpec:
    cls = cp.problem_class
    if cls is ProblemClass.FINITE_ALGEBRA:
        source = _finite_algebra(cp)
    elif cls is ProblemClass.HYPERGRAPH_COLORING:
        source = _coloring(cp)
    elif cls is ProblemClass.INTEGER_SYSTEM:
        source = _integer(cp)
    elif cls in (ProblemClass.REAL_SEMIALGEBRAIC, ProblemClass.POLYNOMIAL_IDEAL):
        source = _semialgebraic(cp, cls is ProblemClass.POLYNOMIAL_IDEAL)
    elif cls is ProblemClass.REAL_ROOT:
        source = _real_root(cp)
    else:
        source = _functional(cp)
    return LeanTargetSpec(
        namespace="Spec", source=source, primal_goal="Spec.PrimalGoal",
        dual_goal="" if cls is ProblemClass.REAL_ROOT else "Spec.DualGoal",
        parametric_goal="Spec.ParametricGoal" if cls is ProblemClass.FINITE_ALGEBRA else None,
    )
