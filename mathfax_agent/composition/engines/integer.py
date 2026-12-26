"""Integer systems: modular obstructions with Lean proofs, cut-pruned witness search, and `omega` refutation."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import value_hash
from mathfax_agent.frozen_core.expr_parser import Node, parse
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


def _reduced(poly: Poly, modulus: int) -> Poly:
    """The polynomial modulo `modulus`, with coefficients in [0, modulus); vanishing terms are dropped."""
    return {m: Fraction(int(c) % modulus) for m, c in poly.items() if int(c) % modulus}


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
    """Fixpoint search for residue facts implied by one or two equations modulo p or p^2, then for a plain
    contradiction modulo 8, 16 and any modulus that appears as a coefficient."""
    if not _integer_only(cp):
        return []
    eqs = equations(cp)
    subsets = [(i,) for i in range(len(eqs))] + list(itertools.combinations(range(len(eqs)), 2))
    lemmas: list[Lemma] = []

    def solve(ids: tuple[int, ...], modulus: int) -> tuple[list[int], list[tuple[int, ...]]] | None:
        polys = [_reduced(eqs[i], modulus) for i in ids]
        if not any(polys):
            return None
        idx = _vars_of(cp, polys)
        sols = _solutions(cp, polys, idx, modulus, [lem.fact for lem in lemmas if lem.fact])
        return None if sols is None else (idx, sols)

    def used(idx: list[int], modulus: int) -> tuple[int, ...]:
        names = [cp.var_names[i] for i in idx]
        return tuple(j for j, lem in enumerate(lemmas)
                     if lem.fact and lem.fact.var in names and modulus % lem.fact.p == 0)

    for _ in range(3):
        added = False
        for p in PRIMES:
            for k in (1, 2):
                modulus = p**k
                for ids in subsets:
                    found = solve(ids, modulus)
                    if found is None:
                        continue
                    idx, sols = found
                    uses = used(idx, modulus)
                    if not sols:
                        return [*lemmas, Lemma(None, ids, modulus, uses)]
                    for pos, name in enumerate(cp.var_names[i] for i in idx):
                        residues = {s[pos] % p for s in sols}
                        zero = residues == {0}
                        if not zero and 0 in residues:
                            continue
                        known = any(lem.fact and lem.fact.var == name and lem.fact.p == p for lem in lemmas)
                        if known or len(lemmas) >= max_lemmas:
                            continue
                        lemmas.append(Lemma(Fact(name, p, zero), ids, modulus, uses))
                        added = True
        if not added:
            break
    tried = {p**k for p in PRIMES for k in (1, 2)}
    coefficients = {abs(int(c)) for poly in eqs for m, c in poly.items() if any(m)}
    for modulus in sorted(({8, 16} | {c for c in coefficients if 2 <= c <= 64}) - tried):
        for ids in subsets:
            found = solve(ids, modulus)
            if found is not None and not found[1]:
                return [*lemmas, Lemma(None, ids, modulus, used(found[0], modulus))]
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
    """Tactic proof of one residue fact (or contradiction) from the equations and the facts it builds on."""
    lemma = lemmas[index]
    eqs = equations(cp)
    prior = [(j, lemmas[j].fact) for j in lemma.uses if lemmas[j].fact]
    return _residue_proof(cp, [eqs[i] for i in lemma.equation_ids], lemma.modulus, prior, lemma_names,
                          fact=lemma.fact)


def _residue_proof(cp: CompiledProblem, polys: list[Poly], modulus: int, prior: list[tuple[int, Fact]],
                   lemma_names: list[str], fact: Fact | None = None,
                   congruence: tuple[Poly, str, int] | None = None) -> str:
    """Write each variable as `s*k + M*q`, decide the finite table of the reduced equations, and lift the answer.

    Every equation P = 0 is restated as R(k) = M * -(...), where R is P reduced modulo M. R has no term divisible
    by M and no subtraction, so casting it between Int and Nat cannot drop or truncate anything.
    """
    names = list(cp.var_names)
    n = len(names)
    reduced = [_reduced(poly, modulus) for poly in polys]
    goal_poly = _reduced(congruence[0], modulus) if congruence else {}
    idx = _vars_of(cp, [*reduced, goal_poly])
    domains = _residue_domains(cp, idx, modulus, [f for _, f in prior])
    step = {names[i]: d.step for i, d in zip(idx, domains, strict=True)}
    size = {names[i]: len(d) for i, d in zip(idx, domains, strict=True)}
    inside = [names[i] for i in idx]

    lines = [f"intro {' '.join(names)} h"]
    lines += [f"have p{j} := {lemma_names[j]} {' '.join(names)} h" for j, _ in prior]
    lines.append(_unpack(cp))

    val = {v: f"({step[v]} * k_{v}.val)" if step[v] > 1 else f"k_{v}.val" for v in inside}
    nat = {v: f"({step[v]} * k_{v})" if step[v] > 1 else f"k_{v}" for v in inside}
    cast = {v: f"({step[v]} * (k_{v} : Int))" if step[v] > 1 else f"(k_{v} : Int)" for v in inside}

    def shown(poly: Poly, table: dict[str, str]) -> str:
        return _render(poly, [table.get(v, v) for v in names])

    def carried(poly: Poly) -> str:
        """D with P(s*k + M*q, others) = R(s*k) + M * D."""
        within = {m: c for m, c in poly.items() if all(v in inside for v, e in zip(names, m, strict=True) if e)}
        outside = {m: c for m, c in poly.items() if m not in within}
        excess = {m: (c - int(c) % modulus) / modulus for m, c in within.items() if c - int(c) % modulus}
        lifted = [f"({step[v]} * (k_{v} : Int))" if v in step else v for v in names]
        substituted = [f"({cast[v]} + {modulus} * q_{v})" if v in step else v for v in names]
        parts = [shown(excess, cast), _render({m: c / modulus for m, c in outside.items()}, substituted),
                 _render(_quotient(within, modulus, n), lifted + [f"q_{v}" for v in names])]
        return " + ".join(f"({part})" for part in parts)

    hyps = [f"{val[f.var]} % {f.p} ≠ 0" for _, f in prior if not f.zero]
    hyps += [f"({shown(r, val)}) % {modulus} = 0" for r in reduced]
    if congruence:
        relation = "=" if congruence[1] == "==" else "≠"
        goal = f"({shown(goal_poly, val)}) % {modulus} {relation} {congruence[2]}"
    else:
        goal = "False" if fact is None else f"{val[fact.var]} % {fact.p} {'=' if fact.zero else '≠'} 0"
    binders = " ".join(f"(k_{v} : Fin {size[v]})" for v in inside)
    table = " → ".join([*hyps, goal])
    lines.append(f"have residue : {f'∀ {binders}, ' if binders else ''}{table} := by decide +kernel")

    for v in inside:
        lines.append(
            f"obtain ⟨k_{v}, q_{v}, hk_{v}, sub_{v}⟩ : ∃ k : Nat, ∃ q : Int, k < {size[v]} ∧ "
            f"{v} = {step[v]} * (k : Int) + {modulus} * q :=\n"
            f"  ⟨({v} % {modulus}).toNat / {step[v]}, {v} / {modulus}, by omega, by omega⟩")
    nonzero_args = []
    for j, f in prior:
        if not f.zero:
            lines.append(f"have h_{j} : {nat[f.var]} % {f.p} ≠ 0 := by omega")
            nonzero_args.append(f"h_{j}")
    if congruence:  # stated before substituting, so that the substitution rewrites it together with the goal
        subst = "".join(f"  subst sub_{v}\n" for v in inside)
        lines.append(f"have split : ({_render(congruence[0], names)} : Int) = ({shown(goal_poly, cast)}) + "
                     f"{modulus} * ({carried(congruence[0])}) := by\n{subst}  grind")
    lines += [f"subst sub_{v}" for v in inside]

    equation_args = []
    for k, (poly, r) in enumerate(zip(polys, reduced, strict=True)):
        lines += [
            f"have e_{k} : ({shown(r, cast)} : Int) = {modulus} * (-({carried(poly)})) := by grind",
            f"have f_{k} := congrArg (· % ({modulus} : Int)) e_{k}",
            f"rw [Int.mul_emod_right] at f_{k}",
            f"have g_{k} : ({shown(r, nat)}) % {modulus} = 0 := by exact_mod_cast f_{k}",
        ]
        equation_args.append(f"g_{k}")

    call = " ".join(["residue", *[f"⟨k_{v}, hk_{v}⟩" for v in inside], *nonzero_args, *equation_args])
    if congruence:
        relation = "=" if congruence[1] == "==" else "≠"
        lines.append(f"have res : ({shown(goal_poly, nat)}) % {modulus} {relation} {congruence[2]} := {call}")
        lines.append("rw [split, Int.add_mul_emod_self_left]\nexact_mod_cast res")
    elif fact is None:
        lines.append(f"exact {call}")
    else:
        lines.append(f"have res : {nat[fact.var]} % {fact.p} {'=' if fact.zero else '≠'} 0 := {call}")
        lines.append("omega")
    return "\n".join(lines)


def _value_at(terms: Poly, at: dict[int, int], modulus: int) -> int:
    return sum(int(c) * math.prod(at[i] ** e for i, e in enumerate(m) if e) for m, c in terms.items()) % modulus


def congruence_statement(cp: CompiledProblem, lhs: str, modulus: int, op: str, residue: int) -> str:
    """`∀ vars, Spec.Sat vars → P % m = r`, rebuilt from the predicate alone so that replay can check it."""
    names = list(cp.var_names)
    poly = p_from_ast(parse(lhs), names)
    binders = " ".join(f"({v} : Int)" for v in names)
    relation = "=" if op == "==" else "≠"
    return (f"∀ {binders}, Spec.Sat {' '.join(names)} → ({_render(poly, names)}) % {modulus} {relation} "
            f"{residue}")


def congruence_candidate(cp: CompiledProblem, lhs: str, modulus: int, op: str, residue: int) -> Candidate | None:
    """A conjectured `P % m == r` (or `!=`) that residue enumeration proves, or None."""
    names = list(cp.var_names)
    if not (_integer_only(cp) and 2 <= modulus <= MAX_RESIDUE_CASES and 0 <= residue < modulus):
        return None
    poly = p_from_ast(parse(lhs), names)
    if any(c.denominator != 1 for c in poly.values()):
        return None
    eqs = equations(cp)
    goal = _reduced(poly, modulus)
    idx = _vars_of(cp, [*(_reduced(e, modulus) for e in eqs), goal])
    if modulus ** len(idx) > MAX_RESIDUE_CASES:
        return None
    reduced = [_reduced(e, modulus) for e in eqs]
    for point in itertools.product(range(modulus), repeat=len(idx)):
        at = dict(zip(idx, point, strict=True))
        if all(_value_at(e, at, modulus) == 0 for e in reduced) and (
                _value_at(goal, at, modulus) == residue) != (op == "=="):
            return None
    statement = congruence_statement(cp, lhs, modulus, op, residue)
    single = [i for i, v in enumerate(names) if poly == {tuple(int(j == i) for j in range(len(names))): 1}]
    if single and residue == 0:
        fact = Fact(names[single[0]], modulus, op == "==")
        predicate = {"kind": "residue", "var": fact.var, "p": modulus, "zero": fact.zero}
        statement = statement.rsplit("→ ", 1)[0] + f"→ {_fact_lean(fact)}"
    else:
        predicate = {"kind": "congruence", "lhs": lhs, "m": modulus, "op": op, "r": residue}
    body = _residue_proof(cp, eqs, modulus, [], [], congruence=(poly, op, residue))
    text = f"{lhs} % {modulus} {op} {residue}"
    return Candidate(
        "PartialObstructionLemma", "lemma", body, statement=statement,
        scope=bounded_scope("necessary condition only"),
        extra={"obstruction_family": "MODULAR_CONGRUENCE", "necessary_condition_ast_v1": text},
        evidence={"modulus": modulus}, describes=f"every solution has {text}", predicate=predicate)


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


def search_space(cp: CompiledProblem, facts: list[Fact], default_radius: int = 40,
                 solve_bounded: bool = False) -> SearchSpace:
    """Variables defined linearly by one equation are solved for; the rest are enumerated under the residue cuts."""
    names = list(cp.var_names)
    solved: list[tuple[str, Poly, int]] = []
    taken: set[str] = set()
    for poly in equations(cp):
        for i, v in enumerate(names):
            touching = {m for m in poly if m[i]}
            unit = tuple(int(j == i) for j in range(len(names)))
            bounded = cp.bounds.get(v, (None, None))[1] is not None
            if (touching == {unit} and v not in taken and (solve_bounded or not bounded)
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


class _OutOfBudget(Exception):
    pass


def _pruning_order(space: SearchSpace, needs: list[set[str]]) -> list[str]:
    """Assign first the variables that let a constraint or a solved variable be checked soonest."""
    order: list[str] = []
    while len(order) < len(space.free):
        pending = [n - set(order) for n in needs if n - set(order)]
        group = min(pending, key=lambda n: (len(n), sorted(n))) if pending else set(space.free) - set(order)
        order += sorted(group, key=lambda v: (len(space.domains[v]), space.free.index(v)))
    return order


def search(cp: CompiledProblem, facts: list[Fact], max_points: int = 400_000,
           default_radius: int = 40) -> EngineOutcome:
    """Depth-first enumeration over the residue cuts, checking each constraint as soon as it can be.

    The budget counts the assignments actually visited, not the size of the box: a box far larger than the
    budget is still searched when the cuts and early checks prune it.
    """
    space = search_space(cp, facts, default_radius)
    wide = space.size > max_points
    if wide:  # solve for bounded variables too, and try small values first
        space = search_space(cp, facts, default_radius, solve_bounded=True)
    diag = {"search_points": float(space.size)}
    names = list(cp.var_names)
    sources = {var: {names[i] for m in rest for i, e in enumerate(m) if e} for var, rest, _ in space.solved}
    needs = []
    for c in cp.constraints:
        used = {str(n.value) for n in c.ast.walk() if n.op == "var"}
        needs.append(set().union(*[sources.get(v, {v}) for v in used]) & set(space.free))
    order = _pruning_order(space, [*needs, *sources.values()]) if wide else list(space.free)
    domains = {v: sorted(space.domains[v], key=lambda x: (abs(x), x < 0)) if wide else space.domains[v]
               for v in order}

    def depth_of(used: set[str]) -> int:
        return max((order.index(v) + 1 for v in used), default=0)

    ready: list[list] = [[] for _ in range(len(order) + 1)]
    for c, need in zip(cp.constraints, needs, strict=True):
        ready[depth_of(need)].append(c.ast)
    solved_at: list[list] = [[] for _ in range(len(order) + 1)]
    for entry in space.solved:
        solved_at[depth_of(sources[entry[0]])].append(entry)
    env: dict[str, Fraction] = {}
    budget = 3 * max_points

    def settle(depth: int) -> bool:
        """Solve what has become determined at this depth, then check the constraints that are now decidable."""
        for var, rest, coeff in solved_at[depth]:
            total = sum(c * math.prod(env[names[i]] ** e for i, e in enumerate(m) if e) for m, c in rest.items())
            value = Fraction(-total, coeff)
            lo, hi = cp.bounds.get(var, (None, None))
            if value.denominator != 1 or (lo is not None and value < lo) or (hi is not None and value > hi):
                return False
            if cp.sort_of(var) == "Nat" and value < 0:
                return False
            env[var] = value
        return all(evaluate(a, env) for a in ready[depth])

    def descend(depth: int) -> bool:
        nonlocal budget
        if depth == len(order):
            return True
        for x in domains[order[depth]]:
            budget -= 1
            if budget < 0:
                raise _OutOfBudget
            env[order[depth]] = Fraction(x)
            if settle(depth + 1) and descend(depth + 1):
                return True
        return False

    try:
        found = settle(0) and descend(0)
    except _OutOfBudget:
        return EngineOutcome("UNKNOWN", "SMT_THEORY_SOLVE",
                             detail=f"no solution within {3 * max_points} assignments of {space.size} points",
                             diagnostics=diag)
    if found:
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
