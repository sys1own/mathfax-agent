"""Integer systems: modular obstructions with Lean proofs, cut-pruned witness search, and `omega` refutation."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import value_hash
from mathfax_agent.frozen_core.expr_parser import Node
from mathfax_agent.frozen_core.mathir_compiler import (
    CompiledProblem,
    Poly,
    p_clear,
    p_degree,
    p_from_ast,
)
from mathfax_agent.schemas.certificates import bounded_scope
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.sim.oracle_exact_q import evaluate

ENGINE = "ALGEBRAIC_IDEAL_GROBNER"
PRIMES = (2, 3, 5, 7)
MAX_RESIDUE_CASES = 6000


@dataclass(frozen=True)
class Fact:
    """`var % p == 0` (zero=True) or `var % p != 0`."""

    var: str
    p: int
    zero: bool

    def holds(self, value: int) -> bool:
        return (value % self.p == 0) == self.zero

    def text(self) -> str:
        return f"{self.var} % {self.p} {'==' if self.zero else '!='} 0"


def equations(cp: CompiledProblem) -> list[Poly]:
    """Top-level polynomial equalities `P == 0` with integer coefficients, in constraint order."""
    out = []
    for c in cp.constraints:
        if c.ast.op != "==":
            continue
        try:
            names = list(cp.var_names)
            diff = p_from_ast(Node("-", c.ast.args), names)
        except SpecError:
            continue
        out.append(p_clear(diff)[0])
    return out


def _vars_of(cp: CompiledProblem, polys: list[Poly]) -> list[int]:
    return [i for i in range(len(cp.var_names)) if any(m[i] for p in polys for m in p)]


def _integer_only(cp: CompiledProblem) -> bool:
    return all(cp.sort_of(v) == "Int" for v in cp.var_names)


def _residue_domains(cp: CompiledProblem, idx: list[int], modulus: int, known: list[Fact]) -> list[range]:
    """Residues modulo `modulus`, restricted to multiples of p where `var % p == 0` is already proved."""
    domains = []
    for i in idx:
        name = cp.var_names[i]
        step = 1
        for f in known:
            if f.var == name and f.zero and modulus % f.p == 0:
                step = math.lcm(step, f.p)
        domains.append(range(0, modulus, step))
    return domains


def _solutions(cp: CompiledProblem, polys: list[Poly], idx: list[int], modulus: int,
               known: list[Fact]) -> list[tuple[int, ...]] | None:
    domains = _residue_domains(cp, idx, modulus, known)
    if math.prod(len(d) for d in domains) > MAX_RESIDUE_CASES:
        return None
    compiled = [[(int(c), [m[i] for i in idx]) for m, c in p.items()] for p in polys]
    local = [f for f in known if not f.zero and modulus % f.p == 0]
    names = [cp.var_names[i] for i in idx]
    out = []
    for point in itertools.product(*domains):
        if any(f.var in names and not f.holds(point[names.index(f.var)]) for f in local):
            continue
        if all(sum(c * math.prod(pow(v, e, modulus) for v, e in zip(point, m, strict=True) if e)
                   for c, m in terms) % modulus == 0 for terms in compiled):
            out.append(point)
    return out


@dataclass(frozen=True)
class Lemma:
    fact: Fact | None  # None means the equations have no solution modulo `modulus`
    equation_ids: tuple[int, ...]
    modulus: int
    uses: tuple[int, ...]  # indices of earlier lemmas assumed


def find_lemmas(cp: CompiledProblem, max_lemmas: int = 12) -> list[Lemma]:
    """Fixpoint search for residue facts implied by one or two equations modulo p or p^2."""
    if not _integer_only(cp):
        return []
    eqs = equations(cp)
    subsets = [(i,) for i in range(len(eqs))] + list(itertools.combinations(range(len(eqs)), 2))
    lemmas: list[Lemma] = []
    for _ in range(3):
        added = False
        for p in PRIMES:
            for k in (1, 2):
                modulus = p**k
                for ids in subsets:
                    polys = [eqs[i] for i in ids]
                    idx = _vars_of(cp, polys)
                    if not idx:
                        continue
                    facts = [lem.fact for lem in lemmas if lem.fact]
                    sols = _solutions(cp, polys, idx, modulus, facts)
                    if sols is None:
                        continue
                    names = [cp.var_names[i] for i in idx]
                    uses = tuple(j for j, lem in enumerate(lemmas)
                                 if lem.fact and lem.fact.var in names and modulus % lem.fact.p == 0)
                    if not sols:
                        return [*lemmas, Lemma(None, ids, modulus, uses)]
                    for pos, name in enumerate(names):
                        residues = {s[pos] % p for s in sols}
                        zero = residues == {0}
                        if not zero and 0 in residues:
                            continue
                        fact = Fact(name, p, zero)
                        if any(f.var == name and f.p == p for f in facts) or len(lemmas) >= max_lemmas:
                            continue
                        lemmas.append(Lemma(fact, ids, modulus, uses))
                        facts.append(fact)
                        added = True
        if not added:
            break
    return lemmas


def _render(poly: Poly, names: list[str]) -> str:
    """Integer-coefficient polynomial over the given atom strings."""
    terms = []
    for mono, c in sorted(poly.items()):
        factors = [f"{n}^{e}" if e > 1 else n for n, e in zip(names, mono, strict=False) if e]
        coeff = int(c)
        text = str(coeff) if coeff >= 0 else f"({coeff})"
        if not factors:
            terms.append(text)
        else:
            terms.append("*".join(([text] if coeff != 1 else []) + factors))
    return " + ".join(terms) or "0"


def _is_equation(ast: Node, names: list[str]) -> bool:
    if ast.op != "==":
        return False
    try:
        p_from_ast(Node("-", ast.args), names)
    except SpecError:
        return False
    return True


def _split(poly: Poly) -> tuple[Poly, Poly]:
    return ({m: c for m, c in poly.items() if c > 0}, {m: -c for m, c in poly.items() if c < 0})


def _quotient(poly: Poly, modulus: int, n: int) -> Poly:
    """Q with P(a + M q) = P(a) + M Q(a, q); variables are (a_0..a_n-1, q_0..q_n-1)."""
    out: Poly = {}
    for mono, c in poly.items():
        expansions = [[(math.comb(e, t), e - t, t) for t in range(e + 1)] for e in mono]
        for choice in itertools.product(*expansions):
            total_q = sum(t for _, _, t in choice)
            if total_q == 0:
                continue
            coeff = c * math.prod(b for b, _, _ in choice) * Fraction(modulus) ** (total_q - 1)
            key = tuple(a for _, a, _ in choice) + tuple(t for _, _, t in choice)
            out[key] = out.get(key, 0) + coeff
    return {m: c for m, c in out.items() if c}


def _unpack(cp: CompiledProblem) -> str:
    """Destructure `h : Spec.Sat ...` into its conjuncts."""
    count = sum(1 for v in cp.var_names for bound in cp.bounds.get(v, (None, None)) if bound is not None)
    parts = [f"b{i}" for i in range(count)] + [f"c{i}" for i in range(len(cp.constraints))]
    if len(parts) == 1:
        return "unfold Spec.Sat at h"
    return f"unfold Spec.Sat at h\nobtain ⟨{', '.join(parts)}⟩ := h"


def lemma_body(cp: CompiledProblem, lemmas: list[Lemma], index: int, lemma_names: list[str]) -> str:
    """Tactic proof of one residue fact: split each variable as `s*k + M*q`, then decide the finite residue table."""
    lemma = lemmas[index]
    names = list(cp.var_names)
    n = len(names)
    eqs = equations(cp)
    polys = [eqs[i] for i in lemma.equation_ids]
    idx = _vars_of(cp, polys)
    modulus = lemma.modulus
    unpack = _unpack(cp)
    prior = [j for j in lemma.uses if lemmas[j].fact]
    facts = [lemmas[j].fact for j in prior]
    domains = _residue_domains(cp, idx, modulus, facts)  # type: ignore[arg-type]
    step = {names[i]: d.step for i, d in zip(idx, domains, strict=True)}
    size = {names[i]: len(d) for i, d in zip(idx, domains, strict=True)}
    inside = [names[i] for i in idx]

    lines = [f"intro {' '.join(names)} h"]
    lines += [f"have p{j} := {lemma_names[j]} {' '.join(names)} h" for j in prior]
    lines.append(unpack)

    val = {v: f"({step[v]} * k_{v}.val)" if step[v] > 1 else f"k_{v}.val" for v in inside}
    nat = {v: f"({step[v]} * k_{v})" if step[v] > 1 else f"k_{v}" for v in inside}
    cast = {v: f"({step[v]} * (k_{v} : Int))" if step[v] > 1 else f"(k_{v} : Int)" for v in inside}

    hyps = [f"{val[f.var]} % {f.p} ≠ 0" for f in facts if f and not f.zero]
    for poly in polys:
        pos, neg = _split(poly)
        shown = [val.get(v, v) for v in names]
        hyps.append(f"({_render(pos, shown)}) % {modulus} = ({_render(neg, shown)}) % {modulus}")
    goal = "False" if lemma.fact is None else (
        f"{val[lemma.fact.var]} % {lemma.fact.p} {'=' if lemma.fact.zero else '≠'} 0")
    binders = " ".join(f"(k_{v} : Fin {size[v]})" for v in inside)
    lines.append(f"have residue : ∀ {binders}, {' → '.join([*hyps, goal])} := by decide +kernel")

    for v in inside:
        lines.append(
            f"obtain ⟨k_{v}, q_{v}, hk_{v}, sub_{v}⟩ : ∃ k : Nat, ∃ q : Int, k < {size[v]} ∧ "
            f"{v} = {step[v]} * (k : Int) + {modulus} * q :=\n"
            f"  ⟨({v} % {modulus}).toNat / {step[v]}, {v} / {modulus}, by omega, by omega⟩")
    nonzero_args = []
    for j, f in zip(prior, facts, strict=True):
        if f and not f.zero:
            lines.append(f"have h_{j} : {nat[f.var]} % {f.p} ≠ 0 := by omega")
            nonzero_args.append(f"h_{j}")
    lines += [f"subst sub_{v}" for v in inside]

    equation_args = []
    for k, poly in enumerate(polys):
        pos, neg = _split(poly)
        lifted = [f"({step[v]} * (k_{v} : Int))" if v in step else v for v in names]
        quotient_names = lifted + [f"q_{v}" for v in names]
        shown_int = [cast.get(v, v) for v in names]
        quotient = _quotient(poly, modulus, n)
        lines += [
            f"have e_{k} : ({_render(pos, shown_int)} : Int) = ({_render(neg, shown_int)}) + "
            f"{modulus} * (-({_render(quotient, quotient_names)})) := by grind",
            f"have f_{k} := congrArg (· % ({modulus} : Int)) e_{k}",
            f"rw [Int.add_mul_emod_self_left] at f_{k}",
            f"have g_{k} : ({_render(pos, [nat.get(v, v) for v in names])}) % {modulus} = "
            f"({_render(neg, [nat.get(v, v) for v in names])}) % {modulus} := by exact_mod_cast f_{k}",
        ]
        equation_args.append(f"g_{k}")

    call = " ".join(["residue", *[f"⟨k_{v}, hk_{v}⟩" for v in inside], *nonzero_args, *equation_args])
    if lemma.fact is None:
        lines.append(f"exact {call}")
    else:
        f = lemma.fact
        lines.append(f"have res : {nat[f.var]} % {f.p} {'=' if f.zero else '≠'} 0 := {call}")
        lines.append("omega")
    return "\n".join(lines)


def lemma_candidates(cp: CompiledProblem, lemmas: list[Lemma]) -> list[Candidate]:
    """One candidate per lemma; each preamble re-proves the lemmas it depends on."""
    names = list(cp.var_names)
    binders = " ".join(f"({v} : Int)" for v in names)
    lemma_names = [f"mathfax_lemma_{i}" for i in range(len(lemmas))]
    bodies = [lemma_body(cp, lemmas, i, lemma_names) for i in range(len(lemmas))]

    def closure(i: int) -> list[int]:
        out: set[int] = set()
        for j in lemmas[i].uses:
            out |= {j, *closure(j)}
        return sorted(out)

    result = []
    for i, lemma in enumerate(lemmas):
        preamble = "\n\n".join(
            f"theorem {lemma_names[j]} : ∀ {binders}, Spec.Sat {' '.join(names)} → "
            f"{_fact_lean(lemmas[j].fact)} := by\n" + "\n".join("  " + x for x in bodies[j].splitlines())
            for j in closure(i))
        if lemma.fact is None:
            result.append(Candidate(
                "LeanKernelRefutationCert", "dual", bodies[i], preamble=preamble,
                describes=f"no solution exists modulo {lemma.modulus}",
                evidence={"modulus": lemma.modulus}, predicate={"kind": "empty"}))
            continue
        f = lemma.fact
        result.append(Candidate(
            "PartialObstructionLemma", "lemma", bodies[i], preamble=preamble,
            statement=f"∀ {binders}, Spec.Sat {' '.join(names)} → {_fact_lean(f)}",
            scope=bounded_scope("necessary condition only"),
            extra={"obstruction_family": "MODULAR_CONGRUENCE", "necessary_condition_ast_v1": f.text()},
            evidence={"modulus": lemma.modulus}, describes=f"every solution has {f.text()}",
            predicate={"kind": "residue", "var": f.var, "p": f.p, "zero": f.zero}))
    return result


def _fact_lean(fact: Fact | None) -> str:
    if fact is None:
        return "False"
    return f"{fact.var} % {fact.p} {'=' if fact.zero else '≠'} 0"


@dataclass(frozen=True)
class SearchSpace:
    free: tuple[str, ...]
    solved: tuple[tuple[str, Poly, int], ...]  # (var, rest, coeff): coeff*var + rest == 0
    domains: dict[str, list[int]]
    size: int
    exhaustive: bool  # every variable is bounded by the locked specification


def search_space(cp: CompiledProblem, facts: list[Fact], default_radius: int = 40) -> SearchSpace:
    """Variables defined linearly by one equation are solved for; the rest are enumerated under the residue cuts."""
    names = list(cp.var_names)
    solved: list[tuple[str, Poly, int]] = []
    taken: set[str] = set()
    for poly in equations(cp):
        for i, v in enumerate(names):
            touching = {m for m in poly if m[i]}
            unit = tuple(int(j == i) for j in range(len(names)))
            if (touching == {unit} and v not in taken and cp.bounds.get(v, (None, None))[1] is None
                    and not any(m[names.index(s)] for s, _, _ in solved for m in poly)
                    and not any(m[i] for _, rest, _ in solved for m in rest)):
                solved.append((v, {m: c for m, c in poly.items() if m != unit}, int(poly[unit])))
                taken.add(v)
                break
    free = [v for v in names if v not in taken]
    domains, exhaustive = {}, True
    for v in free:
        lo, hi = cp.bounds.get(v, (None, None))
        natural = cp.sort_of(v) == "Nat"
        if lo is None or hi is None:
            exhaustive = False
        lo = lo if lo is not None else (0 if natural else -default_radius)
        hi = hi if hi is not None else (lo + 2 * default_radius if lo > -default_radius else default_radius)
        values = [x for x in range(max(lo, 0) if natural else lo, hi + 1)
                  if all(f.holds(x) for f in facts if f.var == v)]
        domains[v] = values
    return SearchSpace(tuple(free), tuple(solved), domains, math.prod(len(d) for d in domains.values()), exhaustive)


def ordered_size(cp: CompiledProblem, space: SearchSpace) -> int:
    """Number of candidate points once plain `x < y` order constraints between enumerated variables are applied."""
    pairs, used = [], set()
    for c in cp.constraints:
        if c.ast.op in ("<", ">") and all(a.op == "var" for a in c.ast.args):
            a, b = (str(x.value) for x in c.ast.args)
            if c.ast.op == ">":
                a, b = b, a
            if a in space.domains and b in space.domains and not {a, b} & used:
                pairs.append((a, b))
                used |= {a, b}
    total = 1
    for a, b in pairs:
        total *= sum(1 for x in space.domains[a] for y in space.domains[b] if x < y)
    for v, d in space.domains.items():
        if v not in used:
            total *= len(d)
    return total


def search(cp: CompiledProblem, facts: list[Fact], max_points: int = 400_000,
           default_radius: int = 40) -> EngineOutcome:
    """Depth-first enumeration, checking each constraint as soon as its variables are assigned."""
    space = search_space(cp, facts, default_radius)
    diag = {"search_points": float(space.size)}
    if space.size > max_points:
        return EngineOutcome("UNKNOWN", "SMT_THEORY_SOLVE", detail=f"{space.size} points exceed the budget",
                             diagnostics=diag)
    names = list(cp.var_names)
    order = list(space.free)
    ready: list[list] = [[] for _ in range(len(order) + 1)]
    for c in cp.constraints:
        used = {str(n.value) for n in c.ast.walk() if n.op == "var"}
        depth = len(order) if used - set(order) else max((order.index(v) + 1 for v in used), default=0)
        ready[depth].append(c.ast)
    env: dict[str, Fraction] = {}

    def complete() -> bool:
        for var, rest, coeff in space.solved:
            total = sum(c * math.prod(env[names[i]] ** e for i, e in enumerate(m) if e) for m, c in rest.items())
            value = Fraction(-total, coeff)
            lo, hi = cp.bounds.get(var, (None, None))
            if value.denominator != 1 or (lo is not None and value < lo) or (hi is not None and value > hi):
                return False
            if cp.sort_of(var) == "Nat" and value < 0:
                return False
            env[var] = value
        return all(evaluate(a, env) for a in ready[len(order)])

    def descend(depth: int) -> bool:
        if depth == len(order):
            return complete()
        for x in space.domains[order[depth]]:
            env[order[depth]] = Fraction(x)
            # the last bucket also needs the solved variables, so `complete` evaluates it
            if (depth + 1 == len(order) or all(evaluate(a, env) for a in ready[depth + 1])) and descend(depth + 1):
                return True
        return False

    # with no free variable the only bucket needs the solved values, so `complete` alone evaluates it
    if (not order or all(evaluate(a, env) for a in ready[0])) and descend(0):
        values = {v: int(env[v]) for v in names}
        return EngineOutcome("CANDIDATE", "SMT_THEORY_SOLVE", (witness_candidate(cp, values),),
                             detail=f"witness {values}", diagnostics=diag)
    if space.exhaustive:
        return EngineOutcome("BOUNDED_ONLY", "SMT_THEORY_SOLVE",
                             detail="the declared box has no solution (enumeration only, not a certificate)",
                             diagnostics=diag)
    return EngineOutcome("BOUNDED_ONLY", "SMT_THEORY_SOLVE",
                         detail=f"no solution with free variables within radius {default_radius}", diagnostics=diag)


def _binder_order(cp: CompiledProblem) -> list[str]:
    groups: dict[str, list[str]] = {}
    for v in cp.var_names:
        groups.setdefault("Nat" if cp.sort_of(v) == "Nat" else "Int", []).append(v)
    return [v for g in groups.values() for v in g]


def witness_candidate(cp: CompiledProblem, values: dict[str, int]) -> Candidate:
    args = ", ".join(str(values[v]) if values[v] >= 0 else f"({values[v]})" for v in _binder_order(cp))
    return Candidate(
        "ExactAlgebraicWitnessCert", "primal", f"exact ⟨{args}, by unfold Spec.Sat; decide +kernel⟩",
        witness={"assignment": {k: str(v) for k, v in values.items()}},
        isomorphism_hash=value_hash("assignment", sorted((k, str(v)) for k, v in values.items())),
        describes="integer solution " + ", ".join(f"{k}={v}" for k, v in values.items()))


def omega_refutation(cp: CompiledProblem) -> Candidate | None:
    """Linear integer systems: let Lean's `omega` decide the unbounded refutation."""
    if any(p_degree(p) > 1 for p in equations(cp)):
        return None
    names = " ".join(_binder_order(cp))
    return Candidate(
        "ExactFarkasViprCert", "dual", f"intro {names} h\nunfold Spec.Sat at h\nomega",
        extra={"subkind": "INTEGER_INFEASIBILITY"}, describes="the integer system is infeasible (omega)",
        predicate={"kind": "empty"})


def lemma_json(lemmas: list[Lemma]) -> list[dict]:
    return [{"fact": lem.fact.text() if lem.fact else "empty", "modulus": lem.modulus} for lem in lemmas]
