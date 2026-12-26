"""Zero-token `/probe` of a locked run: exact evaluation of a point or a small order, after a clean audit."""

from __future__ import annotations

import json
import math
from fractions import Fraction
from typing import Any

from mathfax_agent.control import probe as probes
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.docs_writer.audit import audit
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, compile_problem
from mathfax_agent.schemas.errors import IntegrityError, MathfaxError, SpecError
from mathfax_agent.schemas.mathir import MathProblemSpec, ProblemClass
from mathfax_agent.service.errors import ServiceError
from mathfax_agent.service.project_service import ProjectStore
from mathfax_agent.sim.oracle_exact_q import evaluate
from mathfax_agent.storage.state_db import StateDB

MAX_ORDER = 100_000
MAX_DIGITS = 200
_COMPARISONS = ("==", "!=", "<=", ">=", "<", ">")


def _bad(detail: str) -> ServiceError:
    return ServiceError(400, "BAD_PROBE", detail)


def _check_values(value: Any, depth: int = 0) -> None:
    """Only finite numbers, short strings and shallow containers may reach the exact evaluator."""
    if depth > 3:
        raise _bad("the point is nested too deeply")
    if isinstance(value, float) and not math.isfinite(value):
        raise _bad("the point contains a non-finite number")
    if isinstance(value, str) and (len(value) > MAX_DIGITS or "e" in value.lower()):
        raise _bad("write values as integers, fractions such as 3/4, or plain decimals")
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 10**MAX_DIGITS:
        raise _bad("a value is too large")
    if isinstance(value, dict | list):
        if len(value) > 500:
            raise _bad("the point has too many entries")
        for item in value.values() if isinstance(value, dict) else value:
            _check_values(item, depth + 1)


def _residuals(cp: CompiledProblem, point: dict[str, Any]) -> list[dict[str, Any]]:
    """Both sides of every constraint at the point, exactly. Only for systems over numbers."""
    numeric = (ProblemClass.INTEGER_SYSTEM, ProblemClass.REAL_SEMIALGEBRAIC, ProblemClass.POLYNOMIAL_IDEAL,
               ProblemClass.REAL_ROOT)
    if cp.problem_class not in numeric:
        return []
    env = {k: Fraction(str(v)) for k, v in point.items() if k in cp.var_names}
    rows = []
    for c in cp.constraints:
        row = {"constraint": c.decl.axiom_id, "expr": c.decl.expr, "holds": bool(evaluate(c.ast, env))}
        if c.ast.op in _COMPARISONS:
            left, right = (evaluate(a, env) for a in c.ast.args)
            row.update(lhs=str(left), rhs=str(right), residual=str(left - right))
        rows.append(row)
    return rows


class ProbeService:
    def __init__(self, store: ProjectStore) -> None:
        self.store = store

    def probe(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        n, point = payload.get("n"), payload.get("point")
        if (n is None) == (point is None):
            raise _bad("give exactly one of n or point")
        if n is not None and (type(n) is not int or not 1 <= n <= MAX_ORDER):
            raise _bad(f"n must be a whole number from 1 to {MAX_ORDER}")
        if point is not None:
            if not isinstance(point, dict) or not point:
                raise _bad("point must be a non-empty JSON object")
            _check_values(point)
        if self.store.integrity(project_id)[0] == "TAMPERED":
            raise ServiceError(409, "AUDIT_FAILED", "the project does not pass `mathfax audit`")
        view = self.store.get(project_id)
        if not view["locked"] or view["running"]:
            raise ServiceError(422, "NOT_PROBEABLE", "probes need a finished run with a sealed INIT_LOCK")
        workspace = self.store.workspace(project_id)
        try:
            audit(workspace, replay_proofs=False)
        except IntegrityError as exc:
            raise ServiceError(409, "AUDIT_FAILED", "the project does not pass `mathfax audit`") from exc
        except MathfaxError as exc:
            raise ServiceError(422, "NOT_PROBEABLE", "the project has no published run to probe") from exc
        db = StateDB(workspace, read_only=True)
        try:
            cp = compile_problem(MathProblemSpec.model_validate(db.get("spec")))
            certs = RunStore(db).certificates()
        finally:
            db.close()
        try:
            if point is not None:
                summary = probes.probe_point(cp, json.dumps(point))
                rows = _residuals(cp, point)
            else:
                summary, rows = probes.probe_order(cp, n, certs), []
        except SpecError as exc:
            raise _bad(str(exc)) from exc
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            raise _bad(f"the input cannot be evaluated: {type(exc).__name__}") from exc
        return {"project_id": project_id, "summary": summary, "rows": rows, "spent_usd": 0.0,
                "note": "a probe is not a certificate"}
