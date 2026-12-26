"""Three-tier trusted computing base classification (VERIFIED_MATHFAX_PRETEST_SPEC.md section 2.3)."""

from __future__ import annotations

from enum import Enum

STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})


class TrustTier(str, Enum):
    TIER_1_LEAN_KERNEL = "TIER_1_LEAN_KERNEL"
    TIER_2_INDEPENDENT_PROOF_CHECKER = "TIER_2_INDEPENDENT_PROOF_CHECKER"
    TIER_3_UNVERIFIED_HEURISTIC = "TIER_3_UNVERIFIED_HEURISTIC"


CERTIFYING_TIERS = frozenset({TrustTier.TIER_1_LEAN_KERNEL, TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER})
