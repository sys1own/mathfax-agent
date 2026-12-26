"""Five-stage pre-lock anti-drift gate. Stage E (human sign-off) is the only way to an approved INIT_LOCK."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from fractions import Fraction

from mathfax_agent.composition.engines import finite_model
from mathfax_agent.consistency import claim_check, lean_hazard_linter, trivial_canary, vacuity_probe
from mathfax_agent.frozen_core.fragment_router import route
from mathfax_agent.frozen_core.lean_emitter import emit
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, compile_problem
from mathfax_agent.sandbox import lean_worker
from mathfax_agent.schemas.certificates import AutoformalizationAudit, GateFinding
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.lean_spec import InitLock, LeanTargetSpec
from mathfax_agent.schemas.mathir import MathProblemSpec, ProblemClass, SanityTestCase
from mathfax_agent.sim import parity_32pt, sanity_evaluator
from mathfax_agent.storage.sealing import SealTag, seal_jcs


@dataclass(frozen=True)
class GateReport:
    spec: MathProblemSpec  # with routed_engines filled in
    compiled: CompiledProblem
    target: LeanTargetSpec
    audit: AutoformalizationAudit
    spec_seal: str
    target_seal: str
    audit_seal: str

    @property
    def passed(self) -> bool:
        return self.audit.passed

    @property
    def rejections(self) -> list[GateFinding]:
        return [f for f in self.audit.findings if f.severity == "REJECT"]


def _int(value: object) -> str:
    v = int(str(value))
    return f"({v})" if v < 0 else str(v)


def _rat(value: object) -> str:
    v = Fraction(str(value))
    return f"(({v.numerator} : Rat) / {v.denominator})"


def _lean_case(cp: CompiledProblem, case: SanityTestCase, index: int) -> tuple[str, str] | None:
    """(auxiliary definitions, proposition) asserting that the case satisfies the Lean predicate."""
    cls, a = cp.problem_class, case.assignment
    if cls is ProblemClass.FINITE_ALGEBRA:
        table = a.get("table") or a.get(cp.operations[0].name)
        n = len(table)
        pre = finite_model.lean_preamble(n, table).replace("tbl", f"tbl{index}").replace("opw", f"opw{index}")
        consts = " ".join(f"({int(a[c])} : Fin {n})" for c in cp.var_names)
        return pre, f"Spec.Sat {n} opw{index} {consts}".rstrip()
    if cls is ProblemClass.HYPERGRAPH_COLORING:
        listing = ", ".join(str(int(v)) for v in a["coloring"])
        return f"def col{index} : List Nat := [{listing}]", f"Spec.Proper (fun v => col{index}[v]?.getD 0)"
    if cls is ProblemClass.INTEGER_SYSTEM:
        groups: dict[str, list[str]] = {}
        for v in cp.var_names:
            groups.setdefault("Nat" if cp.sort_of(v) == "Nat" else "Int", []).append(v)
        return "", "Spec.Sat " + " ".join(_int(a[v]) for g in groups.values() for v in g)
    if cls in (ProblemClass.REAL_SEMIALGEBRAIC, ProblemClass.POLYNOMIAL_IDEAL):
        return "", "Spec.SatQ " + " ".join(_rat(a[v]) for v in cp.var_names)
    if cls is ProblemClass.REAL_ROOT:
        return "", f"Spec.P {_rat(a[cp.var_names[0]])} = 0"
    return None


def _unfold(prop: str) -> str:
    name = prop.split()[0]
    extra = " Spec.edges" if name == "Spec.Proper" else ""
    return f"unfold {name}{extra}"


def _lean_truth(target: LeanTargetSpec, pre: str, prop: str, expected: bool) -> bool | None:
    """Ask the kernel which way the ground proposition goes."""
    for value in (expected, not expected):
        statement = prop if value else f"¬ ({prop})"
        source = f"{target.source}\n{pre}\ntheorem sanity : {statement} := by\n  {_unfold(prop)}; decide +kernel\n"
        if lean_worker.verify(source, ("sanity",), timeout_s=60).ok:
            return value
    return None


def _sanity_stage(cp: CompiledProblem, target: LeanTargetSpec) -> tuple[list[GateFinding], list[str]]:
    findings: list[GateFinding] = []
    transcript: list[str] = []

    def reject(code: str, detail: str) -> None:
        findings.append(GateFinding(stage="D_SANITY_PROBE", severity="REJECT", code=code, detail=detail))

    batch: list[tuple[SanityTestCase, str, str]] = []
    for i, case in enumerate(cp.spec.sanity_cases):
        try:
            oracle = sanity_evaluator.satisfies_case(cp, case.assignment)
            lean = _lean_case(cp, case, i)
        except (SpecError, KeyError, TypeError, ValueError, IndexError, ZeroDivisionError) as exc:
            reject("SANITY_CASE_UNEVALUABLE", f"{case.case_id}: {type(exc).__name__}: {exc}")
            continue
        transcript.append(f"{case.case_id}: expected={case.expected_satisfies} mathir={oracle}")
        if oracle != case.expected_satisfies:
            reject("AUTOFORMALIZATION_DRIFT_DETECTED",
                   f"{case.case_id}: MathIR evaluates to {oracle}, expected {case.expected_satisfies}")
        if lean:
            batch.append((case, *lean))

    if batch:
        theorems = tuple(f"sanity_{i}" for i in range(len(batch)))
        body = "".join(
            f"{pre}\ntheorem sanity_{i} : {prop if case.expected_satisfies else f'¬ ({prop})'} := by\n"
            f"  {_unfold(prop)}; decide +kernel\n" for i, (case, pre, prop) in enumerate(batch))
        result = lean_worker.verify(f"{target.source}\n{body}", theorems, timeout_s=90)
        for case, pre, prop in batch:
            truth = case.expected_satisfies if result.ok else _lean_truth(target, pre, prop, case.expected_satisfies)
            transcript.append(f"{case.case_id}: lean={truth}")
            if truth is None:
                reject("SANITY_UNDECIDABLE_IN_LEAN", f"{case.case_id}: the kernel could decide neither polarity")
            elif truth != case.expected_satisfies:
                reject("AUTOFORMALIZATION_DRIFT_DETECTED",
                       f"{case.case_id}: Lean evaluates to {truth}, expected {case.expected_satisfies}")
    elif cp.problem_class is ProblemClass.FUNCTIONAL_EQUATION:
        findings.append(GateFinding(
            stage="D_SANITY_PROBE", severity="WARNING", code="LEAN_DIFFERENTIAL_UNAVAILABLE",
            detail="quantified functional equations are sampled by the MathIR oracle only"))
    return findings, transcript


GRID = (0, 1, 2, 3, -1, -2, -3, 5, 6, 7, -5)
GRID_POINTS = 6  # of each truth value
GRID_TRIES = 4000


def _grid_points(cp: CompiledProblem) -> list[tuple[dict[str, int], bool]]:
    """Small points with their exact truth value: a few the oracle accepts and a few it rejects."""
    names = list(cp.var_names)
    axes = []
    for name in names:
        lo, hi = cp.bounds.get(name, (None, None))
        values = dict.fromkeys([v for v in (lo, hi) if v is not None] + list(GRID))
        axes.append([v for v in values if (cp.sort_of(name) != "Nat" or v >= 0)
                     and (lo is None or v >= lo) and (hi is None or v <= hi)] or [lo if lo is not None else hi])
    total = math.prod(len(a) for a in axes)
    out: list[tuple[dict[str, int], bool]] = []
    found = {True: 0, False: 0}
    step = 1 if total <= GRID_TRIES else total // GRID_TRIES | 1
    for k in range(min(total, GRID_TRIES)):
        index, point = (k * step) % total, {}
        for name, axis in zip(names, axes, strict=True):
            index, at = divmod(index, len(axis))
            point[name] = axis[at]
        try:
            truth = sanity_evaluator.satisfies_case(cp, point)
        except (SpecError, ZeroDivisionError):
            continue
        if found[truth] < GRID_POINTS:
            found[truth] += 1
            out.append((point, truth))
        if min(found.values()) >= GRID_POINTS:
            break
    return out


def _divergence_stage(cp: CompiledProblem, target: LeanTargetSpec) -> list[GateFinding]:
    """The emitted statement must agree with the exact oracle on points the model did not choose."""
    if cp.problem_class not in (ProblemClass.INTEGER_SYSTEM, ProblemClass.REAL_SEMIALGEBRAIC,
                                ProblemClass.POLYNOMIAL_IDEAL) or not cp.var_names:
        return []
    goals = []
    for i, (point, truth) in enumerate(_grid_points(cp)):
        _, prop = _lean_case(cp, SanityTestCase(case_id=f"grid{i}", expected_satisfies=truth, assignment=point), i)
        goals.append((point, truth, prop))
    if not goals:
        return []
    body = "".join(f"theorem grid_{i} : {prop if truth else f'¬ ({prop})'} := by\n  {_unfold(prop)}; decide +kernel\n"
                   for i, (_, truth, prop) in enumerate(goals))
    result = lean_worker.verify(f"{target.source}\n{body}", tuple(f"grid_{i}" for i in range(len(goals))),
                                timeout_s=90)
    if result.ok:
        return []
    for point, truth, prop in goals:
        if _lean_truth(target, "", prop, truth) != truth:
            return [GateFinding(stage="D_SANITY_PROBE", severity="REJECT", code="ORACLE_LEAN_DIVERGENCE",
                                detail=f"at {point} the request's arithmetic says {truth} but the Lean statement "
                                       "does not")]
    return [GateFinding(stage="D_SANITY_PROBE", severity="REJECT", code="ORACLE_LEAN_DIVERGENCE",
                        detail="; ".join(result.errors)[:600])]


def run_gate(spec: MathProblemSpec) -> GateReport:
    """Stages A-D. Never seals anything; `seal_init_lock` needs the human decision."""
    cp = compile_problem(spec)
    spec = spec.model_copy(update={"routed_engines": route(cp)})
    cp = compile_problem(spec)
    target = emit(cp)
    findings = lean_hazard_linter.lint(cp) + claim_check.check(cp)
    ok, errors, _ = lean_worker.probe(target.source)
    if not ok:
        findings.append(GateFinding(stage="A_HAZARD_LINT", severity="REJECT", code="LEAN_TARGET_ILL_TYPED",
                                    detail="; ".join(errors)[:600]))
    findings += vacuity_probe.probe(cp) + trivial_canary.probe(cp)
    transcript: list[str] = []
    if ok:
        sanity, transcript = _sanity_stage(cp, target)
        findings += sanity
        if not any(f.severity == "REJECT" for f in findings):
            findings += _divergence_stage(cp, target)
    if not any(case.expected_satisfies for case in cp.spec.sanity_cases):
        findings.append(GateFinding(
            stage="D_SANITY_PROBE", severity="WARNING", code="NO_ACCEPTING_EXAMPLE",
            detail="no sanity case satisfies the specification, so nothing here shows it is not over-constrained"))
    if cp.problem_class in (ProblemClass.REAL_SEMIALGEBRAIC, ProblemClass.POLYNOMIAL_IDEAL):
        if not parity_32pt.atoms_agree(cp, seal_jcs(SealTag.PARITY_REPORT, spec)):
            findings.append(GateFinding(stage="D_SANITY_PROBE", severity="REJECT", code="TRANSLATION_PARITY_FAILED",
                                        detail="normalised polynomials disagree with the source constraints"))
    spec_seal = seal_jcs(SealTag.MATH_PROBLEM_SPEC, spec)
    target_seal = seal_jcs(SealTag.LEAN_TARGET_SPEC, target)
    audit = AutoformalizationAudit(
        spec_seal=spec_seal, lean_target_seal=target_seal, findings=tuple(findings),
        sanity_transcript=tuple(transcript), passed=not any(f.severity == "REJECT" for f in findings))
    return GateReport(spec, cp, target, audit, spec_seal, target_seal,
                      seal_jcs(SealTag.AUTOFORMALIZATION_AUDIT, audit))


def annotate(report: GateReport, notes: tuple[GateFinding, ...]) -> GateReport:
    """Add facts about how the specification came to be, for the reviewer. A note can never pass or fail it."""
    if not notes:
        return report
    if any(note.severity == "REJECT" for note in notes):
        raise ValueError("a note cannot reject")
    audit = report.audit.model_copy(update={"findings": report.audit.findings + notes})
    return replace(report, audit=audit, audit_seal=seal_jcs(SealTag.AUTOFORMALIZATION_AUDIT, audit))


def seal_init_lock(report: GateReport, human_approved: bool) -> tuple[InitLock, str]:
    """Stage E: bind spec (0x01), target (0x02) and audit (0x14) under tag 0x07."""
    if not report.passed:
        raise SpecError("the autoformalization gate rejected this specification")
    if not human_approved:
        raise SpecError("sealing requires explicit approval of the formal specification")
    lock = InitLock(spec_seal=report.spec_seal, lean_target_seal=report.target_seal, audit_seal=report.audit_seal,
                    human_approved=True, lean_toolchain=report.spec.lean_toolchain_pin)
    return lock, seal_jcs(SealTag.INIT_LOCK, lock)
