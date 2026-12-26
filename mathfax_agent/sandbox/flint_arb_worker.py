"""Isolated FLINT/Arb worker (python-flint, LGPL, dynamically loaded): ball evaluation of a univariate
rational polynomial. Fails closed when python-flint is absent."""

from __future__ import annotations

import json
import sys
from fractions import Fraction
from typing import Any

from mathfax_agent.sandbox.limits import ResourceLimits
from mathfax_agent.sandbox.runner import run_isolated_worker


def _handle_request(req: dict[str, Any]) -> dict[str, Any]:
    try:
        import flint
    except ImportError:
        return {"status": "UNAVAILABLE", "detail": "python-flint not installed"}
    flint.ctx.prec = int(req.get("precision_bits", 128))
    coeffs = [Fraction(c) for c in req["coefficients"]]  # ascending degree
    balls, signs = [], []
    for point in req["points"]:
        p = Fraction(point)
        x = flint.arb(flint.fmpq(p.numerator, p.denominator))
        acc = flint.arb(0)
        for c in reversed(coeffs):
            acc = acc * x + flint.arb(flint.fmpq(c.numerator, c.denominator))
        balls.append(str(acc))
        signs.append(1 if acc > 0 else -1 if acc < 0 else 0)
    return {"status": "OK", "precision_bits": flint.ctx.prec, "evaluations": balls,
            "sign_change_confirmed": len(signs) == 2 and signs[0] * signs[1] == -1,
            "flint_version": getattr(flint, "__FLINT_VERSION__", "unknown")}


def evaluate_endpoints(coefficients: list[str], points: list[str], precision_bits: int = 128) -> dict[str, Any]:
    return run_isolated_worker(
        "mathfax_agent.sandbox.flint_arb_worker",
        {"coefficients": coefficients, "points": points, "precision_bits": precision_bits},
        limits=ResourceLimits(cpu_seconds=20, wall_seconds=30.0))


if __name__ == "__main__":
    sys.stdout.write(json.dumps(_handle_request(json.loads(sys.stdin.read()))))
