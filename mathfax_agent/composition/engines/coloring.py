"""Hypergraph colouring: exact fractional relaxation, DSATUR, and complete SAT with a Lean-checked LRAT proof."""

from __future__ import annotations

from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import coloring_hash
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.sandbox import sat_worker

ENGINE = "FINITE_SAT_CP_MODEL"


def clauses(n: int, k: int, edges: tuple[tuple[int, ...], ...]) -> list[list[int]]:
    """Must mirror `MathfaxLrat.encode` clause for clause: LRAT hints refer to positions in this list."""
    return [[v * k + j + 1 for j in range(k)] for v in range(n)] + [
        [-(v * k + j + 1) for v in e] for e in edges for j in range(k)]


def is_proper(colors: list[int], k: int, edges: tuple[tuple[int, ...], ...]) -> bool:
    return all(0 <= c < k for c in colors) and all(len({colors[v] for v in e}) > 1 for e in edges)


def dsatur(n: int, k: int, edges: tuple[tuple[int, ...], ...]) -> list[int] | None:
    colors: list[int | None] = [None] * n

    def forbidden(v: int) -> set[int]:
        out = set()
        for e in edges:
            if v in e:
                others = {colors[u] for u in e if u != v}
                if len(others) == 1 and None not in others:
                    out.add(others.pop())
        return out

    for _ in range(n):
        v = max((u for u in range(n) if colors[u] is None),
                key=lambda u: (len(forbidden(u)), sum(u in e for e in edges), -u))
        free = [c for c in range(k) if c not in forbidden(v)]
        if not free:
            return None
        colors[v] = free[0]
    result = [int(c) for c in colors if c is not None]
    return result if is_proper(result, k, edges) else None


def fractional_chromatic(n: int, edges: tuple[tuple[int, ...], ...]) -> Fraction | None:
    """max total vertex weight with every independent set weighing at most 1 (exact simplex, n <= 14)."""
    if n > 14:
        return None
    masks = [sum(1 << v for v in e) for e in edges]
    independent = [s for s in range(1, 1 << n) if not any(s & m == m for m in masks)]
    taken = set(independent)
    maximal = [s for s in independent if not any(s | (1 << v) in taken for v in range(n) if not s >> v & 1)]
    rows = [[Fraction(int(bool(s >> v & 1))) for v in range(n)]
            + [Fraction(int(i == j)) for j in range(len(maximal))] + [Fraction(1)] for i, s in enumerate(maximal)]
    cost = [Fraction(-1)] * n + [Fraction(0)] * (len(maximal) + 1)
    while True:
        col = next((j for j, c in enumerate(cost[:-1]) if c < 0), None)  # Bland's rule
        if col is None:
            return cost[-1]
        ratios = [(r[-1] / r[col], i) for i, r in enumerate(rows) if r[col] > 0]
        if not ratios:
            return None
        pivot = min(ratios)[1]
        rows[pivot] = [x / rows[pivot][col] for x in rows[pivot]]
        for i, r in enumerate(rows):
            if i != pivot and r[col]:
                rows[i] = [a - r[col] * b for a, b in zip(r, rows[pivot], strict=True)]
        cost = [a - cost[col] * b for a, b in zip(cost, rows[pivot], strict=True)]


def witness_candidate(cp: CompiledProblem, colors: list[int]) -> Candidate:
    s = cp.spec.structure
    assert s is not None
    listing = ", ".join(map(str, colors))
    return Candidate(
        "FiniteStructureWitnessCert", "primal",
        "exact ⟨fun v => col[v]?.getD 0, by unfold Spec.Proper Spec.edges col; decide +kernel⟩",
        preamble=f"def col : List Nat := [{listing}]", witness={"coloring": colors},
        isomorphism_hash=coloring_hash(colors), describes=f"proper {s.colors}-colouring")


def _lean_ints(xs: tuple[int, ...]) -> str:
    return "[" + ", ".join(f"({x})" if x < 0 else str(x) for x in xs) + "]"


def refutation_candidate(cp: CompiledProblem, lrat: str, cnf_sha: str) -> Candidate:
    s = cp.spec.structure
    assert s is not None
    steps = ",\n  ".join(f"({i}, {_lean_ints(c)}, {_lean_ints(h)})" for i, c, h in sat_worker.parse_lrat(lrat))
    n, k = s.vertices, s.colors
    cnf = clauses(n, k, s.hyperedges)
    return Candidate(
        "LratUnsatCert", "dual",
        f"exact MathfaxLrat.no_coloring {n} {k} Spec.edges steps (by decide +kernel) (by decide +kernel)",
        preamble=f"def steps : List (Nat × List Int × List Nat) := [\n  {steps}]", needs_lrat=True,
        evidence={"checker": "lrat", "encoder": "coloring.v1", "cnf_digest": cnf_sha, "lrat": lrat},
        extra={"num_vars": n * k, "num_clauses": len(cnf), "external_checker": "lean_decide_kernel"},
        describes=f"no proper {k}-colouring exists")


def recon(cp: CompiledProblem) -> EngineOutcome:
    """Cheap scouting: a greedy colouring, or the fractional lower bound."""
    s = cp.spec.structure
    assert s is not None
    colors = dsatur(s.vertices, s.colors, s.hyperedges)
    if colors is not None:
        return EngineOutcome("CANDIDATE", ENGINE, (witness_candidate(cp, colors),), detail="DSATUR colouring")
    bound = fractional_chromatic(s.vertices, s.hyperedges)
    if bound is None:
        return EngineOutcome("NOT_FOUND", ENGINE, detail="DSATUR failed; instance too large for the exact LP")
    fact = (f"fractional chromatic number is {bound}; "
            + ("it exceeds k" if bound > s.colors else f"the LP relaxation is feasible for k={s.colors}, so no "
               "linear/fractional certificate can refute colourability"))
    return EngineOutcome("INFEASIBLE_RELAXATION" if bound <= s.colors else "NOT_FOUND", ENGINE, detail=fact,
                         facts=(fact,), diagnostics={"fractional_chromatic": float(bound), "colors": float(s.colors)})


def solve_sat(cp: CompiledProblem, timeout_s: float = 60.0) -> EngineOutcome:
    s = cp.spec.structure
    assert s is not None
    cnf = clauses(s.vertices, s.colors, s.hyperedges)
    res = sat_worker.solve(s.vertices * s.colors, cnf, timeout_s)
    if res.status == "SAT":
        true = set(res.model)
        colors = [next(j for j in range(s.colors) if v * s.colors + j + 1 in true) for v in range(s.vertices)]
        return EngineOutcome("CANDIDATE", ENGINE, (witness_candidate(cp, colors),), detail="SAT model")
    if res.status == "UNSAT" and res.lrat_verified:
        sha = sat_worker.file_digest(s.vertices * s.colors, cnf)
        return EngineOutcome("CANDIDATE", ENGINE, (refutation_candidate(cp, res.lrat, sha),),
                             detail=f"UNSAT with a verified LRAT proof ({res.checker})")
    return EngineOutcome("UNKNOWN", ENGINE, detail=f"SAT solver returned {res.status}")
