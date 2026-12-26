"""No dynamic evaluation and no domain vocabulary from the sister agents anywhere in the package."""

from __future__ import annotations

import ast

from conftest import REPO

PACKAGE = REPO / "mathfax_agent"
BANNED_CALLS = {"eval", "exec", "sympify", "compile", "__import__"}
BANNED_TOKENS = ("biofax", "metafax", "artifax", "shbt", "ecoli", "sbml", "tmm_affine", "redheffer")


def test_no_dynamic_evaluation() -> None:
    hits = []
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            bare = isinstance(func, ast.Name) and func.id in BANNED_CALLS
            attr = isinstance(func, ast.Attribute) and func.attr in ("eval", "sympify", "exec")
            if bare or attr:
                hits.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert not hits, hits


def test_no_sister_agent_domain_tokens() -> None:
    hits = []
    for path in PACKAGE.rglob("*"):
        if path.suffix not in (".py", ".json", ".lean", ".lock"):
            continue
        text = path.read_text(encoding="utf-8").lower()
        hits += [f"{path.relative_to(REPO)}: {t}" for t in BANNED_TOKENS if t in text or t in path.name.lower()]
    assert not hits, hits
