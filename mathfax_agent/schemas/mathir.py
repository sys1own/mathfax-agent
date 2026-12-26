"""Canonical MathIR (`mathfax.ir.v1`, BLAKE3 tag 0x01): the structured, solver-routable problem specification.

Expressions are strings in the closed grammar `mathfax.expr.v1`, parsed by `frozen_core/expr_parser.py`.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

LEAN_TOOLCHAIN_PIN = "leanprover/lean4:v4.36.0"
MATHLIB_PIN = "NONE_CORE_INIT_ONLY"


class ProblemClass(str, Enum):
    FINITE_ALGEBRA = "FINITE_ALGEBRA"
    HYPERGRAPH_COLORING = "HYPERGRAPH_COLORING"
    INTEGER_SYSTEM = "INTEGER_SYSTEM"
    REAL_SEMIALGEBRAIC = "REAL_SEMIALGEBRAIC"
    POLYNOMIAL_IDEAL = "POLYNOMIAL_IDEAL"
    REAL_ROOT = "REAL_ROOT"
    FUNCTIONAL_EQUATION = "FUNCTIONAL_EQUATION"


class EngineId(str, Enum):
    FINITE_SAT_CP_MODEL = "FINITE_SAT_CP_MODEL"
    SMT_THEORY_SOLVE = "SMT_THEORY_SOLVE"
    EQUATIONAL_ATP_SUPERPOSITION = "EQUATIONAL_ATP_SUPERPOSITION"
    ALGEBRAIC_IDEAL_GROBNER = "ALGEBRAIC_IDEAL_GROBNER"
    CONIC_MILP_EXACT_RATIONAL = "CONIC_MILP_EXACT_RATIONAL"
    SEMIALGEBRAIC_SOS_PUTINAR = "SEMIALGEBRAIC_SOS_PUTINAR"
    RIGOROUS_INTERVAL_AFFINE_DYNAMICAL = "RIGOROUS_INTERVAL_AFFINE_DYNAMICAL"
    LEAN_CIC_STRUCTURAL = "LEAN_CIC_STRUCTURAL"


TaskMode = Literal["EXISTENCE_SYNTHESIS", "REFUTATION_PROOF", "PRIMAL_DUAL_DECIDE", "PARAMETRIC_FAMILY_SYNTHESIS"]
Role = Literal["BACKGROUND_HYPOTHESIS", "TARGET_PREDICATE", "NON_DEGENERACY_GUARD"]
# What the request asserts, so that "a model was found" can be read as the claim being proved or refuted.
ClaimShape = Literal["EXISTS", "UNIVERSAL", "NONEXISTENCE"]
# The constraint of a UNIVERSAL claim that states "the conclusion fails"; the others are its hypotheses.
NEGATED_CONCLUSION = "negated_conclusion"
# The sort an omitted `sort` means in each class. A declared sort is never changed.
_OMITTED_SORT = {"FINITE_ALGEBRA": "Carrier", "REAL_SEMIALGEBRAIC": "Real", "POLYNOMIAL_IDEAL": "Real",
                 "REAL_ROOT": "Real"}


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SymbolDecl(_Frozen):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
    kind: Literal["VARIABLE", "OPERATION", "FUNCTION"] = "VARIABLE"
    sort: Literal["Int", "Nat", "Real", "Carrier"] = "Int"
    arity: int = Field(default=0, ge=0, le=2)
    lower: str | None = None
    upper: str | None = None


class AxiomConstraint(_Frozen):
    axiom_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
    role: Role = "TARGET_PREDICATE"
    expr: str = Field(max_length=600)
    forall: tuple[str, ...] = ()
    exists: tuple[str, ...] = ()


class SanityTestCase(_Frozen):
    case_id: str = Field(pattern=r"^[A-Za-z0-9_\-]{1,32}$")
    description: str = Field(default="", max_length=200)
    expected_satisfies: bool
    assignment: dict[str, Any]


class AssumptionEntry(_Frozen):
    assumption_id: str
    source_phrase: str = Field(max_length=300)
    formal_interpretation: str = Field(max_length=300)
    hazard_class: Literal["DOMAIN_TYPE", "NON_DEGENERACY", "ORDER_STRICTNESS", "COMPACTNESS", "OTHER"] = "OTHER"
    human_approved: bool = False


class HypergraphStructure(_Frozen):
    """Colour `vertices` points with `colors` colours so that no hyperedge is monochromatic."""

    vertices: int = Field(ge=1, le=200)
    colors: int = Field(ge=1, le=8)
    hyperedges: tuple[tuple[int, ...], ...] = Field(max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> HypergraphStructure:
        for e in self.hyperedges:
            if len(e) < 2 or len(set(e)) != len(e) or any(v < 0 or v >= self.vertices for v in e):
                raise ValueError(f"invalid hyperedge {e}")
        return self


class MathProblemSpec(_Frozen):
    schema_version: Literal["mathfax.ir.v1"] = "mathfax.ir.v1"
    spec_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    problem_class: ProblemClass
    task_mode: TaskMode = "PRIMAL_DUAL_DECIDE"
    claim_shape: ClaimShape | None = None
    directive_text: str = Field(default="", max_length=2000)
    symbols: tuple[SymbolDecl, ...] = ()
    constraints: tuple[AxiomConstraint, ...] = ()
    structure: HypergraphStructure | None = None
    root_box: tuple[tuple[str, str], ...] = ()
    routed_engines: tuple[EngineId, ...] = ()
    sanity_cases: tuple[SanityTestCase, ...] = Field(min_length=3, max_length=12)
    assumptions_ledger: tuple[AssumptionEntry, ...] = ()
    lean_toolchain_pin: Literal["leanprover/lean4:v4.36.0"] = LEAN_TOOLCHAIN_PIN
    mathlib_commit_sha: Literal["NONE_CORE_INIT_ONLY"] = MATHLIB_PIN

    @model_validator(mode="before")
    @classmethod
    def _default_sorts(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        declared = data.get("problem_class")
        default = _OMITTED_SORT.get(str(getattr(declared, "value", declared)))
        symbols = data.get("symbols")
        if default and isinstance(symbols, (list, tuple)):
            data = {**data, "symbols": [{**s, "sort": default} if isinstance(s, dict) and "sort" not in s else s
                                        for s in symbols]}
        return data

    @model_serializer(mode="wrap")
    def _omit_unstated_claim(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("claim_shape") is None:  # keeps the seal of a specification that states no claim shape
            data.pop("claim_shape", None)
        return data

    @model_validator(mode="after")
    def _shape(self) -> MathProblemSpec:
        names = [s.name for s in self.symbols]
        if len(set(names)) != len(names):
            raise ValueError("duplicate symbol names")
        ids = [c.axiom_id for c in self.constraints]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate axiom ids")
        if (self.problem_class is ProblemClass.HYPERGRAPH_COLORING) != (self.structure is not None):
            raise ValueError("`structure` is required for HYPERGRAPH_COLORING and only there")
        if self.structure is None and not self.constraints:
            raise ValueError("a specification needs at least one constraint")
        return self
