"""The eight epistemic gates every certificate passes before it can support a certified verdict."""

from __future__ import annotations

from dataclasses import dataclass

from mathfax_agent.schemas.certificates import BaseModelWitnessCert, BaseObstructionCert, Certificate
from mathfax_agent.schemas.trust_tiers import CERTIFYING_TIERS, STANDARD_AXIOMS, TrustTier


@dataclass(frozen=True)
class GateContext:
    init_lock_digest: str
    lean_source: str  # the locked LeanTargetSpec source
    background_consistent: bool  # from the pre-lock vacuity probe
    residual_is_exact_zero: bool = True
    seen_hashes: frozenset[str] = frozenset()
    degenerate: bool = False
    has_nondegeneracy_guard: bool = False


@dataclass(frozen=True)
class GateResult:
    gate: str
    passed: bool
    detail: str


def phi_lock(cert: Certificate, ctx: GateContext) -> GateResult:
    ok = cert.init_lock_digest == ctx.init_lock_digest
    if ok and cert.lean is not None:
        ok = ctx.lean_source in cert.lean.source
    return GateResult("lock", ok, "bound to the sealed target" if ok else "certificate is not bound to INIT_LOCK")


def phi_nonvac(cert: Certificate, ctx: GateContext) -> GateResult:
    ok = ctx.background_consistent
    return GateResult("nonvac", ok, "background hypotheses consistent" if ok else "vacuous background")


def phi_pure(cert: Certificate, ctx: GateContext) -> GateResult:
    if cert.trust_tier is TrustTier.TIER_1_LEAN_KERNEL:
        ok = cert.lean is not None and set(cert.lean.axioms_used) <= STANDARD_AXIOMS
        return GateResult("pure", ok, "standard axioms" if ok else "Tier 1 claim without a clean replay")
    return GateResult("pure", True, "not a Tier 1 claim")


def phi_fid(cert: Certificate, ctx: GateContext) -> GateResult:
    ok = ctx.residual_is_exact_zero
    return GateResult("fid", ok, "exact residual is zero" if ok else "nonzero or unverified residual")


def phi_active(cert: Certificate, ctx: GateContext) -> GateResult:
    if isinstance(cert, BaseModelWitnessCert):
        ok = bool(cert.witness)
        return GateResult("active", ok, "explicit witness" if ok else "empty witness")
    ok = bool(cert.statement)
    return GateResult("active", ok, "explicit obstruction statement" if ok else "empty statement")


def phi_epistemic(cert: Certificate, ctx: GateContext) -> GateResult:
    ok = cert.trust_tier in CERTIFYING_TIERS
    return GateResult("epistemic", ok, cert.trust_tier.value)


def phi_novel(cert: Certificate, ctx: GateContext) -> GateResult:
    key = cert.canonical_isomorphism_hash if isinstance(cert, BaseModelWitnessCert) else cert.statement
    ok = key not in ctx.seen_hashes
    return GateResult("novel", ok, "new" if ok else "duplicate of a logged certificate")


def phi_nontrivial(cert: Certificate, ctx: GateContext) -> GateResult:
    if isinstance(cert, BaseObstructionCert):
        return GateResult("nontrivial", True, "refutation of the target axioms")
    ok = cert.non_degeneracy_verified and not (ctx.degenerate and not ctx.has_nondegeneracy_guard)
    return GateResult("nontrivial", ok, "non-degenerate" if ok else "degenerate witness")


ALL_GATES = (phi_lock, phi_nonvac, phi_pure, phi_fid, phi_active, phi_epistemic, phi_novel, phi_nontrivial)


def evaluate_all(cert: Certificate, ctx: GateContext) -> tuple[GateResult, ...]:
    return tuple(gate(cert, ctx) for gate in ALL_GATES)
