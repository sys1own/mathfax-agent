"""Reliability-guarded routing of non-passing outcomes: numerics can never become impossibility."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

Route = Literal["A_CERTIFIED_OBSTRUCTION", "B_INCOMPLETENESS", "C_INTEGRITY_ANOMALY"]
LYAPUNOV_CAP = (2, 2, 2)

ROUTE_B_STATUSES = frozenset({
    "ROUNDING_FAILED", "INFEASIBLE_RELAXATION", "NOT_FOUND", "UNKNOWN", "TIMEOUT", "BOUNDED_ONLY", "ERROR",
    "REJECTED", "UNAVAILABLE", "INCONCLUSIVE_UNVERIFIED",
})
ROUTE_C_STATUSES = frozenset({"INTEGRITY_MISMATCH", "KERNEL_DISAGREEMENT", "TOOLCHAIN_MISSING"})


def route(status: str, *, certificate_tier: str | None = None) -> Route:
    if status in ROUTE_C_STATUSES:
        return "C_INTEGRITY_ANOMALY"
    if status == "CERTIFIED_REFUTATION" and certificate_tier in (
            "TIER_1_LEAN_KERNEL", "TIER_2_INDEPENDENT_PROOF_CHECKER"):
        return "A_CERTIFIED_OBSTRUCTION"
    # Everything else, including unknown status strings, is incompleteness: the safe direction.
    return "B_INCOMPLETENESS"


@dataclass(frozen=True)
class Lyapunov:
    """Lexicographic escalation budget (b_pass, b_repair, b_exec), each at most 2."""

    b_pass: int = 0
    b_repair: int = 0
    b_exec: int = 0

    def spend(self, counter: Literal["b_pass", "b_repair", "b_exec"]) -> Lyapunov | None:
        value = getattr(self, counter) + 1
        if value > LYAPUNOV_CAP[("b_pass", "b_repair", "b_exec").index(counter)]:
            return None
        return replace(self, **{counter: value})

    def as_tuple(self) -> tuple[int, int, int]:
        return (self.b_pass, self.b_repair, self.b_exec)
