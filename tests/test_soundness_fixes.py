"""False verdicts that must stay impossible: retyped sorts, dropped bounds, Nat literals, dropped quantifiers."""

from __future__ import annotations

import itertools
import json
import random

import pytest
import specs

from mathfax_agent.consistency.autoformalization_gate import run_gate
from mathfax_agent.consistency.claim_check import universal_claim
from mathfax_agent.consistency.lean_hazard_linter import lint
from mathfax_agent.control.formalizer import formalise, negate_conclusion
from mathfax_agent.control.live_pipeline import RunOptions, resume_run, start_run
from mathfax_agent.docs_writer.publish import publish
from mathfax_agent.frozen_core.lean_emitter import emit
from mathfax_agent.frozen_core.mathir_compiler import SORTS_BY_CLASS, compile_problem
from mathfax_agent.sandbox import lean_worker
from mathfax_agent.schemas.claims import claim_outcome, claim_statement
from mathfax_agent.schemas.errors import SpecError
from mathfax_agent.schemas.mathir import MathProblemSpec, ProblemClass
from mathfax_agent.sim import sanity_evaluator
from mathfax_agent.storage.state_db import StateDB

FAILING = [{"case_id": f"c{i}", "expected_satisfies": False, "assignment": {"x": i}} for i in range(3)]


def _spec(cls: str, sort: str | None, **extra) -> dict:
    symbol = {"name": "x"} if sort is None else {"name": "x", "sort": sort}
    body = {"spec_id": "s", "problem_class": cls, "symbols": [symbol], "sanity_cases": FAILING,
            "constraints": [{"axiom_id": "a", "expr": "x^2 == 2"}]}
    if cls == "FINITE_ALGEBRA":
        symbol.update(name="op", kind="OPERATION", arity=2)
        body["constraints"] = [{"axiom_id": "a", "expr": "op(x, x) == x", "forall": ["x"]}]
    if cls == "FUNCTIONAL_EQUATION":
        symbol.update(name="f", kind="FUNCTION", arity=1)
        body["constraints"] = [{"axiom_id": "a", "expr": "f(x) == x", "forall": ["x"]}]
    if cls == "REAL_ROOT":
        body["root_box"] = [["1", "2"]]
    return {**body, **extra}


CLASSES = [c for c in ProblemClass if c is not ProblemClass.HYPERGRAPH_COLORING]


@pytest.mark.parametrize("cls,sort", itertools.product([c.value for c in CLASSES], ["Int", "Nat", "Real", "Carrier"]))
def test_a_declared_sort_is_emitted_as_declared_or_refused(cls, sort) -> None:
    spec = MathProblemSpec.model_validate(_spec(cls, sort))
    if sort not in SORTS_BY_CLASS[ProblemClass(cls)]:
        with pytest.raises(SpecError, match="never retypes"):
            compile_problem(spec)
        return
    source = emit(compile_problem(spec)).source
    expected = {"Int": "Int", "Nat": "Nat", "Real": "Rat", "Carrier": "Fin n"}[sort]
    assert expected in source


@pytest.mark.parametrize("cls", [c.value for c in CLASSES])
def test_an_omitted_sort_takes_the_class_default(cls) -> None:
    compile_problem(MathProblemSpec.model_validate(_spec(cls, None)))


def test_bounds_are_hypotheses_of_every_semialgebraic_statement() -> None:
    spec = _spec("REAL_SEMIALGEBRAIC", "Real")
    spec["symbols"][0].update(lower="-3", upper="5")
    cp = compile_problem(MathProblemSpec.model_validate(spec))
    source = emit(cp).source
    primal, dual = source.split("def DualGoal")
    assert "((-3) ≤ x)" in primal and "(x ≤ 5)" in primal
    assert [a.axiom_id for a in cp.atoms()] == ["a", "lower_x", "upper_x"]
    assert dual.count("0 ≤") == 2
    assert lean_worker.probe(source)[0]


@pytest.mark.parametrize("cls", ["POLYNOMIAL_IDEAL", "REAL_ROOT", "FINITE_ALGEBRA", "FUNCTIONAL_EQUATION"])
def test_bounds_that_cannot_be_stated_are_refused(cls) -> None:
    spec = _spec(cls, None)
    spec["symbols"][0]["lower"] = "1"
    with pytest.raises(SpecError, match="bounds"):
        compile_problem(MathProblemSpec.model_validate(spec))


def _nat(expr: str, **extra) -> dict:
    return _spec("INTEGER_SYSTEM", "Nat", constraints=[{"axiom_id": "a", "expr": expr}], **extra)


@pytest.mark.parametrize("expr", ["x + (0 - 5) < 5", "(0 - 5) == (0 - 5)", "x > 2 - 7", "x + -(3) > 0"])
def test_literal_subtraction_in_nat_is_rejected_and_no_approval_lifts_it(expr) -> None:
    ledger = [{"assumption_id": "d", "source_phrase": "x", "formal_interpretation": "Nat",
               "hazard_class": "DOMAIN_TYPE", "human_approved": True}]
    report = run_gate(MathProblemSpec.model_validate(_nat(expr, assumptions_ledger=ledger)))
    assert not report.passed
    assert {f.code for f in report.rejections} & {"NAT_SUB_TRUNCATION", "NAT_NEGATION"}


def test_int_literals_are_not_read_as_nat() -> None:
    spec = _spec("INTEGER_SYSTEM", "Int", constraints=[{"axiom_id": "a", "expr": "x + (0 - 5) < 5"}])
    assert not [f for f in lint(compile_problem(MathProblemSpec.model_validate(spec))) if f.severity == "REJECT"]


def test_what_the_linter_accepts_over_nat_lean_evaluates_like_the_oracle() -> None:
    rng = random.Random(7)

    def term(depth: int) -> str:
        if depth == 0 or rng.random() < 0.3:
            return rng.choice(["x", "0", "1", "2", "5"])
        return f"({term(depth - 1)} {rng.choice(['+', '-', '*'])} {term(depth - 1)})"

    goals, accepted, rejected = [], 0, 0
    source = ""
    for i in range(150):
        expr = f"{term(3)} {rng.choice(['<', '<=', '==', '!=', '>'])} {term(2)}"
        cp = compile_problem(MathProblemSpec.model_validate(_nat(expr)))
        if any(f.severity == "REJECT" for f in lint(cp)):
            rejected += 1
            continue
        accepted += 1
        target = emit(cp)
        for point in (0, 1, 4):
            truth = sanity_evaluator.satisfies_case(cp, {"x": point})
            body = target.source.replace("namespace Spec", f"namespace S{i}_{point}").replace("end Spec",
                                                                                           f"end S{i}_{point}")
            source += body + (f"theorem t{i}_{point} : {'' if truth else '¬ '}S{i}_{point}.Sat {point} := by\n"
                              f"  unfold S{i}_{point}.Sat; decide +kernel\n")
            goals.append(f"t{i}_{point}")
    assert accepted >= 20 and rejected >= 20
    result = lean_worker.verify(source, tuple(goals), timeout_s=180)
    assert result.ok, result.errors


# ---------------------------------------------------------------- claims about every case
@pytest.mark.parametrize("text", [
    "Decide whether 'for every integer n, n^2 > n + 5' is true", "Prove that x^2 >= 0 for all reals",
    "Prove x^2 >= 0", "Is it true every integer n satisfies n^2 >= n?", "For all x, 3x + 1 > x.",
    "Prove that every idempotent semisymmetric quasigroup is commutative",
])
def test_universal_wording_is_recognised(text) -> None:
    assert universal_claim(text)


@pytest.mark.parametrize("text", [
    "Find a finite magma with x*x = x for all x", "Are there integers with x^2 = 2 for every choice?",
    "Prove that no real numbers satisfy x^2 < 0", "Show that x + y = 10 has a solution",
    "Decide whether x^2 + y^2 = 4z + 3 has integer solutions.", "Find positive integers solving x^2 - 61 y^2 = 1.",
])
def test_existence_wording_is_not_universal(text) -> None:
    assert not universal_claim(text)


class Drafts:
    def __init__(self, *replies: dict) -> None:
        self.replies, self.asked = list(replies), []

    def complete(self, system: str, user: str, *, label: str, max_tokens: int = 900) -> str:
        self.asked.append(user)
        return json.dumps(self.replies.pop(0))


def _cases(values, holds):
    return [{"case_id": f"c{i}", "expected_satisfies": holds(v), "assignment": {"n": v}} for i, v in enumerate(values)]


FALSE_REQUEST = "Decide whether 'for every integer n, n^2 > n + 5' is true"
FALSE_DRAFT = {
    "spec_id": "square_bound", "problem_class": "INTEGER_SYSTEM", "claim_shape": "UNIVERSAL",
    "symbols": [{"name": "n", "sort": "Int"}], "conclusion": "n^2 > n + 5",
    "sanity_cases": [{"case_id": f"c{i}", "conclusion_holds": n * n > n + 5, "assignment": {"n": n}}
                     for i, n in enumerate((0, 10, -10))],
}
AS_EXISTENCE = {
    "spec_id": "square_bound", "problem_class": "INTEGER_SYSTEM", "claim_shape": "EXISTS",
    "symbols": [{"name": "n", "sort": "Int"}], "constraints": [{"axiom_id": "a", "expr": "n^2 > n + 5"}],
    "sanity_cases": _cases((0, 10, -10), lambda n: n * n > n + 5),
}


def _run(tmp_path, request: str, *drafts: dict):
    model = Drafts(*drafts)
    workspace = tmp_path / "w"
    paused = start_run(request, workspace, RunOptions(), provider_factory=lambda *_: model)
    assert paused.verdict == "PAUSED_AWAITING_SPEC_APPROVAL", paused.message
    publish(workspace, paused)
    done = resume_run(workspace, approve=True, provider_factory=lambda *_: model, max_cycles=0)
    publish(workspace, done)
    db = StateDB(workspace, read_only=True)
    try:
        return done, db.get("spec"), db.get("target")["source"]
    finally:
        db.close()


def test_a_false_universal_claim_is_refuted_and_never_certified_true(tmp_path) -> None:
    done, spec, source = _run(tmp_path, FALSE_REQUEST, AS_EXISTENCE, FALSE_DRAFT)
    assert [c["expr"] for c in spec["constraints"]] == ["not (n^2 > n + 5)"]
    assert "¬" in source and done.verdict == "CERTIFIED_MODEL_FOUND"  # the model found is a counterexample
    outcome = claim_outcome(spec, done.verdict, {"assignment": {"n": "0"}})
    assert outcome == "CLAIM REFUTED by a counterexample: n = 0"
    assert claim_statement(spec) == "For every n: n^2 > n + 5"
    dossier = (tmp_path / "w" / "MATH_DOSSIER.md").read_text()
    assert "CLAIM REFUTED by a counterexample" in dossier and "CLAIM PROVED" not in dossier


def test_searching_for_an_instance_of_a_universal_claim_is_rejected() -> None:
    spec = MathProblemSpec.model_validate({**{k: v for k, v in AS_EXISTENCE.items() if k != "claim_shape"},
                                           "directive_text": FALSE_REQUEST})
    for shape in (None, "EXISTS", "NONEXISTENCE"):
        report = run_gate(spec.model_copy(update={"claim_shape": shape}))
        assert "UNIVERSAL_CLAIM_NOT_NEGATED" in [f.code for f in report.rejections]


def test_a_true_universal_claim_is_proved_by_refuting_its_counterexamples(tmp_path) -> None:
    draft = {"spec_id": "square_sign", "problem_class": "REAL_SEMIALGEBRAIC", "claim_shape": "UNIVERSAL",
             "symbols": [{"name": "x", "sort": "Real"}], "conclusion": "x^2 >= 0",
             "sanity_cases": [{"case_id": f"c{i}", "conclusion_holds": True, "assignment": {"x": i - 1}}
                              for i in range(3)]}
    done, spec, _ = _run(tmp_path, "Prove that x^2 >= 0 for all real numbers x", draft)
    assert done.verdict == "DEFINITIVE_INFEASIBILITY_CERTIFIED"
    assert claim_outcome(spec, done.verdict) == "CLAIM PROVED: no counterexample exists"


@pytest.mark.parametrize("hypothesis", ["n^2 > n + 5", "n + 5 < n^2"])
def test_assuming_the_conclusion_is_rejected(hypothesis) -> None:
    data = json.loads(json.dumps(FALSE_DRAFT))
    data["constraints"] = [{"axiom_id": "h", "expr": hypothesis}]
    data["directive_text"] = FALSE_REQUEST
    negate_conclusion(data)
    data["sanity_cases"] = _cases((0, 10, -10), lambda _n: False)
    report = run_gate(MathProblemSpec.model_validate(data))
    assert "CONCLUSION_ASSUMED" in [f.code for f in report.rejections]


def test_a_quantified_conclusion_is_negated_by_flipping_its_quantifier() -> None:
    data = {"claim_shape": "UNIVERSAL", "constraints": [],
            "conclusion": {"expr": "op(x, y) == op(y, x)", "forall": ["x", "y"]}}
    negate_conclusion(data)
    assert data["constraints"] == [{"axiom_id": "negated_conclusion", "expr": "not (op(x, y) == op(y, x))",
                                    "exists": ["x", "y"]}]


def test_a_claim_states_its_quantifiers() -> None:
    spec = {"claim_shape": "EXISTS", "constraints": [
        {"axiom_id": "i", "expr": "op(x, x) == x", "forall": ["x"]},
        {"axiom_id": "n", "expr": "op(x, y) != op(y, x)", "exists": ["x", "y"]}]}
    assert claim_statement(spec) == ("Some object satisfies: (for all x: op(x, x) == x) and "
                                     "(for some x, y: op(x, y) != op(y, x))")


def test_a_claim_states_its_variable_bounds() -> None:
    spec = {"claim_shape": "EXISTS", "constraints": [{"axiom_id": "a", "expr": "x^2 - 61*y^2 == 1"}],
            "symbols": [{"name": "x", "kind": "VARIABLE", "lower": "1"},
                        {"name": "y", "kind": "VARIABLE", "lower": "1", "upper": "9"}]}
    assert claim_statement(spec) == "Some object satisfies: x^2 - 61*y^2 == 1 and x >= 1 and y >= 1 and y <= 9"


def test_universal_sanity_cases_say_what_they_judge() -> None:
    draft = json.loads(json.dumps(FALSE_DRAFT))
    draft["constraints"] = [{"axiom_id": "h", "expr": "n >= 0"}]
    draft["sanity_cases"] = [
        {"case_id": "holds", "conclusion_holds": True, "assignment": {"n": 10}},
        {"case_id": "counter", "conclusion_holds": False, "assignment": {"n": 0}},
        {"case_id": "outside", "conclusion_holds": False, "hypotheses_hold": False, "assignment": {"n": -1}},
    ]
    negate_conclusion(draft)
    assert [c["expected_satisfies"] for c in draft["sanity_cases"]] == [False, True, False]
    ambiguous = json.loads(json.dumps(FALSE_DRAFT))  # "expected_satisfies" could judge either the claim or its negation
    ambiguous["sanity_cases"] = _cases((0, 10, -10), lambda n: n * n > n + 5)
    with pytest.raises(ValueError, match="conclusion_holds"):
        negate_conclusion(ambiguous)


def test_quantifying_declared_unknowns_in_a_universal_conclusion_changes_nothing() -> None:
    base = {"claim_shape": "UNIVERSAL", "problem_class": "INTEGER_SYSTEM", "symbols": [{"name": "n", "sort": "Int"}]}
    data = {**base, "conclusion": {"expr": "n^2 >= n", "forall": ["n"]}}
    negate_conclusion(data)
    assert data["constraints"] == [{"axiom_id": "negated_conclusion", "expr": "not (n^2 >= n)"}]
    for quantified in ({"exists": ["n"]}, {"forall": ["m"]}):  # these say something else, so they are kept
        data = {**base, "conclusion": {"expr": "n^2 >= m", **quantified}}
        negate_conclusion(data)
        assert set(data["constraints"][0]) - {"axiom_id", "expr"}


@pytest.mark.parametrize("draft", [{}, {"claim_shape": "UNIVERSAL"}, {"claim_shape": "EXISTS", "conclusion": "x"}])
def test_drafts_must_state_the_claim_shape_consistently(draft) -> None:
    with pytest.raises(ValueError):
        negate_conclusion(dict(draft))


def test_a_real_function_is_refused_instead_of_narrowed() -> None:
    model = Drafts({"spec_id": "f", "problem_class": "FUNCTIONAL_EQUATION", "claim_shape": "EXISTS",
                    "symbols": [{"name": "f", "kind": "FUNCTION", "arity": 1, "sort": "Real"}],
                    "constraints": [{"axiom_id": "a", "expr": "f(x + y) == f(x) + f(y)", "forall": ["x", "y"]}],
                    "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": True, "assignment":
                                      {"coefficients": [0, i]}} for i in range(3)]})
    with pytest.raises(SpecError) as caught:
        formalise(model, "Find f on the reals with f(x + y) = f(x) + f(y)")
    assert caught.value.reason_code == "UNSUPPORTED_DOMAIN" and len(model.asked) == 1


def test_built_in_specifications_still_pass_the_gate() -> None:
    for spec in (specs.QUASIGROUP, specs.PUTINAR):
        assert run_gate(MathProblemSpec.model_validate(spec)).passed
