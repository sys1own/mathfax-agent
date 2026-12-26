"""Turn one typed probe proposal into untrusted engine outcomes. Nothing here certifies anything."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from fractions import Fraction

from mathfax_agent.composition.candidate import EngineOutcome
from mathfax_agent.composition.engines import coloring, family, finite_model, functional, ideal, integer, root, sos
from mathfax_agent.frozen_core.expr_parser import parse
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_degree
from mathfax_agent.schemas.control_contracts import LocalProbeProposal
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import ProblemClass
from mathfax_agent.sim.oracle_exact_q import evaluate

MAX_DEGREE = 8
MAX_RADIUS = 2000


@dataclass
class Knowledge:
    """What has been certified so far, in the form the engines can consume."""

    facts: list[integer.Fact] = field(default_factory=list)
    model_orders: list[int] = field(default_factory=list)
    excluded_orders: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Execution:
    outcomes: tuple[EngineOutcome, ...]
    falsified_conjecture: str | None = None


def _rejected(engine: str, detail: str) -> Execution:
    return Execution((EngineOutcome("REJECTED", engine, detail=detail),))


def _one(outcome: EngineOutcome) -> Execution:
    return Execution((outcome,))


def _degrees(text: str | None) -> tuple[int, ...]:
    found = [int(x) for x in re.findall(r"degree\s*(?:<=|=|:)?\s*(\d+)", text or "")]
    top = max(found, default=4)
    top = min(MAX_DEGREE, max(2, top + top % 2))
    return tuple(range(2, top + 1, 2))


def _fraction_witness(cp: CompiledProblem, raw: dict[str, str]) -> dict[str, Fraction]:
    missing = [v for v in cp.var_names if v not in raw]
    if missing:
        raise SpecError(f"candidate witness lacks {missing}")
    return {v: Fraction(str(raw[v]).strip()) for v in cp.var_names}


def sweep_finite(cp: CompiledProblem, lo: int, hi: int, known: Knowledge, max_new_models: int = 1) -> Execution:
    """Decide orders `lo..hi` one by one, skipping those already settled."""
    outcomes: list[EngineOutcome] = []
    found = 0
    for n in range(max(1, lo), min(hi, finite_model.MAX_ORDER) + 1):
        if n in known.model_orders or n in known.excluded_orders:
            continue
        outcome = finite_model.synthesize(cp, n)
        outcomes.append(outcome)
        if outcome.status == "CANDIDATE":
            found += 1
            if found >= max_new_models:
                break
        elif outcome.status == "UNKNOWN":
            break
    if not outcomes:
        return _rejected("FINITE_SAT_CP_MODEL", f"orders {lo}..{hi} are already settled")
    return Execution(tuple(outcomes))


def _as_congruence(text: str) -> tuple[str, int, str, int] | None:
    """Split `P % m == r` or `P % m != r` into (P, m, ==, r)."""
    match = re.fullmatch(r"\s*(.+?)\s*%\s*(\d{1,4})\s*(==|!=)\s*(\d{1,4})\s*", text)
    if not match:
        return None
    lhs, modulus, op, residue = match.groups()
    node = parse(text)
    if node.op != op or node.args[0].op != "%":
        return None  # `%` binds tighter than `+`: without brackets it would apply to the last term only
    return lhs, int(modulus), op, int(residue)


def conjecture(cp: CompiledProblem, text: str, known: Knowledge) -> Execution:
    """Test a conjectured necessary condition: certify it if a proof builder covers it, else look for a
    certified countermodel. A conjecture that is neither stays an unproved heuristic."""
    node = parse(text.strip())
    if cp.problem_class is ProblemClass.FINITE_ALGEBRA:
        for n in known.model_orders:
            if not evaluate(node, {"n": Fraction(n)}):
                return Execution((EngineOutcome("REJECTED", "FINITE_SAT_CP_MODEL",
                                                detail=f"`{text}` is false for the certified model of order {n}"),),
                                 falsified_conjecture=f"`{text}` refuted by a certified model of order {n}")
        return _rejected("FINITE_SAT_CP_MODEL", f"`{text}` is consistent with every certified model but unproved")
    if cp.problem_class is ProblemClass.INTEGER_SYSTEM:
        proposed = _as_congruence(text)
        candidate = integer.congruence_candidate(cp, *proposed) if proposed else None
        if candidate:
            return _one(EngineOutcome("CANDIDATE", integer.ENGINE, (candidate,), detail=text.strip()))
        wanted = "".join(text.split()).replace("!=", " != ").replace("==", " == ").replace("%", " % ")
        lemmas = integer.find_lemmas(cp)
        for i, lemma in enumerate(lemmas):
            if lemma.fact and lemma.fact.text() == wanted:
                candidates = integer.lemma_candidates(cp, lemmas[: i + 1])
                return _one(EngineOutcome("CANDIDATE", integer.ENGINE, (candidates[-1],), detail=wanted))
        return _rejected(integer.ENGINE, f"`{text}` is not provable by residue enumeration")
    return _rejected("LEAN_CIC_STRUCTURAL", "conjectures are supported for finite algebra and integer systems")


def recon(cp: CompiledProblem, known: Knowledge, max_n: int = 0) -> Execution:
    """Cycle 0: everything that costs no model call. `max_n` changes how far finite carriers are swept."""
    cls = cp.problem_class
    if cls is ProblemClass.FINITE_ALGEBRA:
        parametric = cp.spec.task_mode == "PARAMETRIC_FAMILY_SYNTHESIS"
        top = max_n if max_n >= 2 else (7 if parametric else 4)
        return sweep_finite(cp, 2, top, known, max_new_models=2 if parametric else 1)
    if cls is ProblemClass.HYPERGRAPH_COLORING:
        return _one(coloring.recon(cp))
    if cls is ProblemClass.INTEGER_SYSTEM:
        outcomes: list[EngineOutcome] = []
        lemmas = integer.find_lemmas(cp)
        if lemmas:
            outcomes.append(EngineOutcome(
                "CANDIDATE", integer.ENGINE, tuple(integer.lemma_candidates(cp, lemmas)),
                detail=f"{len(lemmas)} modular necessary conditions"))
        refutation = integer.omega_refutation(cp)
        if any(lem.fact is None for lem in lemmas):
            if refutation:
                outcomes.append(EngineOutcome("CANDIDATE", "LEAN_CIC_STRUCTURAL", (refutation,), detail="omega"))
            return Execution(tuple(outcomes))
        search = integer.search(cp, [lem.fact for lem in lemmas if lem.fact])
        outcomes.append(search)
        if search.status != "CANDIDATE" and refutation:
            outcomes.append(EngineOutcome("CANDIDATE", "LEAN_CIC_STRUCTURAL", (refutation,), detail="omega"))
        return Execution(tuple(outcomes))
    if cls is ProblemClass.REAL_ROOT:
        return _one(root.certify(cp))
    if cls is ProblemClass.FUNCTIONAL_EQUATION:
        return _one(functional.smt_probe(cp))
    if cls is ProblemClass.POLYNOMIAL_IDEAL:
        point = sos.rational_search(cp, denominators=(1, 2), radius=2)
        return _one(point) if point.candidates else Execution((point, ideal.refute(cp, max_degree=1)))
    point = sos.rational_search(cp)
    if point.candidates:
        return _one(point)
    linear = all(p_degree(a.poly) <= 1 for a in cp.atoms(strict=False))
    return Execution((point, sos.farkas(cp) if linear else sos.refute(cp, (2,), multipliers=True)))


def _coloring(cp: CompiledProblem, p: LocalProbeProposal) -> Execution:
    if "coloring" in p.candidate_witness:
        colors = [int(x) for x in json.loads(p.candidate_witness["coloring"])]
        s = cp.spec.structure
        if len(colors) != s.vertices or not coloring.is_proper(colors, s.colors, s.hyperedges):
            return _rejected(coloring.ENGINE, "the proposed colouring is not proper")
        return _one(EngineOutcome("CANDIDATE", coloring.ENGINE, (coloring.witness_candidate(cp, colors),)))
    if p.action_type == "CERTIFICATE_ANSATZ_PROBE":
        return _one(coloring.recon(cp))
    return _one(coloring.solve_sat(cp))


def _integer(cp: CompiledProblem, p: LocalProbeProposal, known: Knowledge) -> Execution:
    if p.candidate_witness:
        values = _fraction_witness(cp, p.candidate_witness)
        if any(v.denominator != 1 for v in values.values()) or not all(
                evaluate(c.ast, values) for c in cp.constraints):
            return _rejected(integer.ENGINE, "the proposed assignment does not satisfy every constraint")
        ints = {k: int(v) for k, v in values.items()}
        return _one(EngineOutcome("CANDIDATE", integer.ENGINE, (integer.witness_candidate(cp, ints),)))
    if p.action_type == "FINITE_MODEL_SYNTHESIS":
        radius = min(MAX_RADIUS, max(abs(x) for x in p.finite_domain_bounds)) if p.finite_domain_bounds else 200
        return _one(integer.search(cp, known.facts, default_radius=radius))
    refutation = integer.omega_refutation(cp)
    if refutation and p.action_type == "EXHAUSTIVE_INFEASIBILITY_CERT":
        return _one(EngineOutcome("CANDIDATE", "LEAN_CIC_STRUCTURAL", (refutation,), detail="omega"))
    lemmas = integer.find_lemmas(cp)
    fresh = [c for c in integer.lemma_candidates(cp, lemmas) if c.predicate.get("kind") != "residue"
             or not any(f.var == c.predicate["var"] and f.p == c.predicate["p"] for f in known.facts)]
    if fresh:
        return _one(EngineOutcome("CANDIDATE", integer.ENGINE, tuple(fresh), detail="modular conditions"))
    if refutation:
        return _one(EngineOutcome("CANDIDATE", "LEAN_CIC_STRUCTURAL", (refutation,), detail="omega"))
    return _rejected(integer.ENGINE, "no further modular condition exists for primes 2, 3, 5, 7")


def _real(cp: CompiledProblem, p: LocalProbeProposal) -> Execution:
    if p.candidate_witness:
        point = _fraction_witness(cp, p.candidate_witness)
        if not sos.satisfies(cp, point):
            return _rejected("SMT_THEORY_SOLVE", "the proposed point violates a constraint")
        return _one(EngineOutcome("CANDIDATE", "SMT_THEORY_SOLVE", (sos.witness_candidate(cp, point),)))
    if p.action_type in ("FINITE_MODEL_SYNTHESIS", "QUANTIFIED_INSTANTIATION_PROBE"):
        return _one(sos.rational_search(cp, denominators=(1, 2, 3, 4, 8, 10), radius=4))
    if cp.problem_class is ProblemClass.POLYNOMIAL_IDEAL:
        return _one(ideal.refute(cp, max_degree=min(5, max(_degrees(p.ansatz_monomial_basis_or_multiplier)))))
    if all(p_degree(a.poly) <= 1 for a in cp.atoms(strict=False)):
        return _one(sos.farkas(cp))
    multipliers = "multiplier" in (p.ansatz_monomial_basis_or_multiplier or "").lower()
    return _one(sos.refute(cp, _degrees(p.ansatz_monomial_basis_or_multiplier), multipliers=multipliers))


def _functional(cp: CompiledProblem, p: LocalProbeProposal) -> Execution:
    name = cp.operations[0].name
    expr = p.symbolic_family_expr or p.candidate_witness.get(name) or p.smt_instantiations.get(name)
    if expr:
        out = functional.function_candidate(cp, functional.parse_function(expr))
        coeffs = [Fraction(c) for c in out.candidates[0].witness["coefficients"]] if out.candidates else []
        if out.candidates and not _function_holds(cp, coeffs):
            return _rejected(functional.ENGINE, f"`{expr}` violates a constraint at a sample point")
        return _one(out)
    if p.action_type == "LEAN_SUBGOAL_DECOMPOSE":
        return _one(functional.smt_probe(cp))
    return _one(functional.ansatz(cp, max_degree=min(6, max(_degrees(p.ansatz_monomial_basis_or_multiplier)))))


def _function_holds(cp: CompiledProblem, coeffs: list[Fraction]) -> bool:
    def f(*args):
        return sum((c * args[0] ** i for i, c in enumerate(coeffs)), Fraction(0))

    values = [Fraction(v) for v in (-3, -1, 0, 1, 2, 5)]
    for c in cp.constraints:
        names = c.decl.forall
        points = [()] if not names else ((a, b)[: len(names)] for a in values for b in values)
        for point in points:
            if not evaluate(c.ast, dict(zip(names, point, strict=False)), {cp.operations[0].name: f}):
                return False
    return True


def execute(cp: CompiledProblem, p: LocalProbeProposal, known: Knowledge) -> Execution:
    cls = cp.problem_class
    try:
        if p.action_type == "ZERO_TOKEN_RECON_SWEEP":
            return recon(cp, known)
        if p.action_type == "OBSTRUCTION_CONJECTURE_PROBE" and p.conjectured_obstruction:
            return conjecture(cp, p.conjectured_obstruction, known)
        if cls is ProblemClass.FINITE_ALGEBRA:
            if p.action_type == "SYMBOLIC_FAMILY_LIFT":
                if not p.symbolic_family_expr:
                    return _rejected(family.ENGINE, "SYMBOLIC_FAMILY_LIFT needs symbolic_family_expr")
                return _one(family.verify(cp, p.symbolic_family_expr))
            if "table" in p.candidate_witness:
                table = json.loads(p.candidate_witness["table"])
                constants = {c: int(p.candidate_witness[c]) for c in cp.var_names}
                n = len(table)
                return _one(EngineOutcome("CANDIDATE", finite_model.ENGINE,
                                          (finite_model.witness_candidate(cp, n, table, constants),)))
            lo, hi = p.finite_domain_bounds or (2, 8)
            return sweep_finite(cp, lo, hi, known)
        if cls is ProblemClass.HYPERGRAPH_COLORING:
            return _coloring(cp, p)
        if cls is ProblemClass.INTEGER_SYSTEM:
            return _integer(cp, p, known)
        if cls is ProblemClass.REAL_ROOT:
            return _one(root.certify(cp))
        if cls is ProblemClass.FUNCTIONAL_EQUATION:
            return _functional(cp, p)
        return _real(cp, p)
    except (SpecError, ValueError, KeyError, TypeError, IndexError, ZeroDivisionError, OverflowError) as exc:
        return _rejected(p.target_engine, f"unusable proposal: {type(exc).__name__}: {exc}"[:300])
