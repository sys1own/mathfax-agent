"""Imports may only point downward: layer 0 (schemas, storage) up to layer 5 (documents, CLI)."""

from __future__ import annotations

import ast

from conftest import REPO

PACKAGE = REPO / "mathfax_agent"
LAYERS = {
    "schemas": 0, "storage": 0, "sandbox": 1, "frozen_core": 2, "composition": 2, "sim": 2, "consistency": 2,
    "governance": 3, "control": 4, "docs_writer": 5, "cli": 5, "service": 5, "web": 5,
}


def _layer(module: str) -> int | None:
    parts = module.split(".")
    if parts[0] != "mathfax_agent" or len(parts) < 2:
        return None
    return LAYERS[parts[1]]


def _imports(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative imports are not allowed"
            if node.module == "mathfax_agent":
                names += [f"mathfax_agent.{a.name}" for a in node.names if a.name != "__version__"]
            else:
                names.append(node.module or "")
    return names


def test_every_top_level_module_has_a_layer() -> None:
    top = {p.stem for p in PACKAGE.iterdir() if (p.suffix == ".py" or (p / "__init__.py").is_file())} - {"__init__"}
    assert top <= set(LAYERS), top - set(LAYERS)


def test_the_web_layers_stay_on_their_side() -> None:
    """The service never reaches into the web app or the command line; the web app only calls the service."""
    for path in (PACKAGE / "service").rglob("*.py"):
        for name in _imports(ast.parse(path.read_text(encoding="utf-8"))):
            assert not name.startswith(("mathfax_agent.web", "mathfax_agent.cli")), f"{path.name} imports {name}"
    for path in (PACKAGE / "web").rglob("*.py"):
        for name in _imports(ast.parse(path.read_text(encoding="utf-8"))):
            if name.startswith("mathfax_agent."):
                assert name.split(".")[1] in ("service", "schemas"), f"{path.name} imports {name}"


def test_imports_point_downward() -> None:
    violations = []
    for path in PACKAGE.rglob("*.py"):
        rel = path.relative_to(PACKAGE).with_suffix("")
        if rel.parts[0] == "__init__":
            continue
        own = LAYERS[rel.parts[0]]
        for name in _imports(ast.parse(path.read_text(encoding="utf-8"))):
            target = _layer(name)
            if target is not None and target > own:
                violations.append(f"{rel} (layer {own}) imports {name} (layer {target})")
    assert not violations, violations
