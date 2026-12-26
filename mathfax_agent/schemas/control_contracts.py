"""Frozen Layer 0 contracts for Layers 3 and 4 (tags 0x80-0x85 and the Stage B proposal)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CausalScope = Literal[
    "GLOBAL_IRREDUCIBLE", "PARTIAL_OBSTRUCTION_CERTIFIED", "SUBSPACE_EXCLUDED", "LOCAL_REPAIRABLE",
    "CONJECTURE_FALSIFIED_BY_COUNTERMODEL", "NUMERICAL_OR_SYNTAX_FRICTION",
]
TrustTierName = Literal["TIER_1_LEAN_KERNEL", "TIER_2_INDEPENDENT_PROOF_CHECKER", "TIER_3_UNVERIFIED_HEURISTIC"]
Track = Literal["PRIMAL", "DUAL"]
Paradigm = Literal["COMBINATORIAL", "ALGEBRAIC", "ANALYTIC", "INDUCTIVE"]
MathMetaMode = Literal[
    "MODE_RECON_SCOUT", "MODE_PRIMAL_SYNTHESIS", "MODE_DUAL_OBSTRUCTION", "MODE_CROSS_POLLINATE_LIFT",
    "MODE_FORMAL_ASSEMBLY", "MODE_GLOBAL_CLOSURE",
]
ActionType = Literal[
    "ZERO_TOKEN_RECON_SWEEP", "FINITE_MODEL_SYNTHESIS", "SYMBOLIC_FAMILY_LIFT", "QUANTIFIED_INSTANTIATION_PROBE",
    "OBSTRUCTION_CONJECTURE_PROBE", "CERTIFICATE_ANSATZ_PROBE", "LEAN_SUBGOAL_DECOMPOSE",
    "ORTHOGONAL_PARADIGM_PIVOT", "EXHAUSTIVE_INFEASIBILITY_CERT",
]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LocalProbeProposal(_Frozen):
    """Stage B contract: one narrow, locally verifiable move."""

    proposal_id: str = Field(max_length=64)
    track: Track
    action_type: ActionType
    target_node_id: str = Field(max_length=80)
    target_engine: Literal[
        "FINITE_SAT_CP_MODEL", "SMT_THEORY_SOLVE", "EQUATIONAL_ATP_SUPERPOSITION", "ALGEBRAIC_IDEAL_GROBNER",
        "CONIC_MILP_EXACT_RATIONAL", "SEMIALGEBRAIC_SOS_PUTINAR", "RIGOROUS_INTERVAL_AFFINE_DYNAMICAL",
        "LEAN_CIC_STRUCTURAL",
    ]
    finite_domain_bounds: tuple[int, int] | None = None
    symbolic_family_expr: str | None = Field(default=None, max_length=600)
    candidate_witness: dict[str, str] = Field(default_factory=dict, max_length=8)
    smt_instantiations: dict[str, str] = Field(default_factory=dict, max_length=3)
    smt_triggers: tuple[str, ...] = Field(default=(), max_length=4)
    conjectured_obstruction: str | None = Field(default=None, max_length=500)
    ansatz_monomial_basis_or_multiplier: str | None = Field(default=None, max_length=400)
    lean_have_subgoals: tuple[str, ...] = Field(default=(), max_length=5)
    pivot_target_paradigm: Paradigm | None = None
    falsifiable_prediction: str = Field(max_length=240)
    mathlib_lemmas_cited: tuple[str, ...] = Field(default=(), max_length=6)


class PrimalDualNode(_Frozen):
    node_id: str
    track: Track
    node_kind: Literal["OR_STRATEGY", "AND_OBLIGATION_SET"] = "OR_STRATEGY"
    parent_ids: tuple[str, ...] = ()
    paradigm: Paradigm
    label: str = ""
    status: Literal["OPEN", "CERTIFIED", "FALSIFIED", "SUBSPACE_EXCLUDED", "EXHAUSTED", "INCONCLUSIVE"] = "OPEN"
    trust_tier: TrustTierName = "TIER_3_UNVERIFIED_HEURISTIC"
    residual_or_gap: float = 1.0
    certified_finite_n: int = 0
    hierarchy_order: int = 0
    ast_complexity: int = 1
    behavior_descriptor: tuple[float, float, float, float, float] = (0.5, 0.0, 0.0, 0.0, 0.5)
    visits: int = 0
    probe_attempts: int = 0
    q_value: float = 0.0
    certificate_blake3: str | None = None


class CrossTrackCut(_Frozen):
    cut_id: str
    direction: Literal["DUAL_TO_PRIMAL_OBSTRUCTION", "PRIMAL_TO_DUAL_COUNTERMODEL"]
    source_node_id: str
    source_cert_blake3: str
    source_cert_tag: int
    trust_tier: Literal["TIER_1_LEAN_KERNEL", "TIER_2_INDEPENDENT_PROOF_CHECKER"]
    canonical_predicate_jcs: str
    lean_statement: str | None = None
    solver_constraints_compiled: dict[str, str] = Field(default_factory=dict)
    estimated_compression_ratio: float = Field(ge=1.0)
    pruned_node_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _bound_to_part1(self) -> CrossTrackCut:
        allowed = (0x2F,) if self.direction == "DUAL_TO_PRIMAL_OBSTRUCTION" else (0x70, 0x71, 0x72, 0x73, 0x74)
        if self.source_cert_tag not in allowed:
            raise ValueError(f"{self.direction} cut must bind a certificate with tag in {allowed}")
        return self


class MathDiagnosisPacket(_Frozen):
    packet_id: str
    cycle_index: int
    source_engine: str
    causal_scope: CausalScope
    trust_tier: TrustTierName
    artifact_cert_blake3: str | None = None
    top_k_causal_facts: tuple[str, ...] = Field(default=(), max_length=6)
    quantitative_diagnostics: dict[str, float] = Field(default_factory=dict)
    recommended_next_actions: tuple[str, ...] = Field(default=(), max_length=3)
    block_c_rendered_text: str = Field(max_length=1400)


class ProgressReceipt(_Frozen):
    cycle_index: int
    delta_primal: float = 0.0
    delta_subgoal: float = 0.0
    delta_bound: float = 0.0
    delta_obs: float = 0.0
    delta_term: float = 0.0
    delta_total: float = 0.0
    non_entailment_checked: bool = False
    cumulative_obs_credit: float = Field(default=0.0, le=0.45)
    zero_credit_reason: str | None = None


class MetaControllerState(_Frozen):
    cycle_index: int = 0
    active_mode: MathMetaMode = "MODE_RECON_SCOUT"
    log_odds_imp: float = Field(default=0.0, ge=-6.0, le=6.0)
    alpha_primal: float = 1.5
    beta_primal: float = 1.5
    alpha_dual: float = 1.5
    beta_dual: float = 1.5
    primal_consec_fails: int = 0
    rung0_consec_dups: int = 0
    cycles_since_epoch_rollover: int = 0
    rolling_8_progress: tuple[float, ...] = ()
    closing_reserve_active: bool = False
    lyapunov_counters: tuple[int, int, int] = (0, 0, 0)


class EpochSnapshot(_Frozen):
    epoch_digest_blake3: str
    rollover_cycle: int
    block_a_blake3: str
    block_b_rendered: str
    rollover_reason: str


class VerifiedLemmaEntry(_Frozen):
    lemma_blake3: str
    lemma_name: str
    lean_signature: str
    trust_tier: Literal["TIER_1_LEAN_KERNEL", "TIER_2_INDEPENDENT_PROOF_CHECKER"]


class BlockABPrefixLock(_Frozen):
    block_a_blake3: str
    block_b_blake3: str
    block_a_tokens: int = Field(le=4400)
    block_b_tokens: int = Field(le=2400)
