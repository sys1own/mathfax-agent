"""Stage A: does the formal object claim what the request claims?

The pipeline searches for an object satisfying the constraints. A request that asserts something about every case
must therefore be stated as the search for a counterexample, or one lucky instance would certify a false claim.
"""

from __future__ import annotations

import math
import re
from fractions import Fraction

from mathfax_agent.frozen_core.expr_parser import COMPARISONS, Node, to_text
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, Constraint, p_add, p_clear, p_from_ast, p_scale
from mathfax_agent.schemas.certificates import GateFinding
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import NEGATED_CONCLUSION, ProblemClass

_OPENING = re.compile(r"^\W*(?:please\s+)?(?:prove|show|verify|establish|confirm|check|decide|determine|disprove|"
                      r"refute|is it (?:true|the case)|for (?:all|every|each|any)\b|every\b|all\b)", re.I)
_PROOF_VERB = re.compile(r"^\W*(?:please\s+)?(?:prove|show|verify|establish)\b", re.I)
_UNIVERSAL = re.compile(r"\b(?:for (?:all|every|each|any|arbitrary)|every|always|all (?:integers?|naturals?|"
                        r"rationals?|reals?|real numbers?|natural numbers?|positive|negative|nonzero|x|n))\b|∀", re.I)
# wording that asks whether something exists (or does not): such a request is not a claim about every case
_EXISTENCE = re.compile(r"\b(?:find|construct|exhibit|produce|give (?:an?|one)|search for|solve|is there|are there|"
                        r"does there exist|do there exist|there (?:exists?|is|are)|exists?|existence|solutions?|"
                        r"solvable|satisfiable|unsatisfiable|colou?rable|infeasib\w*|feasib\w*|impossib\w*|"
                        r"inconsistent|contradictory|cannot|no)\b", re.I)
_RELATION = re.compile(r"<=|>=|!=|==|[=<>≤≥≠]")
_REALS = re.compile(r"\b(?:reals?|real numbers?)\b|ℝ", re.I)
_DISCRETE = re.compile(r"\b(?:integers?|natural numbers?)\b|[ℤℕ]", re.I)
_ALTERNATION = re.compile(r"\bfor (?:all|every|each|any)\b.*?\bthere (?:exists?|is|are)\b(?!\s+no\b)", re.I | re.S)


def universal_claim(text: str) -> bool:
    """Does the request assert that something holds in every case?"""
    if not text or _EXISTENCE.search(text):
        return False
    if _OPENING.search(text) and _UNIVERSAL.search(text):
        return True
    return bool(_PROOF_VERB.search(text) and _RELATION.search(text))  # "prove x^2 >= 0" means for every x


def _finding(severity: str, code: str, detail: str) -> GateFinding:
    return GateFinding(stage="A_HAZARD_LINT", severity=severity, code=code, detail=detail)


def _conjuncts(node: Node) -> list[Node]:
    return [c for a in node.args for c in _conjuncts(a)] if node.op == "and" else [node]


def _rename(node: Node, names: dict[str, str]) -> Node:
    if node.op == "var" and node.value in names:
        return Node("var", value=names[str(node.value)])
    return Node(node.op, tuple(_rename(a, names) for a in node.args), node.value)


def _key(node: Node, constraint: Constraint) -> str:
    """A form under which two ways of writing the same condition compare equal."""
    bound = constraint.decl.forall or constraint.decl.exists
    node = _rename(node, {name: f"q{i}" for i, name in enumerate(bound)})
    quantifier = "forall " if constraint.decl.forall else "exists " if constraint.decl.exists else ""
    if node.op in COMPARISONS:
        rel, (left, right) = node.op, node.args
        if rel in ("<", "<="):
            rel, left, right = {"<": ">", "<=": ">="}[rel], right, left
        try:
            names = sorted({str(n.value) for n in node.walk() if n.op == "var"})
            poly = p_clear(p_add(p_from_ast(left, names), p_from_ast(right, names), -1))[0]
            if poly:
                divisor = math.gcd(*(int(c) for c in poly.values()))
                if rel in ("==", "!=") and poly[max(poly)] < 0:
                    divisor = -divisor
                poly = p_scale(poly, Fraction(1, divisor))
            return f"{quantifier}{rel} {names} {sorted(poly.items())}"
        except SpecError:
            sides = sorted((to_text(left), to_text(right))) if rel in ("==", "!=") else (to_text(left), to_text(right))
            return f"{quantifier}{rel} {sides}"
    return quantifier + to_text(node)


def check(cp: CompiledProblem) -> list[GateFinding]:
    spec = cp.spec
    text, shape = spec.directive_text, spec.claim_shape
    out: list[GateFinding] = []
    negated = [c for c in cp.constraints if c.decl.axiom_id == NEGATED_CONCLUSION]
    if universal_claim(text) and shape != "UNIVERSAL":
        out.append(_finding("REJECT", "UNIVERSAL_CLAIM_NOT_NEGATED",
                            "the request asserts something about every case; state claim_shape UNIVERSAL with its "
                            "conclusion, so that the search looks for a counterexample"))
    if (_OPENING.search(text) and _ALTERNATION.search(text) and spec.task_mode != "PARAMETRIC_FAMILY_SYNTHESIS"):
        out.append(_finding("REJECT", "UNSUPPORTED_QUANTIFIER_ALTERNATION",
                            "a claim of the form `for every ... there is ...` cannot be stated or negated here"))
    real = cp.problem_class in (ProblemClass.REAL_SEMIALGEBRAIC, ProblemClass.POLYNOMIAL_IDEAL)
    discrete = cp.problem_class in (ProblemClass.INTEGER_SYSTEM, ProblemClass.FUNCTIONAL_EQUATION)
    if (real and _DISCRETE.search(text) and not _REALS.search(text)) or (discrete and _REALS.search(text)):
        out.append(_finding("REJECT", "DOMAIN_NOT_AS_REQUESTED",
                            f"the request's number domain is not the one {cp.problem_class.value} states"))
    if shape != "UNIVERSAL":
        if negated:
            out.append(_finding("REJECT", "CLAIM_SHAPE_MISMATCH",
                                "a negated conclusion belongs to a UNIVERSAL claim only"))
        return out
    if cp.problem_class in (ProblemClass.HYPERGRAPH_COLORING, ProblemClass.REAL_ROOT):
        out.append(_finding("REJECT", "INEXPRESSIBLE_NEGATION",
                            f"a universal claim cannot be negated in {cp.problem_class.value}"))
    if len(negated) != 1 or negated[0].ast.op != "not":
        out.append(_finding("REJECT", "NEGATED_CONCLUSION_MISSING",
                            f"a UNIVERSAL claim needs one constraint `{NEGATED_CONCLUSION}` of the form not (...)"))
        return out
    conclusion = {_key(part, negated[0]) for part in _conjuncts(negated[0].ast.args[0])}
    if negated[0].decl.exists or negated[0].decl.forall:  # the quantifier of the conclusion was flipped
        conclusion = {k.replace("exists ", "forall ", 1) if negated[0].decl.exists
                      else k.replace("forall ", "exists ", 1) for k in conclusion}
    hypotheses = [c for c in cp.constraints if c is not negated[0]]
    assumed = [c.decl.axiom_id for c in hypotheses for part in _conjuncts(c.ast) if _key(part, c) in conclusion]
    if assumed:
        out.append(_finding("REJECT", "CONCLUSION_ASSUMED",
                            f"{assumed} assume what is to be proved, which would prove it vacuously"))
    if hypotheses:
        out.append(_finding("WARNING", "CLAIM_HAS_HYPOTHESES",
                            "the claim is decided only under: " + "; ".join(c.decl.expr for c in hypotheses)))
    return out
