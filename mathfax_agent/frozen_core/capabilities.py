"""The eight orthogonal proof/synthesis engines and what this build can actually do with each."""

from __future__ import annotations

from dataclasses import dataclass

from mathfax_agent.schemas.mathir import EngineId


@dataclass(frozen=True)
class EngineCapability:
    engine: EngineId
    substrate: str
    workers: tuple[str, ...]
    certified_modes: tuple[str, ...]
    implemented: str


CAPABILITIES: dict[EngineId, EngineCapability] = {c.engine: c for c in (
    EngineCapability(EngineId.FINITE_SAT_CP_MODEL, "finite relational and Boolean structures", ("cadical",),
                     ("FiniteStructureWitnessCert", "LratUnsatCert"), "SAT finite-model encoder, LRAT, Lean replay"),
    EngineCapability(EngineId.SMT_THEORY_SOLVE, "multi-sorted first-order theories", ("z3", "cvc5"),
                     ("ExactAlgebraicWitnessCert",),
                     "Z3 models and UNKNOWN detection; cvc5 not called by runs; no Alethe replay"),
    EngineCapability(EngineId.EQUATIONAL_ATP_SUPERPOSITION, "equational theories", (),
                     (), "not implemented: no superposition prover is bundled"),
    EngineCapability(EngineId.ALGEBRAIC_IDEAL_GROBNER, "polynomial ideals over Q", ("mathfax_core_cli",),
                     ("NullstellensatzGrobnerCert",), "bounded-degree exact linear algebra, Lean replay"),
    EngineCapability(EngineId.CONIC_MILP_EXACT_RATIONAL, "polyhedra and integer programs",
                     ("mathfax_core_cli", "pyscipopt"), ("ExactFarkasViprCert",),
                     "exact Farkas, Lean omega; SCIP not called by runs"),
    EngineCapability(EngineId.SEMIALGEBRAIC_SOS_PUTINAR, "polynomial inequalities", ("mathfax_core_cli",),
                     ("PositivstellensatzSosCert",), "Clarabel SDP, exact rational LDL^T rounding, Lean replay"),
    EngineCapability(EngineId.RIGOROUS_INTERVAL_AFFINE_DYNAMICAL, "real enclosures", ("mathfax_core_cli", "flint"),
                     ("IntervalKrawczykWitnessCert",), "Krawczyk and Arb endpoint balls (Tier 2); no ODE engine"),
    EngineCapability(EngineId.LEAN_CIC_STRUCTURAL, "Lean 4 kernel obligations", ("lean",),
                     ("LeanKernelRefutationCert", "LeanConstructiveWitnessCert", "PartialObstructionLemma"),
                     "cold-process kernel replay with axiom audit"),
)}
