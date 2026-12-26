"""Total finite state machine for a run: every (state, event) pair has a defined successor."""

from __future__ import annotations

from enum import Enum


class State(str, Enum):
    DRAFT = "DRAFT"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    LOCKED = "LOCKED"
    SEARCHING = "SEARCHING"
    CERTIFIED = "CERTIFIED"
    INFEASIBLE = "INFEASIBLE"
    INCONCLUSIVE = "INCONCLUSIVE"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    STALLED = "STALLED"
    FATAL = "FATAL"


class Event(str, Enum):
    GATE_PASSED = "GATE_PASSED"
    GATE_REJECTED = "GATE_REJECTED"
    APPROVED = "APPROVED"
    CYCLE = "CYCLE"
    WITNESS_CERTIFIED = "WITNESS_CERTIFIED"
    REFUTATION_CERTIFIED = "REFUTATION_CERTIFIED"
    FRONTIER_EXHAUSTED = "FRONTIER_EXHAUSTED"
    BUDGET_OUT = "BUDGET_OUT"
    STALL = "STALL"
    INTEGRITY_ANOMALY = "INTEGRITY_ANOMALY"


TERMINAL = frozenset({State.CERTIFIED, State.INFEASIBLE, State.INCONCLUSIVE, State.FATAL})
RESUMABLE = frozenset({State.AWAITING_APPROVAL, State.LOCKED, State.SEARCHING, State.BUDGET_EXHAUSTED, State.STALLED})

_TABLE: dict[tuple[State, Event], State] = {
    (State.DRAFT, Event.GATE_PASSED): State.AWAITING_APPROVAL,
    (State.DRAFT, Event.GATE_REJECTED): State.INCONCLUSIVE,
    (State.AWAITING_APPROVAL, Event.APPROVED): State.LOCKED,
    (State.LOCKED, Event.CYCLE): State.SEARCHING,
    (State.LOCKED, Event.WITNESS_CERTIFIED): State.CERTIFIED,
    (State.LOCKED, Event.REFUTATION_CERTIFIED): State.INFEASIBLE,
    (State.SEARCHING, Event.CYCLE): State.SEARCHING,
    (State.SEARCHING, Event.WITNESS_CERTIFIED): State.CERTIFIED,
    (State.SEARCHING, Event.REFUTATION_CERTIFIED): State.INFEASIBLE,
    (State.SEARCHING, Event.FRONTIER_EXHAUSTED): State.INCONCLUSIVE,
    (State.SEARCHING, Event.BUDGET_OUT): State.BUDGET_EXHAUSTED,
    (State.SEARCHING, Event.STALL): State.STALLED,
    (State.LOCKED, Event.BUDGET_OUT): State.BUDGET_EXHAUSTED,
    (State.BUDGET_EXHAUSTED, Event.CYCLE): State.SEARCHING,
    (State.STALLED, Event.CYCLE): State.SEARCHING,
}


def step(state: State, event: Event) -> State:
    """Undefined transitions are integrity anomalies; terminal states absorb."""
    if event is Event.INTEGRITY_ANOMALY:
        return State.FATAL
    if state in TERMINAL:
        return state
    return _TABLE.get((state, event), State.FATAL)
