"""Finite-model synthesis for one binary operation: ground SAT encoding, CaDiCaL, LRAT."""

from __future__ import annotations

import itertools

from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.canonical_hash import magma_hash
from mathfax_agent.frozen_core.expr_parser import Node, to_text
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.sandbox import sat_worker
from mathfax_agent.schemas.certificates import bounded_scope
from mathfax_agent.schemas.errors import SpecError

ENGINE = "FINITE_SAT_CP_MODEL"
MAX_ORDER = 11


class Encoder:
    def __init__(self, n: int, constants: tuple[str, ...]) -> None:
        self.n, self.nvars, self.clauses = n, 0, []
        self.true = self.new()
        self.clauses.append([self.true])
        self.table = [[self.one_hot() for _ in range(n)] for _ in range(n)]
        self.const = {c: self.one_hot() for c in constants}
        self.memo: dict[str, list[int]] = {}

    def new(self) -> int:
        self.nvars += 1
        return self.nvars

    def vector(self) -> list[int]:
        z = [self.new() for _ in range(self.n)]
        self.clauses += [[-a, -b] for a, b in itertools.combinations(z, 2)]
        return z

    def one_hot(self) -> list[int]:
        z = self.vector()
        self.clauses.append(list(z))
        return z

    def term(self, node: Node, env: dict[str, int]) -> list[int]:
        if node.op == "var":
            if node.value in env:
                return [self.true if i == env[str(node.value)] else -self.true for i in range(self.n)]
            return self.const[str(node.value)]
        if node.op != "call":
            raise SpecError("finite algebra terms are variables, constants and applications of the operation")
        a, b = (self.term(x, env) for x in node.args)
        key = f"{a}|{b}"
        if key not in self.memo:
            z = self.vector()
            for i, j in itertools.product(range(self.n), repeat=2):
                if a[i] == -self.true or b[j] == -self.true:
                    continue
                for c in range(self.n):
                    self.clauses.append([-a[i], -b[j], -self.table[i][j][c], z[c]])
            self.memo[key] = z
        return self.memo[key]

    def formula(self, node: Node, env: dict[str, int]) -> int:
        if node.op == "!=":
            return -self.formula(Node("==", node.args), env)
        if node.op == "not":
            return -self.formula(node.args[0], env)
        e = self.new()
        if node.op == "==":
            a, b = (self.term(x, env) for x in node.args)
            for c in range(self.n):
                self.clauses.append([-e, -a[c], b[c]])
                self.clauses.append([e, -a[c], -b[c]])
            return e
        if node.op in ("and", "or", "->"):
            a, b = (self.formula(x, env) for x in node.args)
            if node.op == "->":
                a = -a
            if node.op == "and":
                self.clauses += [[-e, a], [-e, b], [e, -a, -b]]
            else:
                self.clauses += [[e, -a], [e, -b], [-e, a, b]]
            return e
        raise SpecError(f"`{node.op}` has no meaning on an unordered carrier")


def encode(cp: CompiledProblem, n: int, roles: tuple[str, ...] | None = None) -> Encoder:
    enc = Encoder(n, cp.var_names)
    for c in cp.constraints:
        if roles and c.decl.role not in roles:
            continue
        names = c.decl.forall or c.decl.exists
        instances = [enc.formula(c.ast, dict(zip(names, values, strict=True)))
                     for values in itertools.product(range(n), repeat=len(names))]
        if c.decl.exists:
            enc.clauses.append(instances)
        else:
            enc.clauses += [[x] for x in instances]
    return enc


def cnf_digest(enc: Encoder) -> str:
    return sat_worker.file_digest(enc.nvars, enc.clauses)


def lean_preamble(n: int, table: list[list[int]]) -> str:
    flat = ", ".join(str(v) for row in table for v in row)
    return (f"def tbl : List Nat := [{flat}]\n"
            f"def opw (a b : Fin {n}) : Fin {n} := ⟨(tbl[a.val * {n} + b.val]?.getD 0) % {n}, "
            "Nat.mod_lt _ (by decide)⟩")


def witness_candidate(cp: CompiledProblem, n: int, table: list[list[int]], constants: dict[str, int]) -> Candidate:
    op = cp.operations[0].name
    consts = "".join(f"({constants[c]} : Fin {n}), " for c in cp.var_names)
    body = f"exact ⟨{n}, by decide, opw, {consts}by unfold Spec.Sat; decide +kernel⟩"
    values = [constants[c] for c in cp.var_names]
    return Candidate(
        "FiniteStructureWitnessCert", "primal", body, preamble=lean_preamble(n, table),
        witness={"order": n, "operation": op, "table": table, "constants": constants},
        isomorphism_hash=magma_hash(table, values), describes=f"model of order {n}")


def synthesize(cp: CompiledProblem, n: int, timeout_s: float = 30.0) -> EngineOutcome:
    """Decide existence of a model of order exactly `n`. UNSAT only ever excludes that order."""
    if not 1 <= n <= MAX_ORDER:
        return EngineOutcome("REJECTED", ENGINE, detail=f"order {n} is outside 1..{MAX_ORDER}")
    enc = encode(cp, n)
    res = sat_worker.solve(enc.nvars, enc.clauses, timeout_s)
    diag = {"order": float(n), "variables": float(enc.nvars), "clauses": float(len(enc.clauses))}
    if res.status == "SAT":
        true = set(res.model)

        def value(vec: list[int]) -> int:
            return next(i for i, lit in enumerate(vec) if lit in true)

        table = [[value(enc.table[a][b]) for b in range(n)] for a in range(n)]
        constants = {c: value(v) for c, v in enc.const.items()}
        return EngineOutcome("CANDIDATE", ENGINE, (witness_candidate(cp, n, table, constants),),
                             detail=f"order {n} satisfiable", diagnostics=diag)
    if res.status == "UNSAT" and res.lrat_verified:
        text = " and ".join(to_text(c.ast) for c in cp.constraints)
        lemma = Candidate(
            "PartialObstructionLemma", "lemma", "", tier="TIER_2_INDEPENDENT_PROOF_CHECKER",
            scope=bounded_scope(f"carrier order {n}"),
            evidence={"checker": "lrat", "encoder": "finite_model.v1", "order": n, "cnf_digest": cnf_digest(enc),
                      "lrat": res.lrat},
            extra={"obstruction_family": "BOUNDED_DOMAIN_EXCLUSION", "necessary_condition_ast_v1": f"n != {n}"},
            describes=f"no model of order {n} ({text[:120]})", predicate={"kind": "order_excluded", "order": n})
        return EngineOutcome("BOUNDED_ONLY", ENGINE, (lemma,), detail=f"order {n} unsatisfiable", diagnostics=diag)
    return EngineOutcome("UNKNOWN", ENGINE, detail=f"order {n}: {res.status}", diagnostics=diag)
