"""Competing primal-dual search: strategy nodes, cross-track cuts, discounted TTTS, log-odds and PUCT-EIG."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_degree
from mathfax_agent.governance.mome_archive import Archive
from mathfax_agent.schemas.control_contracts import MetaControllerState, PrimalDualNode
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.storage.sealing import SealTag, seal_jcs

PRIOR = 1.5
FORGET = 0.90
LOG_ODDS_LIMIT = 6.0
PUCT_C = 1.40
DUAL_ONLY_BELIEF = 0.80  # below this the primal track always keeps a share
MAX_NODE_ATTEMPTS = 3

SHIFT = {
    "recon_small_models": -2.0, "all_small_orders_unsat": 1.6, "primal_progress": -0.9,
    "primal_rejection": 0.35, "countermodel_cut": -0.6, "friction": 0.0,
}


@dataclass(frozen=True)
class Strategy:
    node_id: str
    track: str
    paradigm: str
    engine: str
    actions: tuple[str, ...]  # the first one is the default move
    cost: float = 0.3
    depth: float = 0.3
    can_cut: bool = False

    @property
    def descriptor(self) -> tuple[float, float, float, float, float]:
        paradigm = {"COMBINATORIAL": 0.1, "ALGEBRAIC": 0.4, "ANALYTIC": 0.7, "INDUCTIVE": 0.95}[self.paradigm]
        return (paradigm, 0.0 if self.track == "PRIMAL" else 1.0, self.depth, self.cost, 0.5)


def strategies(cp: CompiledProblem) -> list[Strategy]:
    """The domain-neutral strategy tree of a problem class."""
    s = Strategy
    cls = cp.problem_class
    if cls is ProblemClass.FINITE_ALGEBRA:
        out = [
            s("P.model", "PRIMAL", "COMBINATORIAL", "FINITE_SAT_CP_MODEL", ("FINITE_MODEL_SYNTHESIS",)),
            s("D.sat", "DUAL", "COMBINATORIAL", "FINITE_SAT_CP_MODEL",
              ("OBSTRUCTION_CONJECTURE_PROBE", "FINITE_MODEL_SYNTHESIS"), can_cut=True),
        ]
        if cp.spec.task_mode == "PARAMETRIC_FAMILY_SYNTHESIS":
            out.insert(1, s("P.family", "PRIMAL", "ALGEBRAIC", "ALGEBRAIC_IDEAL_GROBNER",
                            ("SYMBOLIC_FAMILY_LIFT",), cost=0.5, depth=0.8))
        return out
    if cls is ProblemClass.HYPERGRAPH_COLORING:
        return [
            s("P.color", "PRIMAL", "COMBINATORIAL", "FINITE_SAT_CP_MODEL", ("FINITE_MODEL_SYNTHESIS",)),
            s("D.lp", "DUAL", "ANALYTIC", "CONIC_MILP_EXACT_RATIONAL", ("CERTIFICATE_ANSATZ_PROBE",)),
            s("D.sat", "DUAL", "COMBINATORIAL", "FINITE_SAT_CP_MODEL",
              ("ORTHOGONAL_PARADIGM_PIVOT", "EXHAUSTIVE_INFEASIBILITY_CERT"), cost=0.5, depth=0.6),
        ]
    if cls is ProblemClass.INTEGER_SYSTEM:
        return [
            s("P.search", "PRIMAL", "COMBINATORIAL", "ALGEBRAIC_IDEAL_GROBNER", ("FINITE_MODEL_SYNTHESIS",)),
            s("D.modular", "DUAL", "ALGEBRAIC", "ALGEBRAIC_IDEAL_GROBNER",
              ("OBSTRUCTION_CONJECTURE_PROBE", "CERTIFICATE_ANSATZ_PROBE"), can_cut=True),
            s("D.lean", "DUAL", "INDUCTIVE", "LEAN_CIC_STRUCTURAL",
              ("EXHAUSTIVE_INFEASIBILITY_CERT", "LEAN_SUBGOAL_DECOMPOSE"), depth=0.7),
        ]
    if cls is ProblemClass.REAL_ROOT:
        return [s("P.interval", "PRIMAL", "ANALYTIC", "RIGOROUS_INTERVAL_AFFINE_DYNAMICAL",
                  ("FINITE_MODEL_SYNTHESIS",))]
    if cls is ProblemClass.FUNCTIONAL_EQUATION:
        return [
            s("P.ansatz", "PRIMAL", "ALGEBRAIC", "SMT_THEORY_SOLVE",
              ("QUANTIFIED_INSTANTIATION_PROBE", "CERTIFICATE_ANSATZ_PROBE")),
            s("D.smt", "DUAL", "INDUCTIVE", "SMT_THEORY_SOLVE", ("LEAN_SUBGOAL_DECOMPOSE",), depth=0.6),
        ]
    point = s("P.point", "PRIMAL", "ANALYTIC", "SMT_THEORY_SOLVE", ("FINITE_MODEL_SYNTHESIS",))
    if cls is ProblemClass.POLYNOMIAL_IDEAL:
        return [point, s("D.ideal", "DUAL", "ALGEBRAIC", "ALGEBRAIC_IDEAL_GROBNER", ("CERTIFICATE_ANSATZ_PROBE",))]
    linear = all(p_degree(a.poly) <= 1 for a in cp.atoms(strict=False))
    if linear:
        return [point, s("D.farkas", "DUAL", "ANALYTIC", "CONIC_MILP_EXACT_RATIONAL", ("CERTIFICATE_ANSATZ_PROBE",))]
    return [point, s("D.sos", "DUAL", "ANALYTIC", "SEMIALGEBRAIC_SOS_PUTINAR",
                     ("CERTIFICATE_ANSATZ_PROBE",), cost=0.6, depth=0.7)]


def new_node(st: Strategy) -> PrimalDualNode:
    return PrimalDualNode(node_id=st.node_id, track=st.track, paradigm=st.paradigm,
                          label=f"{st.actions[0]}@{st.engine}", behavior_descriptor=st.descriptor)


def cycle_rng(init_lock_digest: str, cycle: int) -> random.Random:
    """BLAKE3(INIT_LOCK || cycle): a resumed run draws exactly the same numbers."""
    return random.Random(int(seal_jcs(SealTag.CHECKPOINT_STATE, [init_lock_digest, cycle]), 16))


def p_impossible(log_odds: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-LOG_ODDS_LIMIT, min(LOG_ODDS_LIMIT, log_odds))))


def shift(state: MetaControllerState, *events: str) -> MetaControllerState:
    value = state.log_odds_imp + sum(SHIFT[e] for e in events)
    return state.model_copy(update={"log_odds_imp": round(max(-LOG_ODDS_LIMIT, min(LOG_ODDS_LIMIT, value)), 6)})


def reward(state: MetaControllerState, track: str, delta: float) -> MetaControllerState:
    """Discounted Beta update: old evidence decays towards the prior."""
    r = min(1.0, max(0.0, delta / 0.08))
    a_key, b_key = ("alpha_primal", "beta_primal") if track == "PRIMAL" else ("alpha_dual", "beta_dual")
    alpha = FORGET * getattr(state, a_key) + (1 - FORGET) * PRIOR + r
    beta = FORGET * getattr(state, b_key) + (1 - FORGET) * PRIOR + (1 - r)
    fails = state.primal_consec_fails
    if track == "PRIMAL":
        fails = 0 if r > 0 else fails + 1
    return state.model_copy(update={a_key: round(alpha, 6), b_key: round(beta, 6), "primal_consec_fails": fails})


def choose_track(state: MetaControllerState, rng: random.Random) -> str:
    """Top-two Thompson sampling tilted by the impossibility belief.

    The weights stay positive and the challenger is drawn at least 18% of the time, so below
    `DUAL_ONLY_BELIEF` neither track is ever shut out.
    """
    p = p_impossible(state.log_odds_imp)
    if state.active_mode == "MODE_GLOBAL_CLOSURE":
        return "DUAL" if p >= 0.5 else "PRIMAL"
    if p >= DUAL_ONLY_BELIEF and (state.active_mode == "MODE_DUAL_OBSTRUCTION" or state.primal_consec_fails >= 5):
        return "DUAL"
    if state.active_mode == "MODE_CROSS_POLLINATE_LIFT":
        return "PRIMAL"
    theta_p = rng.betavariate(state.alpha_primal, state.beta_primal)
    theta_d = rng.betavariate(state.alpha_dual, state.beta_dual)
    w_p, w_d = 0.90 - 0.65 * p, 0.25 + 0.65 * p
    leader = "PRIMAL" if theta_p * w_p >= theta_d * w_d else "DUAL"
    entropy = -(p * math.log2(max(1e-9, p)) + (1 - p) * math.log2(max(1e-9, 1 - p)))
    if rng.random() < 0.82 - 0.27 * entropy:
        return leader
    return "DUAL" if leader == "PRIMAL" else "PRIMAL"


def select_node(
    nodes: dict[str, PrimalDualNode], table: list[Strategy], state: MetaControllerState, archive: Archive,
    rng: random.Random, recommended: tuple[str, ...] = (), tier2_collapse: bool = False, preferred: str = "",
) -> Strategy | None:
    """Pick the open strategy with the best cost-aware PUCT-EIG score on the chosen track."""
    open_ = [s for s in table if nodes[s.node_id].status == "OPEN"]
    if not open_:
        return None
    if state.active_mode == "MODE_CROSS_POLLINATE_LIFT":
        lift = [s for s in open_ if "SYMBOLIC_FAMILY_LIFT" in s.actions]
        if lift:
            return lift[0]
    track = choose_track(state, rng)
    # a primal strategy that has never run gets the cycle after the first dual one, while belief is moderate
    untried = not any(n.visits for n in nodes.values() if n.track == "PRIMAL")
    dual_tried = any(n.visits for n in nodes.values() if n.track == "DUAL")
    if untried and dual_tried and state.active_mode != "MODE_GLOBAL_CLOSURE" \
            and p_impossible(state.log_odds_imp) < DUAL_ONLY_BELIEF:
        track = "PRIMAL"
    candidates = [s for s in open_ if s.track == track] or open_
    parent_visits = sum(n.visits for n in nodes.values())
    beta_qd = 0.50 if tier2_collapse else 0.25

    def score(s: Strategy) -> tuple[float, str]:
        node = nodes[s.node_id]
        eig = (0.5 + 0.25 * any(a in recommended for a in s.actions)) / (1 + node.probe_attempts)
        puct = PUCT_C * (eig / max(0.10, s.cost) ** 0.35) * math.sqrt(parent_visits + 1) / (1 + node.visits)
        cut = 0.30 * 0.5 if s.can_cut else 0.0
        hint = 0.25 if preferred and s.paradigm == preferred else 0.0
        return node.q_value + puct + cut + hint + beta_qd * archive.novelty(s.descriptor), s.node_id

    return max(candidates, key=score)
