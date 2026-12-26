"""Real polynomial systems: exact rational Positivstellensatz / Farkas certificates and rational witnesses.

The float SDP only proposes. A certificate exists solely when the Rust runtime closes the identity exactly over
Q and Lean re-checks it over an arbitrary ordered commutative ring.
"""

from __future__ import annotations

import itertools
import math
from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import value_hash
from mathfax_agent.frozen_core.lean_emitter import poly_to_lean
from mathfax_agent.frozen_core.mathir_compiler import (
    Atom,
    CompiledProblem,
    Poly,
    p_add,
    p_clear,
    p_const,
    p_degree,
    p_from_json,
    p_json,
    p_mul,
    p_scale,
    p_var,
)
from mathfax_agent.sandbox import rust_worker
from mathfax_agent.sim.oracle_exact_q import evaluate

ENGINE = "SEMIALGEBRAIC_SOS_PUTINAR"
ZERO_GRID = (Fraction(-2), Fraction(-1), Fraction(-1, 2), Fraction(0), Fraction(1, 2), Fraction(1), Fraction(2))


def _relations(cp: CompiledProblem) -> tuple[list[tuple[int, Atom]], list[tuple[int, Atom]]]:
    """(index, atom) for equalities and for inequalities, with integer-cleared polynomials."""
    eqs, ineqs = [], []
    for k, atom in enumerate(cp.atoms()):
        cleared = Atom(atom.axiom_id, atom.rel, p_clear(atom.poly)[0])
        if atom.rel == "==":
            eqs.append((k, cleared))
        elif atom.rel in (">=", ">"):
            ineqs.append((k, cleared))
    return eqs, ineqs


def _rational_zeros(poly: Poly, n: int) -> list[list[str]]:
    if n > 4:
        return []
    out = []
    for point in itertools.product(ZERO_GRID, repeat=n):
        if sum(c * math.prod(v**e for v, e in zip(point, m, strict=True)) for m, c in poly.items()) == 0:
            out.append([str(v) for v in point])
    return out[:24]


def _call_sos(n: int, target: Poly, ineqs: list[Poly], eqs: list[Poly], degree: int, zeros: list) -> dict:
    return rust_worker.call("sos_solve", {
        "nvars": n, "target": p_json(target), "inequalities": [p_json(p) for p in ineqs],
        "equalities": [p_json(p) for p in eqs], "degree": degree, "zeros": zeros}, timeout_s=90)


def _lcm(values) -> int:
    return math.lcm(1, *values)


def _integral_terms(cert: dict, n: int) -> tuple[list[tuple[Fraction, Poly, Poly]], list[Poly], int]:
    """Rescale so that every square, weight and multiplier is integral: returns (terms, multipliers, L)."""
    raw = []
    for block in cert["blocks"]:
        weight = p_from_json(block["weight"], n)
        for square in block["squares"]:
            poly, k = p_clear(p_from_json(square["poly"], n))
            coeff = Fraction(square["c"]) / (k * k)
            if coeff and poly:
                raw.append((coeff, poly, weight))
    lambdas = [p_from_json(m, n) for m in cert["multipliers"]]
    scale = _lcm([c.denominator for c, _, _ in raw] + [c.denominator for lam in lambdas for c in lam.values()])
    return ([(c * scale, q, w) for c, q, w in raw], [p_scale(lam, scale) for lam in lambdas], scale)


def _proof_body(cp: CompiledProblem, cert: dict, ineqs: list[tuple[int, Atom]], eqs: list[tuple[int, Atom]],
                target_const: Fraction | None, multiplier: Poly | None, strict_index: int | None) -> str:
    """Lean: each weighted square is nonnegative, the sum plus the equality terms equals the target, linarith."""
    names = list(cp.var_names)
    n = len(names)
    atoms = cp.atoms()
    hyps = " ".join(f"h{k}" for k in range(len(atoms)))
    lines = [f"intro R _ _ _ _ _ _ {' '.join(names)} {hyps}".rstrip()]
    weak: dict[int, str] = {}
    for k, atom in ineqs:
        weak[k] = f"h{k}"
        if atom.rel == ">":
            lines.append(f"have w{k} := Std.le_of_lt h{k}")
            weak[k] = f"w{k}"
    terms, lambdas, scale = _integral_terms(cert, n)
    one = p_const(1, n)
    used_weights = {tuple(sorted(a.poly.items())): k for k, a in ineqs}
    pieces = []
    for i, (coeff, square, weight) in enumerate(terms):
        sq = f"({poly_to_lean(square, names)})^2"
        c = f"(({int(coeff)}:R))"
        lines.append(f"have s{i} : (0:R) ≤ {sq} := OrderedRing.sq_nonneg")
        lines.append(f"have t{i} : (0:R) ≤ {c} * {sq} := OrderedRing.mul_nonneg (by grind) s{i}")
        if weight == one:
            pieces.append(f"({c} * {sq})")
        else:
            k = used_weights[tuple(sorted(weight.items()))]
            g = f"({poly_to_lean(weight, names)})"
            lines.append(f"have m{i} : (0:R) ≤ ({c} * {sq}) * {g} := OrderedRing.mul_nonneg t{i} {weak[k]}")
            pieces.append(f"(({c} * {sq}) * {g})")
    total = " + ".join(pieces) or "(0:R)"
    eq_terms = []
    for (k, atom), lam in zip(eqs, lambdas, strict=True):
        if lam:
            eq_terms.append((k, f"({poly_to_lean(lam, names)}) * ({poly_to_lean(atom.poly, names)})"))
    lhs = total + "".join(f" + {t}" for _, t in eq_terms)
    if multiplier is None:
        assert target_const is not None
        rhs = f"(({int(target_const * scale)}:R))"
    else:
        rhs = poly_to_lean(p_scale(p_mul(multiplier, p_scale(atoms[strict_index].poly, -1)), scale), names)
    lines.append(f"have key : {lhs} = {rhs} := by grind")
    for j, (k, term) in enumerate(eq_terms):
        lines.append(f"have z{j} : {term} = 0 := by rw [h{k}]; grind")
    zeros = "".join(f", z{j}" for j in range(len(eq_terms)))
    lines.append(f"have total : (0:R) ≤ {rhs} := by\n  rw [← key{zeros}]\n  grind")
    lines.append("have one : (0:R) < 1 := OrderedRing.zero_lt_one")
    if multiplier is None:
        lines.append("grind")
    else:
        assert strict_index is not None
        g = f"({poly_to_lean(atoms[strict_index].poly, names)})"
        excess = p_add(multiplier, p_const(1, n), -1)
        parts = []
        for i, (m, c) in enumerate(sorted(excess.items())):
            root = "*".join(f"{v}^{e // 2}" if e > 2 else v for v, e in zip(names, m, strict=True) if e) or "1"
            lines.append(f"have q{i} : (0:R) ≤ (({int(c)}:R)) * ({root})^2 := "
                         "OrderedRing.mul_nonneg (by grind) OrderedRing.sq_nonneg")
            lines.append(f"have u{i} : (0:R) ≤ ((({int(c)}:R)) * ({root})^2) * {g} := "
                         f"OrderedRing.mul_nonneg q{i} {weak[strict_index]}")
            parts.append(f"(((({int(c)}:R)) * ({root})^2) * {g})")
        expanded = " + ".join([f"(({scale}:R)) * {g}"] + [f"(({scale}:R)) * {p}" for p in parts])
        for i in range(len(parts)):
            lines.append(f"have v{i} : (0:R) ≤ (({scale}:R)) * {parts[i]} := "
                         f"OrderedRing.mul_nonneg (by grind) u{i}")
        lines.append(f"have split : {rhs} = -({expanded}) := by grind")
        lines.append(f"have pos : (0:R) < (({scale}:R)) * {g} := OrderedRing.mul_pos (by grind) h{strict_index}")
        lines.append("rw [split] at total\ngrind")
    return "\n".join(lines)


def _sos_candidate(cp: CompiledProblem, cert: dict, body: str, form: str, evidence: dict) -> Candidate:
    return Candidate(
        "PositivstellensatzSosCert", "dual", body,
        evidence={"checker": "exact_sos", **evidence},
        extra={"certificate_form": form, "relaxation_degree_d": int(cert["degree"]),
               "rounding_max_denom_log2": int(cert["rounding_max_denom_log2"]),
               "identity_residual_is_zero": bool(cert["identity_residual_is_zero"])},
        describes=f"{form.lower().replace('_', ' ')} certificate of degree {cert['degree']}",
        predicate={"kind": "empty"})


def refute(cp: CompiledProblem, degrees: tuple[int, ...] = (2,), multipliers: bool = False,
           extra_multiplier: Poly | None = None) -> EngineOutcome:
    """Search for -1 = sum(sigma_i g_i) + sum(lambda_j h_j), or an Artin-style multiplier certificate."""
    n = len(cp.var_names)
    eqs, ineqs = _relations(cp)
    attempts: list[str] = []
    trace: dict[str, float] = {}
    for degree in degrees:
        out = _call_sos(n, p_const(-1, n), [a.poly for _, a in ineqs], [a.poly for _, a in eqs], degree, [])
        trace[f"float_margin_d{degree}"] = float(out.get("float_margin") or 0.0)
        if out.get("status") == "CERTIFIED":
            body = _proof_body(cp, out, ineqs, eqs, Fraction(-1), None, None)
            evidence = {"nvars": n, "target": p_json(p_const(-1, n)), "equalities": [p_json(a.poly) for _, a in eqs],
                        "multipliers": out["multipliers"], "blocks": out["blocks"]}
            return EngineOutcome("CANDIDATE", ENGINE, (_sos_candidate(cp, out, body, "PUTINAR_INFEASIBLE", evidence),),
                                 detail=f"exact Putinar identity at degree {degree}", diagnostics=trace)
        attempts.append(f"d={degree}:{out.get('status')}")
    if multipliers or extra_multiplier:
        squares = p_const(1, n)
        for i in range(n):
            squares = p_add(squares, p_mul(p_var(i, n), p_var(i, n)))
        options = [extra_multiplier] if extra_multiplier else [p_const(1, n), squares]
        for k, atom in [(k, a) for k, a in ineqs if a.rel == ">"]:
            for h in options:
                target = p_scale(p_mul(h, atom.poly), -1)
                degree = p_degree(target) + (p_degree(target) % 2)
                out = _call_sos(n, target, [], [], degree, _rational_zeros(target, n))
                trace[f"float_margin_artin_d{degree}"] = float(out.get("float_margin") or 0.0)
                if out.get("status") != "CERTIFIED":
                    attempts.append(f"multiplier_d={degree}:{out.get('status')}")
                    continue
                body = _proof_body(cp, out, [(k, atom)], [], None, h, k)
                evidence = {"nvars": n, "target": p_json(target), "equalities": [], "multipliers": [],
                            "blocks": out["blocks"], "multiplier": p_json(h)}
                form = "DIRECT_SOS" if h == p_const(1, n) else "ARTIN_MULTIPLIER"
                return EngineOutcome("CANDIDATE", ENGINE, (_sos_candidate(cp, out, body, form, evidence),),
                                     detail=f"exact identity with multiplier at degree {degree}", diagnostics=trace)
    status = "ROUNDING_FAILED" if any("ROUNDING" in a for a in attempts) else "INFEASIBLE_RELAXATION"
    return EngineOutcome(status, ENGINE, detail="no exact certificate (" + ", ".join(attempts) + ")",
                         diagnostics=trace)


def farkas(cp: CompiledProblem) -> EngineOutcome:
    """Linear systems: a nonnegative ray y with y'A = 0 and y'b < 0, verified exactly."""
    n = len(cp.var_names)
    eqs, ineqs = _relations(cp)
    if any(p_degree(a.poly) > 1 for _, a in [*eqs, *ineqs]):
        return EngineOutcome("REJECTED", "CONIC_MILP_EXACT_RATIONAL", detail="system is not linear")
    out = _call_sos(n, p_const(-1, n), [a.poly for _, a in ineqs], [a.poly for _, a in eqs], 1, [])
    if out.get("status") != "CERTIFIED":
        return EngineOutcome("INFEASIBLE_RELAXATION", "CONIC_MILP_EXACT_RATIONAL", detail="no Farkas ray")
    # rows A x <= b: g(x) >= 0 reads -linear(g) x <= constant(g); each equality contributes both signs
    zero = (0,) * n
    unit = [tuple(int(i == j) for j in range(n)) for i in range(n)]
    rows, rhs, ray, names = [], [], [], []
    weights: dict[int, Fraction] = {}
    for block in out["blocks"]:
        g = p_from_json(block["weight"], n)
        value = sum((Fraction(s["c"]) * p_from_json(s["poly"], n).get(zero, 0) ** 2 for s in block["squares"]),
                    Fraction(0))
        for k, a in ineqs:
            if a.poly == g:
                weights[k] = weights.get(k, 0) + value
                break
    for k, a in ineqs:
        if weights.get(k):
            rows.append([str(-a.poly.get(u, 0)) for u in unit])
            rhs.append(str(a.poly.get(zero, 0)))
            ray.append(str(weights[k]))
            names.append(a.axiom_id)
    for (_, a), lam in zip(eqs, out["multipliers"], strict=True):
        value = p_from_json(lam, n).get(zero, 0)
        if value:
            sign = -1 if value > 0 else 1
            rows.append([str(sign * a.poly.get(u, 0)) for u in unit])
            rhs.append(str(-sign * a.poly.get(zero, 0)))
            ray.append(str(abs(value)))
            names.append(a.axiom_id)
    ray = _primitive_ray(ray)
    check = rust_worker.call("farkas_verify", {"a": rows, "b": rhs, "y": ray})
    if not check.get("verified"):
        return EngineOutcome("REJECTED", "CONIC_MILP_EXACT_RATIONAL", detail=f"Farkas check failed: {check}")
    body = _proof_body(cp, out, ineqs, eqs, Fraction(-1), None, None)
    candidate = Candidate(
        "ExactFarkasViprCert", "dual", body,
        evidence={"checker": "farkas", "a": rows, "b": rhs, "y": ray},
        extra={"subkind": "EXACT_Q_FARKAS_RAY", "farkas_ray_exact_q": tuple(ray),
               "mip_iis_constraint_names": tuple(names)},
        describes="Farkas ray " + ", ".join(ray), predicate={"kind": "empty"})
    return EngineOutcome("CANDIDATE", "CONIC_MILP_EXACT_RATIONAL", (candidate,), detail="exact Farkas ray")


def _primitive_ray(ray: list[str]) -> list[str]:
    """A Farkas ray is defined up to a positive factor: report the primitive integer representative."""
    values = [Fraction(v) for v in ray]
    scaled = [int(v * _lcm([x.denominator for x in values])) for v in values]
    divisor = math.gcd(*scaled) or 1
    return [str(v // divisor) for v in scaled]


def satisfies(cp: CompiledProblem, point: dict[str, Fraction]) -> bool:
    return all(evaluate(c.ast, point) for c in cp.constraints)


def rational_search(cp: CompiledProblem, denominators: tuple[int, ...] = (1, 2, 4), radius: int = 3,
                    max_points: int = 60_000) -> EngineOutcome:
    """Small-denominator rational witnesses, checked exactly."""
    names = list(cp.var_names)
    values = sorted({Fraction(k, d) for d in denominators for k in range(-radius * d, radius * d + 1)},
                    key=lambda v: (v.denominator, abs(v), v))
    while values and len(values) ** len(names) > max_points:
        values = values[: int(len(values) * 0.8)]
    for point in itertools.product(values, repeat=len(names)):
        env = dict(zip(names, point, strict=True))
        if satisfies(cp, env):
            return EngineOutcome("CANDIDATE", "SMT_THEORY_SOLVE", (witness_candidate(cp, env),),
                                 detail="rational witness")
    return EngineOutcome("NOT_FOUND", "SMT_THEORY_SOLVE", detail=f"no witness among {len(values)} values per variable")


def _rat(v: Fraction) -> str:
    return f"(({v.numerator} : Rat) / {v.denominator})"


def witness_candidate(cp: CompiledProblem, point: dict[str, Fraction]) -> Candidate:
    args = ", ".join(_rat(point[v]) for v in cp.var_names)
    return Candidate(
        "ExactAlgebraicWitnessCert", "primal", f"exact ⟨{args}, by unfold Spec.SatQ; decide +kernel⟩",
        witness={"assignment": {v: str(point[v]) for v in cp.var_names}},
        isomorphism_hash=value_hash("assignment", [[v, str(point[v])] for v in cp.var_names]),
        describes="rational witness " + ", ".join(f"{v}={point[v]}" for v in cp.var_names))

