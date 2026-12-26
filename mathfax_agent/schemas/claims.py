"""What a verdict means for the claim a request made.

Exit codes and verdict names describe the search (a model was found, or none exists). For a universal claim the
search is for a counterexample, so the two read the other way round; these functions say it in words.
"""

from __future__ import annotations

from typing import Any

from mathfax_agent.schemas.mathir import NEGATED_CONCLUSION

MODEL = "CERTIFIED_MODEL_FOUND"
NONE_EXISTS = "DEFINITIVE_INFEASIBILITY_CERTIFIED"


def _negated(expr: str) -> str:
    """The conclusion inside `not (...)`, as the formaliser writes it."""
    return expr[5:-1] if expr.startswith("not (") and expr.endswith(")") else f"not ({expr})"


def _quantified(constraint: dict[str, Any]) -> str:
    """A condition with its quantifiers, without which "op(x, y) != op(y, x)" reads as a law of every pair."""
    every, some = constraint.get("forall"), constraint.get("exists")
    if not (every or some):
        return constraint["expr"]
    words = [f"for all {', '.join(every)}"] if every else []
    words += [f"for some {', '.join(some)}"] if some else []
    return f"({' '.join(words)}: {constraint['expr']})"


def claim_statement(spec: dict[str, Any]) -> str | None:
    """One line saying what is claimed, from the dumped specification. None when it states no claim shape."""
    shape = spec.get("claim_shape")
    if not shape:
        return None
    constraints = spec.get("constraints") or []
    if spec.get("structure"):
        parts = ["a proper colouring of the given hypergraph"]
    else:
        parts = [_quantified(c) for c in constraints if c["axiom_id"] != NEGATED_CONCLUSION]
    for symbol in spec.get("symbols") or []:  # declared bounds are conditions of the claim like any other
        parts += [f"{symbol['name']} {sign} {symbol[end]}" for end, sign in (("lower", ">="), ("upper", "<="))
                  if symbol.get(end) is not None]
    conditions = " and ".join(parts)
    if shape == "UNIVERSAL":
        negated = next((c for c in constraints if c["axiom_id"] == NEGATED_CONCLUSION), None)
        if negated is None:
            return None
        flipped = negated.get("exists") or negated.get("forall")
        names = list(flipped or [s["name"] for s in spec.get("symbols") or [] if s.get("kind") == "VARIABLE"])
        structure = [s["name"] for s in spec.get("symbols") or [] if s.get("kind") != "VARIABLE"]
        scope = f"For every {', '.join(structure or names)}" if (structure or names) else "Always"
        body = _negated(negated["expr"])
        if flipped:
            body = f"{'for all' if negated.get('exists') else 'there is'} {', '.join(flipped)}: {body}"
        return f"{scope}: {f'if {conditions}, then ' if conditions else ''}{body}"
    lead = "No object satisfies" if shape == "NONEXISTENCE" else "Some object satisfies"
    return f"{lead}: {conditions}"


def _shown(witness: dict[str, Any] | None) -> str:
    if not witness:
        return ""
    if witness.get("assignment"):
        return ": " + ", ".join(f"{k} = {v}" for k, v in witness["assignment"].items())
    if witness.get("order"):
        return f": a structure of order {witness['order']}"
    return ""


def claim_outcome(spec: dict[str, Any], verdict: str | None, witness: dict[str, Any] | None = None) -> str | None:
    """PROVED, REFUTED or UNDECIDED, in words."""
    shape = spec.get("claim_shape")
    if not shape:
        return None
    if verdict == NONE_EXISTS:
        return {"UNIVERSAL": "CLAIM PROVED: no counterexample exists",
                "NONEXISTENCE": "CLAIM PROVED: no such object exists",
                "EXISTS": "CLAIM REFUTED: no such object exists"}[shape]
    if verdict == MODEL:
        return {"UNIVERSAL": f"CLAIM REFUTED by a counterexample{_shown(witness)}",
                "NONEXISTENCE": f"CLAIM REFUTED: such an object exists{_shown(witness)}",
                "EXISTS": f"CLAIM PROVED: such an object exists{_shown(witness)}"}[shape]
    return "CLAIM UNDECIDED: neither proved nor refuted"
