"""Deterministic distillation of solver and kernel artefacts into one compact, scoped diagnosis ($0, no model)."""

from __future__ import annotations

from dataclasses import dataclass

from mathfax_agent.composition.candidate import EngineOutcome
from mathfax_agent.schemas.control_contracts import MathDiagnosisPacket
from mathfax_agent.storage.sealing import SealTag, seal_jcs

MAX_CHARS = 960  # about 320 tokens

ENGINE_TAGS = {
    "FINITE_SAT_CP_MODEL": "SAT", "SMT_THEORY_SOLVE": "SMT", "ALGEBRAIC_IDEAL_GROBNER": "GROEBNER",
    "CONIC_MILP_EXACT_RATIONAL": "FARKAS", "SEMIALGEBRAIC_SOS_PUTINAR": "SOS",
    "RIGOROUS_INTERVAL_AFFINE_DYNAMICAL": "INTERVAL", "LEAN_CIC_STRUCTURAL": "LEAN",
    "EQUATIONAL_ATP_SUPERPOSITION": "EQUATIONAL",
}


@dataclass(frozen=True)
class AdmissionSummary:
    """What the admitter said about one candidate."""

    admitted: bool
    cert_kind: str
    goal: str
    describes: str
    reason: str = ""
    lean_errors: tuple[str, ...] = ()
    certificate_blake3: str | None = None
    trust_tier: str = "TIER_3_UNVERIFIED_HEURISTIC"
    global_scope: bool = False


def _scope(outcome: EngineOutcome, admissions: list[AdmissionSummary], falsified: str | None) -> str:
    good = [a for a in admissions if a.admitted]
    if falsified:
        return "CONJECTURE_FALSIFIED_BY_COUNTERMODEL"
    if any(a.goal == "dual" and a.global_scope for a in good):
        return "GLOBAL_IRREDUCIBLE"
    if any(a.goal == "lemma" for a in good):
        return "PARTIAL_OBSTRUCTION_CERTIFIED"
    if outcome.status in ("NOT_FOUND", "BOUNDED_ONLY"):
        return "SUBSPACE_EXCLUDED"
    if outcome.status in ("ROUNDING_FAILED", "UNKNOWN") or any(a.lean_errors for a in admissions if not a.admitted):
        return "NUMERICAL_OR_SYNTAX_FRICTION"
    return "LOCAL_REPAIRABLE"


def _recommend(scope: str, engine: str) -> tuple[str, ...]:
    if scope == "GLOBAL_IRREDUCIBLE":
        return ("EXHAUSTIVE_INFEASIBILITY_CERT",)
    if scope == "PARTIAL_OBSTRUCTION_CERTIFIED":
        return ("FINITE_MODEL_SYNTHESIS", "OBSTRUCTION_CONJECTURE_PROBE")
    if scope == "SUBSPACE_EXCLUDED":
        return ("SYMBOLIC_FAMILY_LIFT", "ORTHOGONAL_PARADIGM_PIVOT")
    if engine == "SEMIALGEBRAIC_SOS_PUTINAR":
        return ("CERTIFICATE_ANSATZ_PROBE", "ORTHOGONAL_PARADIGM_PIVOT")
    if engine == "SMT_THEORY_SOLVE":
        return ("QUANTIFIED_INSTANTIATION_PROBE", "LEAN_SUBGOAL_DECOMPOSE")
    return ("ORTHOGONAL_PARADIGM_PIVOT",)


def transduce(cycle: int, outcome: EngineOutcome, admissions: list[AdmissionSummary],
              falsified: str | None = None) -> MathDiagnosisPacket:
    scope = _scope(outcome, admissions, falsified)
    tag = ENGINE_TAGS.get(outcome.engine, "ENGINE")
    if tag == "SMT" and outcome.status == "UNKNOWN":
        tag = "SMT_STUCK"
    facts: list[str] = []
    if falsified:
        facts.append(falsified)
    facts += [f"certified {a.cert_kind}: {a.describes}" for a in admissions if a.admitted]
    for a in admissions:
        if not a.admitted:
            first_error = a.lean_errors[0] if a.lean_errors else ""
            facts.append(f"rejected {a.cert_kind}: {a.reason} {first_error}".strip())
    if outcome.detail:
        facts.append(outcome.detail)
    facts += list(outcome.facts)
    facts = [" ".join(f.split())[:220] for f in dict.fromkeys(facts)][:6]
    certified = [a for a in admissions if a.admitted and a.certificate_blake3]
    tier = certified[0].trust_tier if certified else "TIER_3_UNVERIFIED_HEURISTIC"
    recommended = _recommend(scope, outcome.engine)
    text = f"[{tag}] status={outcome.status} scope={scope} trust={tier}\n" + "\n".join(f"- {f}" for f in facts)
    if outcome.diagnostics:
        text += "\nmetrics: " + ", ".join(f"{k}={v:.4g}" for k, v in sorted(outcome.diagnostics.items())[:6])
    text += "\nnext: " + " | ".join(recommended)
    body = {"cycle": cycle, "engine": outcome.engine, "scope": scope, "facts": facts}
    return MathDiagnosisPacket(
        packet_id=seal_jcs(SealTag.CYCLE_BRIEF, body)[:16], cycle_index=cycle, source_engine=outcome.engine,
        causal_scope=scope, trust_tier=tier,
        artifact_cert_blake3=certified[0].certificate_blake3 if certified else None,
        top_k_causal_facts=tuple(facts), quantitative_diagnostics=dict(outcome.diagnostics),
        recommended_next_actions=recommended, block_c_rendered_text=text[:MAX_CHARS])
