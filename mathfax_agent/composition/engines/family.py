"""Parametric families: affine operations op(x, y) = (c1 x + c2 y + c0) mod m(t), proved for every t >= t0.

Accepted forms (the only free text a proposal contributes; it is parsed, never executed):
    op(x, y) = (<affine in x, y with coefficients in t>) mod (<polynomial in t>) for t >= <int>
    op(x, y) = (<affine in x, y with coefficients in t>) mod p
In the second form the modulus is derived as the greatest common divisor of the axiom residuals.
"""

from __future__ import annotations

import itertools
import math
import re
from fractions import Fraction

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import value_hash
from mathfax_agent.frozen_core.expr_parser import Node, calls, parse, variables
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, p_from_ast
from mathfax_agent.schemas.errors import SpecError

ENGINE = "FINITE_SAT_CP_MODEL"
_FORM = re.compile(r"^\s*(?:[A-Za-z_]\w*\s*\(\s*([a-z])\s*,\s*([a-z])\s*\)\s*=\s*)?(.*?)\s*"
                   r"(?:\(\s*mod\s+(.*?)\)\s*|\bmod\b\s*(.*?))(?:\s*(?:for|,)\s+(.*))?$", re.DOTALL)
_BOUND = re.compile(r"([a-z])\s*>=\s*(\d{1,4})")


class Rejected(SpecError):
    pass


# univariate polynomials over Q, lowest degree first
def _u_trim(a: list[Fraction]) -> list[Fraction]:
    while a and not a[-1]:
        a = a[:-1]
    return a


def _u_divmod(a: list[Fraction], b: list[Fraction]) -> tuple[list[Fraction], list[Fraction]]:
    a, q = list(a), [Fraction(0)] * max(len(a) - len(b) + 1, 0)
    while len(a) >= len(b):
        factor = a[-1] / b[-1]
        shift = len(a) - len(b)
        q[shift] = factor
        for i, c in enumerate(b):
            a[shift + i] -= factor * c
        a = _u_trim(a[:-1])
    return _u_trim(q), a


def _u_gcd(a: list[Fraction], b: list[Fraction]) -> list[Fraction]:
    while b:
        a, b = b, _u_divmod(a, b)[1]
    return a


def _primitive(a: list[Fraction]) -> list[int]:
    k = math.lcm(*(c.denominator for c in a))
    ints = [int(c * k) for c in a]
    g = math.gcd(*ints)
    ints = [c // g for c in ints]
    return [-c for c in ints] if ints[-1] < 0 else ints


def _shift(a: list[int], t0: int) -> list[int]:
    """Coefficients of a(t0 + b) in b."""
    out = [0] * len(a)
    for e, c in enumerate(a):
        for k in range(e + 1):
            out[k] += c * math.comb(e, k) * t0 ** (e - k)
    return out


def _nonneg_positive(a: list[int]) -> bool:
    return bool(a) and a[0] > 0 and all(c >= 0 for c in a)


def _render_b(a: list[int]) -> str:
    """Polynomial in `(b:Int)`; monomials are written exactly as the positivity facts name them."""
    terms = []
    for e, c in enumerate(a):
        if not c:
            continue
        base = "(b:Int)" if e == 1 else f"(b:Int)^{e}"
        coeff = f"({c})" if c < 0 else str(c)
        terms.append(coeff if e == 0 else base if c == 1 else f"{coeff}*{base}")
    return " + ".join(terms) or "0"


Affine = dict[str, list[Fraction]]  # variable name (or "" for the constant) -> polynomial in t


def _aff_add(a: Affine, b: Affine, factor: list[Fraction] | None = None) -> Affine:
    out = {k: list(v) for k, v in a.items()}
    for k, v in b.items():
        if factor is not None:
            prod = [Fraction(0)] * (len(v) + len(factor) - 1) if v and factor else []
            for i, x in enumerate(v):
                for j, y in enumerate(factor):
                    prod[i + j] += x * y
            v = prod
        cur = out.get(k, [])
        size = max(len(cur), len(v))
        out[k] = _u_trim([(cur[i] if i < len(cur) else 0) + (v[i] if i < len(v) else 0) for i in range(size)])
    return out


def parse_family(text: str) -> tuple[list[list[Fraction]], list[int] | None, int, str]:
    """Return ([c1, c2, c0] as polynomials in t, modulus or None, t0, parameter name)."""
    m = _FORM.match(text.strip().rstrip("."))
    if not m:
        raise Rejected("expected `op(x,y) = (affine) mod (polynomial) for t >= N`")
    x, y = m.group(1) or "x", m.group(2) or "y"
    body, modulus_text = m.group(3), (m.group(4) or m.group(5) or "").strip()
    tail = m.group(6) or ""
    if modulus_text in ("p", "n", "m"):
        # "mod p for p == <polynomial>" states the modulus; it must be checked, never silently replaced
        stated = re.search(rf"\b{modulus_text}\s*==?\s*([^,]+?)(?=\s*(?:,|\band\b|\bfor\b|\bwith\b|$))", tail)
        if stated:
            modulus_text = stated.group(1).strip()
        elif re.search(rf"\b{modulus_text}\s*(?:==?|≡)", tail):
            raise Rejected(f"state the modulus as `{modulus_text} == <polynomial>`")
    node = parse(body)
    params = variables(node) - {x, y}
    mod_node = None
    if modulus_text not in ("p", "n", "m"):
        mod_node = parse(modulus_text)
        params |= variables(mod_node)
    if len(params) != 1 or calls(node):
        raise Rejected(f"exactly one parameter is required, found {sorted(params)}")
    t = params.pop()
    bound = _BOUND.search(tail)
    t0 = int(bound.group(2)) if bound and bound.group(1) == t else 2
    poly = p_from_ast(node, [x, y, t])
    coeffs: list[list[Fraction]] = [[], [], []]
    for (ex, ey, et), c in poly.items():
        if ex + ey > 1:
            raise Rejected("the operation must be affine in its arguments")
        slot = 0 if ex else 1 if ey else 2
        coeffs[slot] += [Fraction(0)] * (et + 1 - len(coeffs[slot]))
        coeffs[slot][et] += c
    if any(c.denominator != 1 for part in coeffs for c in part):
        raise Rejected("coefficients must be integers")
    modulus = None
    if mod_node is not None:
        uni = p_from_ast(mod_node, [t])
        modulus = [uni.get((e,), Fraction(0)) for e in range(max((m[0] for m in uni), default=0) + 1)]
        if any(c.denominator != 1 for c in modulus):
            raise Rejected("the modulus must have integer coefficients")
        modulus = [int(c) for c in _u_trim(modulus)]
    return coeffs, modulus, t0, t


def _term(node: Node, coeffs: list[list[Fraction]]) -> Affine:
    if node.op == "var":
        return {str(node.value): [Fraction(1)]}
    if node.op != "call":
        raise Rejected("family proofs support variables and applications of the operation only")
    a, b = (_term(x, coeffs) for x in node.args)
    out = _aff_add({}, a, coeffs[0])
    out = _aff_add(out, b, coeffs[1])
    return _aff_add(out, {"": coeffs[2]}) if coeffs[2] else out


def _lean_affine(a: Affine, names: dict[str, str]) -> str:
    parts = []
    for var, poly in a.items():
        if poly:
            c = _render_b([int(x) for x in poly])
            parts.append(f"({c})" if var == "" else f"({c})*{names[var]}")
    return " + ".join(parts) or "0"


def _preamble(op: str, c1: str, c2: str, c0: str, m: str, gt_proof: str) -> str:
    u = "(x.val:Int)"
    expr = f"(({c1})*{u} + ({c2})*(y.val:Int) + ({c0}))"
    return f"""theorem aff_congr (m c1 c2 c0 a b a' b' : Int) (ha : a % m = a' % m) (hb : b % m = b' % m) :
    (c1*a + c2*b + c0) % m = (c1*a' + c2*b' + c0) % m := by
  have ea := Int.emod_add_mul_ediv a m
  have eb := Int.emod_add_mul_ediv b m
  have ea' := Int.emod_add_mul_ediv a' m
  have eb' := Int.emod_add_mul_ediv b' m
  have key : c1*a + c2*b + c0 = (c1*a' + c2*b' + c0) + m * (c1*(a/m - a'/m) + c2*(b/m - b'/m)) := by grind
  rw [key, Int.add_mul_emod_self_left]

theorem ne_of_small_diff (m u v d : Int) (hd : u - v = d) (h0 : d ≠ 0) (h1 : -m < d) (h2 : d < m) :
    u % m ≠ v % m := by
  intro h
  have z : d % m = 0 := by rw [← hd, Int.sub_emod, h, Int.sub_self, Int.zero_emod]
  by_cases hp : 0 ≤ d
  · rw [Int.emod_eq_of_lt hp h2] at z; exact h0 z
  · have e : (d + m) % m = d % m := Int.add_emod_right ..
    rw [Int.emod_eq_of_lt (by omega) (by omega), z] at e
    omega

def mI (b : Nat) : Int := {m}
theorem mI_gt (b : Nat) : 1 < mI b ∧ (b:Int) < mI b := by
{gt_proof}
  unfold mI; omega
def opf (b : Nat) (x y : Fin (mI b).toNat) : Fin (mI b).toNat :=
  ⟨({expr} % mI b).toNat, by
    have h := (mI_gt b).1
    have h1 := Int.emod_lt_of_pos {expr} (b := mI b) (by omega)
    have h0 := Int.emod_nonneg {expr} (b := mI b) (by omega)
    omega⟩
theorem opf_val (b : Nat) (x y : Fin (mI b).toNat) :
    ((opf b x y).val : Int) = {expr} % mI b := by
  have h := (mI_gt b).1
  have h0 := Int.emod_nonneg {expr} (b := mI b) (by omega)
  exact Int.toNat_of_nonneg h0
theorem opf_cong (b : Nat) (x y : Fin (mI b).toNat) (u v : Int)
    (hx : (x.val:Int) % mI b = u % mI b) (hy : (y.val:Int) % mI b = v % mI b) :
    ((opf b x y).val : Int) % mI b = (({c1})*u + ({c2})*v + ({c0})) % mI b := by
  rw [opf_val, Int.emod_emod]; exact aff_congr _ _ _ _ _ _ _ _ hx hy
theorem fin_eq_of_emod (b : Nat) (p q : Fin (mI b).toNat) (h : (p.val:Int) % mI b = (q.val:Int) % mI b) : p = q := by
  have hm := (mI_gt b).1
  have hp := p.isLt
  have hq := q.isLt
  rw [Int.emod_eq_of_lt (by omega) (by omega), Int.emod_eq_of_lt (by omega) (by omega)] at h
  exact Fin.ext (by omega)"""


def _positivity(degree: int, indent: str) -> str:
    lines = [f"{indent}have p1 : (0:Int) ≤ (b:Int) := by omega"]
    lines += [f"{indent}have p{e} : (0:Int) ≤ (b:Int)^{e} := Int.pow_nonneg (by omega)" for e in range(2, degree + 1)]
    return "\n".join(lines)


def _cong(node: Node, env: dict[str, str]) -> tuple[str, str]:
    """(Lean proof that value % m = symbolic % m, symbolic integer term)."""
    if node.op == "var":
        v = env[str(node.value)]
        return "rfl", f"(({v}).val:Int)"
    (pa, ua), (pb, ub) = (_cong(x, env) for x in node.args)
    a, b = (_value(x, env) for x in node.args)
    return f"(opf_cong N {a} {b} {ua} {ub} {pa} {pb})", f"(C1*{ua} + C2*{ub} + C0)"


def _value(node: Node, env: dict[str, str]) -> str:
    if node.op == "var":
        return env[str(node.value)]
    a, b = (_value(x, env) for x in node.args)
    return f"(opf N {a} {b})"


def verify(cp: CompiledProblem, text: str) -> EngineOutcome:
    """Check a proposed family symbolically and build the Lean proof of the parametric goal."""
    try:
        return _verify(cp, text)
    except SpecError as exc:
        return EngineOutcome("REJECTED", ENGINE, detail=str(exc))


def _verify(cp: CompiledProblem, text: str) -> EngineOutcome:
    if cp.var_names or len(cp.operations) != 1:
        return EngineOutcome("REJECTED", ENGINE, detail="family lifting supports one operation and no constants")
    coeffs, modulus, t0, param = parse_family(text)
    equations, disequalities = [], []
    for c in cp.constraints:
        if c.ast.op == "==" and not c.decl.exists:
            equations.append(c)
        elif c.ast.op == "!=" and c.decl.exists:
            disequalities.append(c)
        else:
            raise Rejected(f"constraint {c.decl.axiom_id} is not a universal equation or existential disequality")

    residuals = []
    for c in equations:
        lhs, rhs = (_term(x, coeffs) for x in c.ast.args)
        residuals.append(_aff_add(lhs, rhs, [Fraction(-1)]))
    polys = [p for r in residuals for p in r.values() if p]
    if modulus is None:
        if not polys:
            raise Rejected("the axioms hold identically, so no modulus is determined; state it explicitly")
        common = polys[0]
        for p in polys[1:]:
            common = _u_gcd(common, p)
        modulus = _primitive(common)
    if len(modulus) < 2:
        raise Rejected(f"the axiom residuals force a constant modulus {modulus}; no infinite family")
    failure = Rejected("the modulus is not provably > 1 and unbounded in the parameter")
    for start in sorted({t0, t0 + 1, t0 + 2, 3, 4, 5}):
        shifted = _shift(modulus, start)
        over_one = [shifted[0] - 1, *shifted[1:]]
        over_b = [shifted[0], shifted[1] - 1, *shifted[2:]] if len(shifted) > 1 else []
        if start < t0 or not (_nonneg_positive(over_one) and _nonneg_positive(over_b)):
            continue
        try:
            return _build(cp, coeffs, modulus, start, param, equations, disequalities, residuals)
        except Rejected as exc:
            failure = exc
    raise failure


def _build(cp: CompiledProblem, coeffs: list[list[Fraction]], modulus: list[int], t0: int, param: str,
           equations: list, disequalities: list, residuals: list[Affine]) -> EngineOutcome:
    """Prove the family for every parameter value >= t0, or raise `Rejected`."""
    coeffs_b = [[Fraction(x) for x in _shift([int(c) for c in part], t0)] if part else [] for part in coeffs]
    modulus_b = _shift(modulus, t0)

    quotients = []
    for c, residual in zip(equations, residuals, strict=True):
        quotient: Affine = {}
        for var, poly in residual.items():
            if not poly:
                continue
            q, r = _u_divmod(poly, [Fraction(x) for x in modulus])
            if r:
                raise Rejected(f"axiom {c.decl.axiom_id} does not hold modulo the modulus")
            if any(x.denominator != 1 for x in q):
                raise Rejected("non-integral quotient")
            quotient[var] = [Fraction(x) for x in _shift([int(x) for x in q], t0)]
        quotients.append(quotient)

    witnesses = []
    for c in disequalities:
        names = c.decl.exists
        lhs, rhs = (_term(x, coeffs) for x in c.ast.args)
        diff = _aff_add(lhs, rhs, [Fraction(-1)])
        for values in itertools.product((0, 1), repeat=len(names)):
            d = diff.get("", [])
            for name, value in zip(names, values, strict=True):
                if value:
                    d = _aff_add({"": d}, {"": diff.get(name, [])})[""]
            if not d:
                continue
            d_b = _shift([int(x) for x in d], t0)
            size = max(len(d_b), len(modulus_b))
            pad = lambda a, size=size: a + [0] * (size - len(a))  # noqa: E731
            low = [m - x for m, x in zip(pad(modulus_b), pad(d_b), strict=True)]
            high = [m + x for m, x in zip(pad(modulus_b), pad(d_b), strict=True)]
            nonzero = _nonneg_positive(d_b) or _nonneg_positive([-x for x in d_b])
            if nonzero and _nonneg_positive(low) and _nonneg_positive(high):
                witnesses.append((values, d_b))
                break
        else:
            raise Rejected(f"{c.decl.axiom_id} has no provable 0/1 witness: the family may be degenerate")

    op = cp.operations[0].name
    c_text = [_render_b([int(x) for x in part]) for part in coeffs_b]
    preamble = _preamble(op, *c_text, _render_b(modulus_b), _positivity(len(modulus_b) - 1, "  "))
    names_list = []
    tactics = []
    for c, quotient in zip(equations, quotients, strict=True):
        vs = c.decl.forall
        env = {v: v for v in vs}
        (pl, ul), (pr, ur) = (_cong(x, env) for x in c.ast.args)
        lhs_v, rhs_v = (_value(x, env) for x in c.ast.args)
        ul, ur = (s.replace("C1", f"({c_text[0]})").replace("C2", f"({c_text[1]})").replace("C0", f"({c_text[2]})")
                  for s in (ul, ur))
        pl, pr = (s.replace("C1", f"({c_text[0]})").replace("C2", f"({c_text[1]})").replace("C0", f"({c_text[2]})")
                  for s in (pl, pr))
        q_text = _lean_affine(quotient, {v: f"(({v}).val:Int)" for v in vs})
        block = [f"intro {' '.join(vs)}" if vs else "skip",
                 f"refine fin_eq_of_emod N {lhs_v} {rhs_v} ?_"]
        block.append(f"have l : (({lhs_v}).val : Int) % mI N = {ul} % mI N := {pl}")
        block.append(f"have r : (({rhs_v}).val : Int) % mI N = {ur} % mI N := {pr}")
        block.append(f"have e : {ul} = {ur} + mI N * ({q_text}) := by unfold mI; grind")
        block.append("rw [l, r, e, Int.add_mul_emod_self_left]")
        tactics.append(block)
        names_list.append(c.decl.axiom_id)

    blocks = dict(zip(names_list, tactics, strict=True))
    for c, (values, d_b) in zip(disequalities, witnesses, strict=True):
        vs = c.decl.exists
        fins = {v: ("(⟨1, h1⟩ : Fin (mI N).toNat)" if val else "(⟨0, by omega⟩ : Fin (mI N).toNat)")
                for v, val in zip(vs, values, strict=True)}
        env = fins
        (pl, ul), (pr, ur) = (_cong(x, env) for x in c.ast.args)
        lhs_v, rhs_v = (_value(x, env) for x in c.ast.args)
        ul, ur, pl, pr = (s.replace("C1", f"({c_text[0]})").replace("C2", f"({c_text[1]})")
                          .replace("C0", f"({c_text[2]})") for s in (ul, ur, pl, pr))
        block = ["have h1 : 1 < (mI N).toNat := by omega",
                 f"refine ⟨{', '.join(fins[v] for v in vs)}, ?_⟩",
                 "intro h",
                 "have h' := congrArg (fun z : Fin (mI N).toNat => (z.val : Int) % mI N) h",
                 f"have l : (({lhs_v}).val : Int) % mI N = {ul} % mI N := {pl}",
                 f"have r : (({rhs_v}).val : Int) % mI N = {ur} % mI N := {pr}",
                 "have h'' := l.symm.trans (h'.trans r)",
                 _positivity(max(len(d_b), len(modulus_b)) - 1, ""),
                 f"exact ne_of_small_diff (mI N) _ _ ({_render_b(d_b)}) (by grind) (by omega) "
                 "(by unfold mI; omega) (by unfold mI; omega) h''"]
        blocks[c.decl.axiom_id] = block

    order = [c.decl.axiom_id for c in cp.constraints]
    body = ["intro N", "have hm := mI_gt N",
            f"refine ⟨(mI N).toNat, by omega, opf N, {', '.join('?' + f'g{i}' for i in range(len(order)))}⟩"
            if len(order) > 1 else "refine ⟨(mI N).toNat, by omega, opf N, ?g0⟩"]
    for i, axiom_id in enumerate(order):
        body.append(f"case g{i} =>")
        body += ["  " + line for chunk in blocks[axiom_id] for line in chunk.splitlines()]

    body = [line.replace("(b:Int)", "(N:Int)") for line in body]
    readable = [_poly_text(part, param) for part in coeffs]
    formula = (f"{op}(x, y) = (({readable[0]})*x + ({readable[1]})*y + ({readable[2]})) mod "
               f"({_poly_text(modulus, param)}) for every {param} >= {t0}")
    candidate = Candidate(
        "ParameterizedFamilyWitnessCert", "parametric", "\n".join(body), preamble=preamble,
        witness={"formula": formula, "coefficients": [[str(x) for x in part] for part in coeffs],
                 "modulus": modulus, "t0": t0},
        extra={"parameter_signature": f"{param} : Nat, {param} >= {t0}", "constructive_formula": formula},
        isomorphism_hash=value_hash("family", [[[str(x) for x in p] for p in coeffs], modulus]),
        describes=f"infinite family: {formula}")
    return EngineOutcome("CANDIDATE", ENGINE, (candidate,), detail="symbolic family check passed")


def _poly_text(part: list, param: str) -> str:
    terms = []
    for e, c in enumerate(part):
        if not c:
            continue
        c = int(c)
        base = "" if e == 0 else param if e == 1 else f"{param}^{e}"
        body = str(abs(c)) if not base else base if abs(c) == 1 else f"{abs(c)}*{base}"
        terms.append(("-" if c < 0 else "+", body))
    if not terms:
        return "0"
    head = ("-" if terms[0][0] == "-" else "") + terms[0][1]
    return head + "".join(f" {s} {b}" for s, b in terms[1:])

