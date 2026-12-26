"""Non-gameable progress: residual, subgoal and bound movement, plus obstruction credit that survives three gates.

Obstruction credit needs (1) a new predicate hash, (2) that the certified predicates so far do not already
entail it (checked semantically with Z3), and (3) it is weighted by how much of the search space it removes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from mathfax_agent.sandbox import smt_worker
from mathfax_agent.schemas.control_contracts import ProgressReceipt

OBS_CEILING = 0.45


def predicate_smt(predicate: dict) -> tuple[str, str] | None:
    """(variable, SMT-LIB formula) for a certified necessary condition, when it has an arithmetic reading."""
    kind = predicate.get("kind")
    if kind == "residue":
        var, p = str(predicate["var"]), int(predicate["p"])
        body = f"(= (mod {var} {p}) 0)"
        return var, body if predicate["zero"] else f"(not {body})"
    if kind == "order_excluded":
        return "order", f"(not (= order {int(predicate['order'])}))"
    return None


def entailed(known: list[dict], new: dict) -> bool | None:
    """Do the known predicates logically imply `new`? None when the question cannot be posed."""
    target = predicate_smt(new)
    if target is None:
        return None
    premises = [x for x in (predicate_smt(k) for k in known) if x]
    names = sorted({v for v, _ in premises} | {target[0]})
    lines = [f"(declare-const {v} Int)" for v in names]
    lines += [f"(assert {body})" for _, body in premises]
    lines += [f"(assert (not {target[1]}))", "(check-sat)"]
    status = smt_worker.check_smtlib("\n".join(lines), solver="z3", timeout_ms=2000).get("status")
    return {"unsat": True, "sat": False}.get(status)


@dataclass
class ProgressInputs:
    cycle_index: int
    residual_before: float = 1.0
    residual_after: float = 1.0
    residual_initial: float = 1.0
    finite_n_before: int = 0
    finite_n_after: int = 0
    subgoal_ratio_delta: float = 0.0
    bound_improvement: float = 0.0
    obstruction_compression: float | None = None  # set when a new certified obstruction arrived
    obstruction_is_new_hash: bool = False
    obstruction_entailed: bool | None = None
    terminal_certificate: bool = False
    obstructions_credited: int = 0
    cumulative_obs: float = 0.0


def score(x: ProgressInputs) -> ProgressReceipt:
    scale = max(x.residual_initial, 1e-12)
    primal = 0.35 * max(0.0, x.residual_before - x.residual_after) / scale
    growth = math.log2(1 + x.finite_n_after) - math.log2(1 + x.finite_n_before)
    primal = min(0.60, primal + 0.25 * min(1.0, max(0.0, growth) / 4))
    subgoal = min(0.60, 0.60 * max(0.0, x.subgoal_ratio_delta))
    bound = min(0.50, 0.50 * max(0.0, x.bound_improvement))
    obs, reason = 0.0, None
    if x.obstruction_compression is not None:
        if not x.obstruction_is_new_hash:
            reason = "gate 1: the predicate was already certified"
        elif x.obstruction_entailed is True:
            reason = "gate 2: the predicate is entailed by earlier certified predicates"
        else:
            leverage = min(1.0, max(0.15, math.log10(max(1.0, x.obstruction_compression)) / 3))
            obs = min(max(0.0, OBS_CEILING - x.cumulative_obs), 0.10 * 0.72 ** x.obstructions_credited * leverage)
    term = 1.0 if x.terminal_certificate else 0.0
    total = primal + subgoal + bound + obs + term
    return ProgressReceipt(
        cycle_index=x.cycle_index, delta_primal=round(primal, 6), delta_subgoal=round(subgoal, 6),
        delta_bound=round(bound, 6), delta_obs=round(obs, 6), delta_term=term, delta_total=round(total, 6),
        non_entailment_checked=x.obstruction_entailed is not None,
        cumulative_obs_credit=round(min(OBS_CEILING, x.cumulative_obs + obs), 6), zero_credit_reason=reason)
