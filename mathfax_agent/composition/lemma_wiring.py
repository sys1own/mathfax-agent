"""Assemble the Lean source that replays one candidate against the locked target."""

from __future__ import annotations

from pathlib import Path

from mathfax_agent.composition.candidate import Candidate
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.lean_spec import LeanTargetSpec

THEOREM = "mathfax_result"
_LRAT = Path(__file__).resolve().parents[1] / "frozen_core" / "lean" / "Lrat.lean"


def goal_statement(target: LeanTargetSpec, candidate: Candidate) -> str:
    if candidate.goal == "primal":
        return target.primal_goal
    if candidate.goal == "dual" and target.dual_goal:
        return target.dual_goal
    if candidate.goal == "parametric" and target.parametric_goal:
        return target.parametric_goal
    if candidate.goal == "lemma" and candidate.statement:
        return candidate.statement
    raise SpecError(f"the locked target has no {candidate.goal} goal")


def assemble(target: LeanTargetSpec, candidate: Candidate) -> str:
    """Library (if needed), the locked target verbatim, auxiliary material, then our statement with their proof."""
    header = ""
    source = target.source
    opening = "open Lean.Grind Std\n"
    if source.startswith(opening):
        header, source = opening, source[len(opening):]
    library = _LRAT.read_text(encoding="utf-8") if candidate.needs_lrat else ""
    body = "\n".join("  " + line if line.strip() else "" for line in candidate.body.rstrip().splitlines())
    preamble = candidate.preamble.rstrip() + "\n\n" if candidate.preamble.strip() else ""
    return (f"{header}{library}\n{source}\n{preamble}"
            f"theorem {THEOREM} : {goal_statement(target, candidate)} := by\n{body}\n")


def target_body(target: LeanTargetSpec) -> str:
    """The part of the target that must appear verbatim in every replayed source."""
    opening = "open Lean.Grind Std\n"
    return target.source[len(opening):] if target.source.startswith(opening) else target.source
