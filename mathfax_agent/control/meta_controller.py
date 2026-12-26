"""Six-mode meta controller and the three-tier stall detector."""

from __future__ import annotations

from mathfax_agent.governance.primal_dual_engine import MAX_NODE_ATTEMPTS, p_impossible
from mathfax_agent.schemas.control_contracts import MetaControllerState

PIVOT_WINDOW, PIVOT_FLOOR = 5, 0.02
CLOSURE_WINDOW, CLOSURE_FLOOR = 8, 0.01
MAX_UNUSABLE = 3


def next_mode(state: MetaControllerState, *, cycle: int, unlifted_models: bool, pending_certificate: bool) -> str:
    if cycle == 0:
        return "MODE_RECON_SCOUT"
    if pending_certificate:
        return "MODE_FORMAL_ASSEMBLY"
    if state.closing_reserve_active or _stalled(state, CLOSURE_WINDOW, CLOSURE_FLOOR):
        return "MODE_GLOBAL_CLOSURE"
    if unlifted_models:
        return "MODE_CROSS_POLLINATE_LIFT"
    p = p_impossible(state.log_odds_imp)
    if p >= 0.80:
        return "MODE_DUAL_OBSTRUCTION"
    return "MODE_PRIMAL_SYNTHESIS" if p <= 0.50 else "MODE_DUAL_OBSTRUCTION"


def _stalled(state: MetaControllerState, window: int, floor: float) -> bool:
    recent = state.rolling_8_progress[-window:]
    return len(recent) >= window and sum(recent) < floor


def stall_level(state: MetaControllerState) -> str | None:
    """Tier 1 is per node (attempt cap); tier 2 asks for a pivot; tier 3 closes the run."""
    if _stalled(state, CLOSURE_WINDOW, CLOSURE_FLOOR):
        return "CLOSE"
    if state.rung0_consec_dups >= 2 or _stalled(state, PIVOT_WINDOW, PIVOT_FLOOR):
        return "PIVOT"
    return None


def node_exhausted(probe_attempts: int) -> bool:
    return probe_attempts >= MAX_NODE_ATTEMPTS
