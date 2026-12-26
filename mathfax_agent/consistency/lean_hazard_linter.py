"""Stage A: static hazards that make a Lean statement mean something other than the mathematics intended."""

from __future__ import annotations

from mathfax_agent.frozen_core.expr_parser import Node
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.schemas.certificates import GateFinding
from mathfax_agent.schemas.mathir import ProblemClass


def _finding(severity: str, code: str, detail: str) -> GateFinding:
    return GateFinding(stage="A_HAZARD_LINT", severity=severity, code=code, detail=detail)


def _is_natural(node: Node, cp: CompiledProblem) -> bool:
    """Would Lean elaborate this term in `Nat`? (at least one Nat variable, no Int variable)"""
    sorts = {cp.sort_of(str(n.value)) for n in node.walk() if n.op == "var"}
    return "Nat" in sorts and "Int" not in sorts


def _constant(node: Node) -> int | None:
    if node.op == "int":
        return int(node.value)
    if node.op == "neg":
        inner = _constant(node.args[0])
        return None if inner is None else -inner
    return None


def _shape(node: Node, bound: set[str]) -> str:
    """The term with every quantified variable replaced by the same one."""
    if node.op == "var" and node.value in bound:
        return "*"
    return f"{node.op}:{node.value}({','.join(_shape(a, bound) for a in node.args)})"


def _conjuncts(node: Node) -> list[Node]:
    return [c for a in node.args for c in _conjuncts(a)] if node.op == "and" else [node]


def lint(cp: CompiledProblem) -> list[GateFinding]:
    out: list[GateFinding] = []
    ledger = cp.spec.assumptions_ledger
    domain_approved = any(a.hazard_class == "DOMAIN_TYPE" and a.human_approved for a in ledger)
    for c in cp.constraints:
        axiom = c.decl.axiom_id
        bound = set(c.decl.forall)
        for part in _conjuncts(c.ast):
            if bound and part.op == "!=" and _shape(part.args[0], bound) == _shape(part.args[1], bound):
                out.append(_finding("REJECT", "SELF_DEFEATING_QUANTIFIER",
                                    f"{axiom}: false whenever the quantified variables are equal, so nothing can "
                                    "satisfy it; a law that merely fails somewhere needs `exists`"))
        for node in c.ast.walk():
            if node.op == "-" and _is_natural(node, cp):
                out.append(_finding("WARNING" if domain_approved else "REJECT", "NAT_SUB_TRUNCATION",
                                    f"{axiom}: subtraction over Nat saturates at 0; declare the variables Int"))
            if node.op == "neg" and _is_natural(node, cp):
                out.append(_finding("REJECT", "NAT_NEGATION", f"{axiom}: negation over Nat does not exist"))
            if node.op in ("/", "%") and cp.problem_class is not ProblemClass.HYPERGRAPH_COLORING:
                denominator = _constant(node.args[1])
                if denominator is None or denominator == 0:
                    out.append(_finding("REJECT", "UNGUARDED_DIVISION",
                                        f"{axiom}: Lean totalises x / 0 = 0; use a nonzero literal divisor"))
                elif node.op == "%" and denominator < 0:
                    out.append(_finding("REJECT", "NEGATIVE_MODULUS", f"{axiom}: use a positive modulus"))
                elif node.op == "/" and cp.problem_class in (ProblemClass.INTEGER_SYSTEM,
                                                             ProblemClass.FUNCTIONAL_EQUATION):
                    out.append(_finding("REJECT", "INTEGER_DIVISION",
                                        f"{axiom}: integer division truncates; multiply through instead"))
    if "positive" in cp.spec.directive_text.lower():
        ordered = [c.ast for c in cp.constraints if c.ast.op in (">", ">=", "<", "<=")]
        unguarded = [v for v in cp.var_names
                     if cp.sort_of(v) != "Carrier" and (cp.bounds.get(v, (None, None))[0] or 0) < 1
                     and not any(n.value == v for ast in ordered for n in ast.walk())]
        if unguarded:
            out.append(_finding("WARNING", "POSITIVITY_UNGUARDED",
                                f"the directive says positive but {unguarded} have no positivity guard"))
    return out
