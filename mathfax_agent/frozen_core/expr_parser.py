"""Pratt parser for the closed expression grammar `mathfax.expr.v1`. No dynamic evaluation of any kind.

Precedence, loosest first: `->` (right), `or`, `and`, `not`, one comparison, `+ -`, `* / %`, unary `-`, `^` (right).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from mathfax_agent.schemas.errors import SpecError

MAX_LENGTH = 1200
MAX_DEPTH = 48
MAX_LITERAL = 10**18
MAX_EXPONENT = 12

COMPARISONS = ("==", "!=", "<=", ">=", "<", ">")
BINARY = {"->": 1, "or": 2, "and": 3, **{c: 5 for c in COMPARISONS}, "+": 6, "-": 6, "*": 7, "/": 7, "%": 7}
_TOKEN = re.compile(r"\s*(?:(\d+)|([A-Za-z_][A-Za-z0-9_]*)|(->|==|!=|<=|>=|[-+*/%^<>(),]))")


@dataclass(frozen=True)
class Node:
    op: str
    args: tuple[Node, ...] = ()
    value: int | str | None = None

    def walk(self) -> Iterator[Node]:
        yield self
        for a in self.args:
            yield from a.walk()


def _tokens(text: str) -> list[tuple[str, str]]:
    if len(text) > MAX_LENGTH:
        raise SpecError("expression too long")
    out: list[tuple[str, str]] = []
    pos = 0
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise SpecError(f"unexpected character at offset {pos}: {text[pos:pos + 8]!r}")
        num, name, sym = m.groups()
        if num is not None:
            out.append(("int", num))
        elif name is not None:
            out.append(("sym", name) if name in ("and", "or", "not") else ("name", name))
        else:
            out.append(("sym", sym))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.depth = 0

    def peek(self) -> str | None:
        if self.pos < len(self.tokens) and self.tokens[self.pos][0] == "sym":
            return self.tokens[self.pos][1]
        return None

    def take(self) -> tuple[str, str]:
        if self.pos >= len(self.tokens):
            raise SpecError("unexpected end of expression")
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, sym: str) -> None:
        if self.take() != ("sym", sym):
            raise SpecError(f"expected {sym!r}")

    def expr(self, min_bp: int = 0) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise SpecError("expression nested too deeply")
        left = self.prefix()
        compared = False
        while True:
            op = self.peek()
            bp = BINARY.get(op or "")
            if bp is None or bp < min_bp:
                break
            if op in COMPARISONS:
                if compared:
                    raise SpecError("comparisons do not chain; join them with `and`")
                compared = True
            self.pos += 1
            left = Node(op, (left, self.expr(bp if op == "->" else bp + 1)))
        self.depth -= 1
        return left

    def prefix(self) -> Node:
        kind, text = self.take()
        if kind == "int":
            if int(text) > MAX_LITERAL:
                raise SpecError("integer literal too large")
            return self.power(Node("int", value=int(text)))
        if kind == "name":
            if self.peek() == "(":
                self.pos += 1
                args = [self.expr()]
                while self.peek() == ",":
                    self.pos += 1
                    args.append(self.expr())
                self.expect(")")
                return self.power(Node("call", tuple(args), text))
            return self.power(Node("var", value=text))
        if text == "(":
            inner = self.expr()
            self.expect(")")
            return self.power(inner)
        if text == "-":
            return Node("neg", (self.expr(8),))
        if text == "not":
            return Node("not", (self.expr(4),))
        raise SpecError(f"unexpected token {text!r}")

    def power(self, base: Node) -> Node:
        if self.peek() != "^":
            return base
        self.pos += 1
        kind, text = self.take()
        if kind != "int" or int(text) > MAX_EXPONENT:
            raise SpecError(f"exponent must be an integer literal at most {MAX_EXPONENT}")
        return Node("^", (base,), int(text))


def parse(text: str) -> Node:
    parser = _Parser(_tokens(text))
    node = parser.expr()
    if parser.pos != len(parser.tokens):
        raise SpecError(f"trailing input after expression: {parser.tokens[parser.pos][1]!r}")
    return node


def variables(node: Node) -> set[str]:
    return {str(n.value) for n in node.walk() if n.op == "var"}


def calls(node: Node) -> set[tuple[str, int]]:
    return {(str(n.value), len(n.args)) for n in node.walk() if n.op == "call"}


def to_text(node: Node, parent_bp: int = 0) -> str:
    """Canonical minimal-parenthesis rendering; `parse(to_text(n)) == n`."""
    if node.op == "int":
        return str(node.value)
    if node.op == "var":
        return str(node.value)
    if node.op == "call":
        return f"{node.value}({', '.join(to_text(a) for a in node.args)})"
    if node.op == "neg":
        body, bp = f"-{to_text(node.args[0], 8)}", 7.5
    elif node.op == "not":
        body, bp = f"not {to_text(node.args[0], 4)}", 3.5
    elif node.op == "^":
        inner = to_text(node.args[0], 10)
        return f"{inner}^{node.value}"
    else:
        bp = BINARY[node.op]
        left_bp = bp + 1 if node.op == "->" or node.op in COMPARISONS else bp
        right_bp = bp if node.op == "->" else bp + 1
        body = f"{to_text(node.args[0], left_bp)} {node.op} {to_text(node.args[1], right_bp)}"
    return f"({body})" if bp < parent_bp else body
