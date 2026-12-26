"""TeX for the locked constraints, generated from the parsed expression tree so that it cannot drift from it."""

from __future__ import annotations

import re
from typing import Any

from mathfax_agent.frozen_core.expr_parser import BINARY, COMPARISONS, Node, parse
from mathfax_agent.schemas.errors import SpecError

_SYMBOL = {"==": "=", "!=": r"\neq", "<=": r"\le", ">=": r"\ge", "<": "<", ">": ">", "+": "+", "-": "-",
           "*": r"\cdot", "/": r"\mathbin{/}", "%": r"\bmod", "and": r"\land", "or": r"\lor", "->": r"\Rightarrow"}
_INDEXED = re.compile(r"^([A-Za-z])_?(\d+)$")


def _name(name: str) -> str:
    indexed = _INDEXED.match(name)
    if indexed:
        return f"{indexed.group(1)}_{{{indexed.group(2)}}}"
    escaped = name.replace("_", r"\_")
    return escaped if len(name) == 1 else rf"\mathit{{{escaped}}}"


def to_tex(node: Node, parent_bp: float = 0) -> str:
    if node.op == "int":
        return str(node.value)
    if node.op == "var":
        return _name(str(node.value))
    if node.op == "call":
        head = str(node.value).replace("_", r"\_")
        return rf"\operatorname{{{head}}}({', '.join(to_tex(a) for a in node.args)})"
    if node.op == "^":
        return f"{{{to_tex(node.args[0], 10)}}}^{{{node.value}}}"
    if node.op == "neg":
        body, bp = f"-{to_tex(node.args[0], 8)}", 7.5
    elif node.op == "not":
        body, bp = rf"\lnot {to_tex(node.args[0], 4)}", 3.5
    else:
        bp = BINARY[node.op]
        left = bp + 1 if node.op == "->" or node.op in COMPARISONS else bp
        right = bp if node.op == "->" else bp + 1
        body = f"{to_tex(node.args[0], left)} {_SYMBOL[node.op]} {to_tex(node.args[1], right)}"
    return rf"\left({body}\right)" if bp < parent_bp else body


def constraints_tex(spec: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for c in spec.get("constraints", []):
        try:
            tex = to_tex(parse(c["expr"]))
        except SpecError:
            tex = ""
        rows.append({"id": c["axiom_id"], "role": c.get("role", ""), "expr": c["expr"], "tex": tex})
    return rows
