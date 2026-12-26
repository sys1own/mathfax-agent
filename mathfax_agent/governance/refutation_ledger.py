"""Rung-0 pre-filter and minimal refutation records. Runs before any solver or kernel call."""

from __future__ import annotations

import re
from fractions import Fraction

from mathfax_agent.composition.engines import functional
from mathfax_agent.frozen_core.expr_parser import parse, variables
from mathfax_agent.governance.progress_functional import predicate_smt
from mathfax_agent.sandbox import smt_worker
from mathfax_agent.schemas.control_contracts import LocalProbeProposal
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.storage.sealing import SealTag, seal_jcs

MOVE_FIELDS = ("action_type", "finite_domain_bounds", "symbolic_family_expr", "candidate_witness",
               "smt_instantiations", "conjectured_obstruction", "ansatz_monomial_basis_or_multiplier",
               "pivot_target_paradigm")


def move_key(p: LocalProbeProposal) -> str:
    """Identity of the mathematical move: prose fields and identifiers do not make it new."""
    data = p.model_dump(mode="json", include=set(MOVE_FIELDS))
    text = {k: re.sub(r"\s+", "", v) if isinstance(v, str) else v for k, v in data.items()}
    return seal_jcs(SealTag.PROBLEM_MAP, text)


def _entailed_text(predicates: list[dict], text: str) -> bool:
    node = parse(text)
    premises = [x for x in (predicate_smt(q) for q in predicates) if x]
    if not premises:
        return False
    names = sorted({v for v, _ in premises} | variables(node))
    lines = [f"(declare-const {v} Int)" for v in names]
    lines += [f"(assert {body})" for _, body in premises]
    lines += [f"(assert (not {functional._smt(node, 'Int')}))", "(check-sat)"]
    return smt_worker.check_smtlib("\n".join(lines), solver="z3", timeout_ms=2000).get("status") == "unsat"


def rung0(p: LocalProbeProposal, tried: set[str], predicates: list[dict]) -> str | None:
    """A reason to discard the proposal at zero cost, or None to run it."""
    if move_key(p) in tried:
        return "duplicate of an earlier move"
    for var, value in p.candidate_witness.items():
        for q in predicates:
            if q.get("kind") == "residue" and q["var"] == var:
                try:
                    number = Fraction(str(value))
                except (ValueError, ZeroDivisionError):
                    continue
                if (number % int(q["p"]) == 0) != q["zero"]:
                    need = f"{var} % {q['p']} {'==' if q['zero'] else '!='} 0"
                    return f"candidate {var}={value} violates the certified condition {need}"
    if p.conjectured_obstruction:
        try:
            if _entailed_text(predicates, p.conjectured_obstruction.strip()):
                return "the conjecture is already entailed by certified conditions (no new information)"
        except SpecError:
            return None
    return None


def relevance(record: dict, focus: dict) -> float:
    """Rel = 0.35 paradigm + 0.30 symbol overlap + 0.20 engine + 0.15 domain overlap."""
    symbols, wanted = set(record.get("symbols", ())), set(focus.get("symbols", ()))
    return (0.35 * (record.get("paradigm") == focus.get("paradigm"))
            + 0.30 * len(symbols & wanted) / max(1, len(wanted))
            + 0.20 * (record.get("engine") == focus.get("engine"))
            + 0.15 * (record.get("problem_class") == focus.get("problem_class")))
