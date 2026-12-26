"""Exact reference semantics of MathIR over the mathematical integers and rationals.

Deliberately independent of the Lean emitter: `Nat` subtraction does not truncate here, so a formalisation
that silently changes meaning in Lean disagrees with this oracle and is caught before locking.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from fractions import Fraction

from mathfax_agent.frozen_core.expr_parser import Node
from mathfax_agent.schemas.errors import SpecError

_RELATIONS: dict[str, Callable[[object, object], bool]] = {
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}


def evaluate(node: Node, env: Mapping[str, object], funcs: Mapping[str, Callable] | None = None):
    """Value of a term (Fraction) or truth value of a formula. Partial operations raise `SpecError`."""
    op = node.op
    if op == "int":
        return Fraction(int(node.value))
    if op == "var":
        if node.value not in env:
            raise SpecError(f"no value for {node.value!r}")
        return Fraction(env[str(node.value)])
    if op == "call":
        args = [evaluate(a, env, funcs) for a in node.args]
        if node.value == "gcd":
            if any(a.denominator != 1 for a in args):
                raise SpecError("gcd of a non-integer")
            return Fraction(math.gcd(*(int(a) for a in args)))
        if not funcs or node.value not in funcs:
            raise SpecError(f"no interpretation for {node.value!r}")
        return Fraction(funcs[str(node.value)](*args))
    if op == "neg":
        return -evaluate(node.args[0], env, funcs)
    if op == "not":
        return not evaluate(node.args[0], env, funcs)
    if op == "^":
        return evaluate(node.args[0], env, funcs) ** int(node.value)
    a = evaluate(node.args[0], env, funcs)
    if op == "and":
        return bool(a) and bool(evaluate(node.args[1], env, funcs))
    if op == "or":
        return bool(a) or bool(evaluate(node.args[1], env, funcs))
    if op == "->":
        return not a or bool(evaluate(node.args[1], env, funcs))
    b = evaluate(node.args[1], env, funcs)
    if op in _RELATIONS:
        return _RELATIONS[op](a, b)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if b == 0:
        raise SpecError("division by zero")
    if op == "/":
        return a / b
    if a.denominator != 1 or b.denominator != 1 or b < 0:
        raise SpecError("`%` needs an integer and a positive integer modulus")
    return Fraction(int(a) % int(b))
