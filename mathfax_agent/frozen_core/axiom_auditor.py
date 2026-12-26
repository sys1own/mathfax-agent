"""Strict Tier 1 / Tier 2 gate over a kernel replay."""

from __future__ import annotations

from dataclasses import dataclass

from mathfax_agent.sandbox.lean_worker import LeanResult
from mathfax_agent.schemas.trust_tiers import STANDARD_AXIOMS, TrustTier

COMPILED_REFLECTION_AXIOMS = ("Lean.ofReduceBool", "Lean.ofReduceNat", "Lean.trustCompiler")


@dataclass(frozen=True)
class AxiomVerdict:
    tier: TrustTier | None
    reason: str
    axioms: tuple[str, ...] = ()


def audit(result: LeanResult, theorem: str) -> AxiomVerdict:
    """TIER_1 only for a clean replay on the three standard axioms; compiled reflection caps at TIER_2."""
    if result.banned:
        return AxiomVerdict(None, f"banned constructs: {', '.join(result.banned)}")
    if not result.ok or theorem not in result.axioms:
        return AxiomVerdict(None, "kernel replay failed: " + "; ".join(result.errors)[:600])
    axioms = result.axioms[theorem]
    extra = [a for a in axioms if a not in STANDARD_AXIOMS]
    if not extra:
        return AxiomVerdict(TrustTier.TIER_1_LEAN_KERNEL, "standard axioms only", axioms)
    if all(a in COMPILED_REFLECTION_AXIOMS or "._native." in a for a in extra):
        return AxiomVerdict(TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER, "uses compiled reflection", axioms)
    return AxiomVerdict(None, f"non-standard axioms: {', '.join(extra)}", axioms)
