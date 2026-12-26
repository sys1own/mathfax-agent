"""Isolated Z3 / cvc5 worker over SMT-LIB 2 text. Solver answers alone are TIER_3 evidence."""

from __future__ import annotations

import json
import sys
from typing import Any

from mathfax_agent.sandbox.limits import ResourceLimits
from mathfax_agent.sandbox.runner import run_isolated_worker
from mathfax_agent.schemas.errors import SandboxTimeoutError


def _z3(req: dict[str, Any]) -> dict[str, Any]:
    import z3

    s = z3.Solver()
    s.set("timeout", int(req["timeout_ms"]))
    s.set("random_seed", 0)
    s.from_string(req["smtlib"])
    res = s.check()
    out: dict[str, Any] = {"status": str(res), "solver": f"z3-{z3.get_version_string()}"}
    if res == z3.sat:
        m = s.model()
        out["model"] = {d.name(): str(m[d]) for d in m.decls()}
    elif res == z3.unknown:
        out["reason"] = s.reason_unknown()
    return out


def _text(value: str | bytes) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _cvc5(req: dict[str, Any]) -> dict[str, Any]:
    import cvc5

    tm = cvc5.TermManager()
    solver = cvc5.Solver(tm)
    solver.setOption("tlimit-per", str(int(req["timeout_ms"])))
    solver.setOption("produce-models", "true")
    parser = cvc5.InputParser(solver)
    parser.setStringInput(cvc5.InputLanguage.SMT_LIB_2_6, req["smtlib"], "mathfax")
    symbols = parser.getSymbolManager()
    status = "unknown"
    while True:
        command = parser.nextCommand()
        if command.isNull():
            break
        if command.getCommandName() == "check-sat":
            res = solver.checkSat()
            status = "sat" if res.isSat() else "unsat" if res.isUnsat() else "unknown"
        else:
            command.invoke(solver, symbols)
    return {"status": status, "solver": "cvc5-" + _text(solver.getVersion())}


def _handle_request(req: dict[str, Any]) -> dict[str, Any]:
    if req.get("solver") == "cvc5":
        if "(check-sat)" not in req["smtlib"]:
            req = {**req, "smtlib": req["smtlib"] + "\n(check-sat)\n"}
        return _cvc5(req)
    return _z3(req)


def check_smtlib(smtlib: str, *, solver: str = "z3", timeout_ms: int = 5000) -> dict[str, Any]:
    wall = timeout_ms / 1000.0 + 10.0
    try:
        return run_isolated_worker(
            "mathfax_agent.sandbox.smt_worker", {"smtlib": smtlib, "solver": solver, "timeout_ms": timeout_ms},
            limits=ResourceLimits(cpu_seconds=int(wall) + 5, wall_seconds=wall))
    except SandboxTimeoutError as exc:
        return {"status": "unknown", "reason": str(exc), "solver": solver}


if __name__ == "__main__":
    sys.stdout.write(json.dumps(_handle_request(json.loads(sys.stdin.read()))))
