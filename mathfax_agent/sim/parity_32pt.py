"""Differential translation check: compiled polynomials against the AST oracle at 32 deterministic points."""

from __future__ import annotations

from fractions import Fraction

from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_eval
from mathfax_agent.sim.oracle_exact_q import evaluate
from mathfax_agent.storage.sealing import file_blake3

POINTS = 32


def sample_points(seed: str, width: int, count: int = POINTS) -> list[list[Fraction]]:
    out = []
    for i in range(count):
        digest = bytes.fromhex(file_blake3(f"{seed}:{i}".encode()))
        out.append([Fraction(digest[2 * j % 32] - 128, digest[(2 * j + 1) % 32] % 7 + 1) for j in range(width)])
    return out


def atoms_agree(cp: CompiledProblem, seed: str) -> bool:
    """True when the conjunction of normalised atoms has the same truth value as the original constraints."""
    names = list(cp.var_names)
    atoms = cp.atoms()
    test = {"==": lambda v: v == 0, "!=": lambda v: v != 0, ">=": lambda v: v >= 0, ">": lambda v: v > 0}
    for point in sample_points(seed, len(names)):
        env = dict(zip(names, point, strict=True))
        within = all((lo is None or env[v] >= lo) and (hi is None or env[v] <= hi)
                     for v, (lo, hi) in cp.bounds.items())
        direct = within and all(evaluate(c.ast, env) for c in cp.constraints)
        if direct != all(test[a.rel](p_eval(a.poly, point)) for a in atoms):
            return False
    return True
