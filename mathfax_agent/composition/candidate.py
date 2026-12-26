"""Untrusted-to-trusted hand-off: engines propose `Candidate`s; only the admitter makes certificates."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from mathfax_agent.schemas.certificates import GLOBAL_SCOPE, ScopeDomainBinding

Goal = Literal["primal", "dual", "parametric", "lemma"]


@dataclass(frozen=True)
class Candidate:
    """A proof attempt. The theorem statement is taken from the locked target (or `statement` for lemmas)."""

    cert_kind: str
    goal: Goal
    body: str  # tactic block proving the goal
    preamble: str = ""  # auxiliary definitions and lemmas, emitted before the theorem
    statement: str = ""  # Lean proposition of a lemma
    needs_lrat: bool = False
    tier: str = "TIER_1_LEAN_KERNEL"
    scope: ScopeDomainBinding = GLOBAL_SCOPE
    witness: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)  # certificate-class specific fields
    isomorphism_hash: str = ""
    describes: str = ""  # one-line human statement
    predicate: dict[str, Any] = field(default_factory=dict)  # machine-readable necessary condition of a lemma


@dataclass(frozen=True)
class EngineOutcome:
    status: str  # CANDIDATE | NOT_FOUND | UNKNOWN | ROUNDING_FAILED | INFEASIBLE_RELAXATION | REJECTED | BOUNDED_ONLY
    engine: str
    candidates: tuple[Candidate, ...] = ()
    detail: str = ""
    diagnostics: dict[str, float] = field(default_factory=dict)
    facts: tuple[str, ...] = ()
