"""$0.00 preflight: refuse empty, binary or non-mathematical requests before any directory or call exists."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from mathfax_agent.frozen_core.mathir_compiler import compile_problem
from mathfax_agent.schemas.errors import PreflightRefused, SpecError
from mathfax_agent.schemas.mathir import MathProblemSpec

MAX_DIRECTIVE_CHARS = 20_000
MAX_PLAIN_CHARS = 2000  # the specification records a plain-language directive verbatim, up to this length
MATH_WORDS = re.compile(
    r"\b(integers?|naturals?|rationals?|reals?|primes?|graphs?|vertex|vertices|edges?|colou?r(?:able|ing)?|"
    r"equations?|inequalit\w+|polynomials?|functions?|magmas?|semigroups?|quasigroups?|groups?|rings?|fields?|"
    r"lattices?|matri(?:x|ces)|sets?|theorems?|lemmas?|prove|disprove|solutions?|roots?|infeasib\w+|feasib\w+|"
    r"satisfiab\w+|commutative|associative|idempotent|modulo|divisib\w+|gcd|ramsey|diophantine)\b", re.I)
# number puzzles stated wholly in words; narrow phrasings, so that recipes and business prose stay refused
MATH_PHRASES = re.compile(
    r"\b(?:(?:square|cube|sum|product|difference) (?:is|equals?) -?\d+|numbers? (?:whose|such that)|"
    r"perfect (?:square|cube)s?)\b", re.I)
MATH_SYMBOLS = re.compile(r"(<=|>=|!=|==|[=<>≤≥≠∀∃∑∏√^]|\bmod\b|\d\s*[-+*/]\s*\d|[a-z]\s*\(\s*[a-z])", re.I)


@dataclass(frozen=True)
class Preflight:
    spec: MathProblemSpec | None  # None: natural language that still has to be formalised
    directive: str


def _refuse(reason: str) -> PreflightRefused:
    return PreflightRefused(f"preflight refused: {reason}")


def _looks_like_a_path(source: str) -> bool:
    if source.lower().endswith((".json", ".lean", ".txt")):
        return True
    return "/" in source and not any(c.isspace() or c in "=<>^*+" for c in source)


def read_input(source: str, allow_file: bool = True) -> str:
    """`--spec` accepts a file path or the text itself. A server passes `allow_file=False`."""
    if "\x00" in source:
        raise _refuse("the directive contains control characters")
    if allow_file and len(source) < 1024 and "\n" not in source and not source.lstrip().startswith("{"):
        path = Path(source)
        try:
            if path.is_file():
                return path.read_text(encoding="utf-8")
            if _looks_like_a_path(source.strip()):
                raise _refuse(f"no such specification file: {source.strip()[:200]}")
        except (OSError, UnicodeDecodeError) as exc:
            raise _refuse(f"the specification file is unreadable: {type(exc).__name__}") from exc
    return source


def preflight(source: str, allow_file: bool = True) -> Preflight:
    text = read_input(source, allow_file).strip()
    if not text:
        raise _refuse("the directive is empty")
    if any(ord(c) < 32 and c not in "\n\r\t" or ord(c) == 127 for c in text):
        raise _refuse("the directive contains control characters")
    if len(text) > MAX_DIRECTIVE_CHARS:
        raise _refuse(f"the directive exceeds {MAX_DIRECTIVE_CHARS} characters")
    if text.startswith("{"):
        try:
            spec = MathProblemSpec.model_validate(json.loads(text))
            compile_problem(spec)
        except (ValueError, ValidationError, SpecError) as exc:
            raise _refuse(f"invalid MathIR specification: {str(exc)[:600]}") from exc
        return Preflight(spec, spec.directive_text)
    if len(text) > MAX_PLAIN_CHARS:
        raise _refuse(f"plain-language text is limited to {MAX_PLAIN_CHARS} characters; give MathIR JSON instead")
    words, symbols = MATH_WORDS.findall(text) + MATH_PHRASES.findall(text), MATH_SYMBOLS.findall(text)
    if not (len(set(w.lower() for w in words)) >= 2 or (words and symbols) or len(symbols) >= 2):
        raise _refuse("no mathematical problem was recognised in the directive")
    return Preflight(None, text)
