"""Stage B: do the background hypotheses (with non-degeneracy guards) already entail False?"""

from __future__ import annotations

from mathfax_agent.composition.engines import finite_model, functional
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem
from mathfax_agent.sandbox import sat_worker, smt_worker
from mathfax_agent.schemas.certificates import GateFinding
from mathfax_agent.schemas.mathir import ProblemClass

BACKGROUND = ("BACKGROUND_HYPOTHESIS", "NON_DEGENERACY_GUARD")


def _finding(severity: str, code: str, detail: str) -> GateFinding:
    return GateFinding(stage="B_VACUITY", severity=severity, code=code, detail=detail)


def _background_smt(cp: CompiledProblem, finite: bool) -> str:
    """SMT-LIB over an uninterpreted carrier (finite algebra) or the declared numeric sorts."""
    lines = []
    if finite:
        lines.append("(declare-sort M 0)")
        sort = "M"
        lines += [f"(declare-fun {op.name} (M M) M)" for op in cp.operations]
        lines += [f"(declare-const {c} M)" for c in cp.var_names]
    else:
        sort = "Real" if any(s.sort == "Real" for s in cp.spec.symbols) else "Int"
        lines += [f"(declare-const {v} {sort})" for v in cp.var_names]
        lines += [f"(declare-fun {f.name} ({' '.join([sort] * f.arity)}) {sort})" for f in cp.operations]
        for v, (lo, hi) in cp.bounds.items():
            for op, bound in ((">=", lo), ("<=", hi)):
                if bound is not None:
                    literal = f"(- {-bound})" if bound < 0 else str(bound)
                    lines.append(f"(assert ({op} {v} {literal}))")
    for c in cp.constraints:
        if c.decl.role not in BACKGROUND:
            continue
        body = functional._smt(c.ast, "Int" if finite else sort)
        names = c.decl.forall or c.decl.exists
        if names:
            body = f"({'forall' if c.decl.forall else 'exists'} ({' '.join(f'({v} {sort})' for v in names)}) {body})"
        lines.append(f"(assert {body})")
    return "\n".join([*lines, "(check-sat)"])


def probe(cp: CompiledProblem, timeout_ms: int = 5000) -> list[GateFinding]:
    background = [c for c in cp.constraints if c.decl.role in BACKGROUND]
    if cp.problem_class is ProblemClass.HYPERGRAPH_COLORING or not background:
        return [_finding("INFO", "NO_BACKGROUND", "no background hypotheses to contradict")]
    finite = cp.problem_class is ProblemClass.FINITE_ALGEBRA
    if finite:
        for n in range(1, 5):
            enc = finite_model.encode(cp, n, roles=BACKGROUND)
            if sat_worker.solve(enc.nvars, enc.clauses, 5.0).status == "SAT":
                return [_finding("INFO", "BACKGROUND_INHABITED", f"background has a model of order {n}")]
    if any(s.sort == "Nat" for s in cp.spec.symbols):
        return [_finding("WARNING", "VACUITY_NOT_PROBED", "Nat-sorted background is not probed by SMT")]
    out = smt_worker.check_smtlib(_background_smt(cp, finite), solver="z3", timeout_ms=timeout_ms)
    if out.get("status") == "unsat":
        return [_finding("REJECT", "VACUOUS_AXIOM_CONTRADICTION",
                         "the background hypotheses alone are contradictory")]
    if out.get("status") == "sat":
        return [_finding("INFO", "BACKGROUND_CONSISTENT", "the background hypotheses are satisfiable")]
    return [_finding("WARNING", "VACUITY_UNDECIDED", "consistency of the background was not established")]
