"""Witness and obstruction certificates, translation receipts and the autoformalization audit.

Every certificate is frozen, sealed as BLAKE3(tag || JCS(body without `blake3_commitment`)) and carries the
evidence needed to replay it offline.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mathfax_agent.schemas.trust_tiers import STANDARD_AXIOMS, TrustTier


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ScopeDomainBinding(_Frozen):
    scope_kind: Literal["GLOBAL_FULL_INIT_LOCK", "BOUNDED_SUBDOMAIN", "RELAXED_ASSUMPTION"]
    bounded_domain_spec: str | None = None
    covers_full_init_lock: bool

    @model_validator(mode="after")
    def _consistent(self) -> ScopeDomainBinding:
        if self.covers_full_init_lock != (self.scope_kind == "GLOBAL_FULL_INIT_LOCK"):
            raise ValueError("only a GLOBAL_FULL_INIT_LOCK scope covers the full INIT_LOCK")
        return self


GLOBAL_SCOPE = ScopeDomainBinding(scope_kind="GLOBAL_FULL_INIT_LOCK", covers_full_init_lock=True)


def bounded_scope(spec: str) -> ScopeDomainBinding:
    return ScopeDomainBinding(scope_kind="BOUNDED_SUBDOMAIN", bounded_domain_spec=spec, covers_full_init_lock=False)


class LeanReplay(_Frozen):
    """What the cold fresh-process kernel run actually established."""

    source: str
    theorem: str
    axioms_used: tuple[str, ...]
    verified_kernels: tuple[str, ...]
    lean_version: str


class _BaseCert(_Frozen):
    TAG: ClassVar[int]

    cert_id: str
    init_lock_digest: str
    trust_tier: TrustTier
    checker_binary_id: str
    checker_binary_sha256: str = ""
    lean: LeanReplay | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    blake3_commitment: str | None = None

    @model_validator(mode="after")
    def _tcb(self) -> _BaseCert:
        if self.trust_tier is TrustTier.TIER_3_UNVERIFIED_HEURISTIC:
            raise ValueError("TIER_3 results are never certificates")
        if self.trust_tier is TrustTier.TIER_1_LEAN_KERNEL:
            if self.lean is None or not set(self.lean.axioms_used) <= STANDARD_AXIOMS:
                raise ValueError("TIER_1 requires a kernel replay using only the three standard axioms")
        return self


class BaseObstructionCert(_BaseCert):
    scope_binding: ScopeDomainBinding
    minimal_conflict_axiom_ids: tuple[str, ...] = ()
    translation_receipt_digest: str | None = None
    statement: str


class LeanKernelRefutationCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x27
    cert_kind: Literal["LeanKernelRefutationCert"] = "LeanKernelRefutationCert"


class LratUnsatCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x28
    cert_kind: Literal["LratUnsatCert"] = "LratUnsatCert"
    num_vars: int
    num_clauses: int
    external_checker: Literal["cake_lpr", "mathfax_rup_checker", "lean_decide_kernel"]


class SmtAletheUnsatCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x29
    cert_kind: Literal["SmtAletheUnsatCert"] = "SmtAletheUnsatCert"


class ExactFarkasViprCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x2A
    cert_kind: Literal["ExactFarkasViprCert"] = "ExactFarkasViprCert"
    subkind: Literal["EXACT_Q_FARKAS_RAY", "INTEGER_INFEASIBILITY"]
    farkas_ray_exact_q: tuple[str, ...] = ()
    mip_iis_constraint_names: tuple[str, ...] = ()


class PositivstellensatzSosCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x2B
    cert_kind: Literal["PositivstellensatzSosCert"] = "PositivstellensatzSosCert"
    certificate_form: Literal["PUTINAR_INFEASIBLE", "ARTIN_MULTIPLIER", "DIRECT_SOS"]
    relaxation_degree_d: int
    rounding_max_denom_log2: int
    identity_residual_is_zero: bool


class NullstellensatzGrobnerCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x2C
    cert_kind: Literal["NullstellensatzGrobnerCert"] = "NullstellensatzGrobnerCert"
    characteristic: int = 0
    cofactor_degree: int


class SuperpositionRefutationCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x2D
    cert_kind: Literal["SuperpositionRefutationCert"] = "SuperpositionRefutationCert"


class IntervalEnclosureRefutationCert(BaseObstructionCert):
    TAG: ClassVar[int] = 0x2E
    cert_kind: Literal["IntervalEnclosureRefutationCert"] = "IntervalEnclosureRefutationCert"


class PartialObstructionLemma(BaseObstructionCert):
    TAG: ClassVar[int] = 0x2F
    cert_kind: Literal["PartialObstructionLemma"] = "PartialObstructionLemma"
    obstruction_family: Literal[
        "MODULAR_CONGRUENCE", "CARDINALITY_BOUND", "INVARIANT_MONOVARIANT", "SYMMETRY_BREAKING_ORDER",
        "VALID_INEQUALITY_CUT", "FORBIDDEN_SUBSTRUCTURE", "BOUNDED_DOMAIN_EXCLUSION",
    ]
    necessary_condition_ast_v1: str


class BaseModelWitnessCert(_BaseCert):
    non_degeneracy_verified: bool
    canonical_isomorphism_hash: str
    witness: dict[str, Any]


class FiniteStructureWitnessCert(BaseModelWitnessCert):
    TAG: ClassVar[int] = 0x70
    cert_kind: Literal["FiniteStructureWitnessCert"] = "FiniteStructureWitnessCert"


class ExactAlgebraicWitnessCert(BaseModelWitnessCert):
    TAG: ClassVar[int] = 0x71
    cert_kind: Literal["ExactAlgebraicWitnessCert"] = "ExactAlgebraicWitnessCert"


class IntervalKrawczykWitnessCert(BaseModelWitnessCert):
    TAG: ClassVar[int] = 0x72
    cert_kind: Literal["IntervalKrawczykWitnessCert"] = "IntervalKrawczykWitnessCert"
    strict_interior_containment: bool


class ParameterizedFamilyWitnessCert(BaseModelWitnessCert):
    TAG: ClassVar[int] = 0x73
    cert_kind: Literal["ParameterizedFamilyWitnessCert"] = "ParameterizedFamilyWitnessCert"
    parameter_signature: str
    constructive_formula: str


class LeanConstructiveWitnessCert(BaseModelWitnessCert):
    TAG: ClassVar[int] = 0x74
    cert_kind: Literal["LeanConstructiveWitnessCert"] = "LeanConstructiveWitnessCert"


class SolverTranslationReceipt(_Frozen):
    """Links MathProblemSpec semantics to the exact input a checker consumed (tag 0x77)."""

    spec_seal: str
    encoder: str
    checker_input_sha256: str
    sample_points_checked: int


class ArbBallReceipt(_Frozen):
    """Ball-arithmetic evaluation receipt (tag 0x25)."""

    precision_bits: int
    evaluations: tuple[str, ...]
    sign_change_confirmed: bool


class GateFinding(_Frozen):
    stage: Literal["A_HAZARD_LINT", "B_VACUITY", "C_TRIVIAL_CANARY", "D_SANITY_PROBE", "E_SIGNOFF"]
    severity: Literal["INFO", "WARNING", "REJECT"]
    code: str
    detail: str


class AutoformalizationAudit(_Frozen):
    """Five-stage pre-lock gate report (tag 0x14)."""

    spec_seal: str
    lean_target_seal: str
    findings: tuple[GateFinding, ...]
    sanity_transcript: tuple[str, ...]
    passed: bool


OBSTRUCTION_KINDS: dict[str, type[BaseObstructionCert]] = {
    c.__name__: c for c in (
        LeanKernelRefutationCert, LratUnsatCert, SmtAletheUnsatCert, ExactFarkasViprCert, PositivstellensatzSosCert,
        NullstellensatzGrobnerCert, SuperpositionRefutationCert, IntervalEnclosureRefutationCert,
        PartialObstructionLemma,
    )
}
WITNESS_KINDS: dict[str, type[BaseModelWitnessCert]] = {
    c.__name__: c for c in (
        FiniteStructureWitnessCert, ExactAlgebraicWitnessCert, IntervalKrawczykWitnessCert,
        ParameterizedFamilyWitnessCert, LeanConstructiveWitnessCert,
    )
}
CERT_KINDS: dict[str, type[_BaseCert]] = {**OBSTRUCTION_KINDS, **WITNESS_KINDS}
Certificate = BaseObstructionCert | BaseModelWitnessCert
