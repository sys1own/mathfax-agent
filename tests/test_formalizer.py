"""Plain-English formalisation: format repair, the bounded revision, and what a revision is allowed to do."""

from __future__ import annotations

import json

import pytest

from mathfax_agent.consistency.autoformalization_gate import run_gate
from mathfax_agent.control.formalizer import formalise, normalise
from mathfax_agent.control.live_pipeline import RunOptions, resume_run, start_run
from mathfax_agent.control.preflight_scope import preflight
from mathfax_agent.docs_writer.publish import publish
from mathfax_agent.schemas.errors import PreflightRefused, SpecError
from mathfax_agent.schemas.mathir import MathProblemSpec

SQUARE = {
    "spec_id": "square", "problem_class": "INTEGER_SYSTEM", "claim_shape": "EXISTS",
    "symbols": [{"name": "x", "sort": "Int", "lower": "0", "upper": "9"}],
    "constraints": [{"axiom_id": "eq", "expr": "x^2 == 49"}],
    "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": x == 7, "assignment": {"x": x}}
                     for i, x in enumerate((7, 3, 4))],
}
MISLABELLED = {**SQUARE, "sanity_cases": [{**SQUARE["sanity_cases"][0], "assignment": {"x": 6}},
                                          *SQUARE["sanity_cases"][1:]]}
REQUEST = "Find an integer x between 0 and 9 whose square is 49."


class Drafts:
    """Replays model replies and keeps what each call was asked."""

    def __init__(self, *replies: dict | str) -> None:
        self.replies, self.asked = list(replies), []

    def complete(self, system: str, user: str, *, label: str, max_tokens: int = 900) -> str:
        self.asked.append(user)
        reply = self.replies.pop(0)
        return reply if isinstance(reply, str) else json.dumps(reply)


def codes(report) -> list[str]:
    return [f.code for f in report.audit.findings]


def test_accepted_draft_is_not_revised() -> None:
    model = Drafts(SQUARE)
    result = formalise(model, REQUEST)
    assert result.report.passed and result.revisions == () and len(model.asked) == 1
    assert "REVISED_AFTER_REJECTION" not in codes(result.report)


def test_rejected_draft_is_revised_from_exact_evaluation_and_recorded() -> None:
    model = Drafts(MISLABELLED, SQUARE)
    result = formalise(model, REQUEST)
    assert result.report.passed and len(result.revisions) == 1
    assert "case c0: you said true; `x^2 == 49` is false" in model.asked[1]
    assert "REVISED_AFTER_REJECTION" in codes(result.report)
    assert result.revisions[0].count("c0:") == 1  # reported once though two evaluators rejected it


def test_revisions_are_bounded_and_the_rejection_stands() -> None:
    model = Drafts(MISLABELLED, MISLABELLED, MISLABELLED, SQUARE)
    result = formalise(model, REQUEST)
    assert not result.report.passed and len(model.asked) == 3
    assert result.report.rejections[0].code == "AUTOFORMALIZATION_DRIFT_DETECTED"


def test_unusable_revision_keeps_the_gated_draft() -> None:
    result = formalise(Drafts(MISLABELLED, "no", "no", "no"), REQUEST)
    assert not result.report.passed and result.revisions == ()


def test_revised_specification_is_never_approved_in_advance(tmp_path) -> None:
    model = Drafts(MISLABELLED, SQUARE)
    workspace = tmp_path / "w"
    paused = start_run(REQUEST, workspace, RunOptions(), approve=True, provider_factory=lambda *_: model)
    assert paused.verdict == "PAUSED_AWAITING_SPEC_APPROVAL" and "rewrote" in paused.message
    publish(workspace, paused)
    # approving after having seen it goes through, and the audit keeps the history
    done = resume_run(workspace, approve=True, provider_factory=lambda *_: model, max_cycles=0)
    assert done.verdict != "PAUSED_AWAITING_SPEC_APPROVAL"
    from mathfax_agent.storage.state_db import StateDB
    db = StateDB(workspace, read_only=True)
    try:
        assert any(f["code"] == "REVISED_AFTER_REJECTION" for f in db.get("audit")["findings"])
        assert db.get("init_lock")["human_approved"] is True
    finally:
        db.close()


def test_law_that_no_structure_can_satisfy_is_named() -> None:
    op = {"name": "op", "kind": "OPERATION", "sort": "Carrier", "arity": 2}
    spec = {"spec_id": "s", "problem_class": "FINITE_ALGEBRA", "symbols": [op],
            "constraints": [{"axiom_id": "nc", "expr": "op(x, y) != op(y, x)", "forall": ["x", "y"]}],
            "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": False, "assignment": {"table": [[0]]}}
                             for i in range(3)]}
    report = run_gate(MathProblemSpec.model_validate(spec))
    assert "SELF_DEFEATING_QUANTIFIER" in [f.code for f in report.rejections]
    spec["constraints"][0] = {"axiom_id": "nc", "expr": "op(x, y) != op(y, x)", "exists": ["x", "y"]}
    report = run_gate(MathProblemSpec.model_validate(spec))
    assert report.passed and "NO_ACCEPTING_EXAMPLE" in codes(report)


def test_normalise_repairs_format_only() -> None:
    data = normalise({
        "spec_id": "12 no-solution!", "problem_class": "FUNCTIONAL_EQUATION", "root_box": None,
        "symbols": [{"name": "f", "kind": "FUNCTION"}, {"name": "x", "kind": "VARIABLE"},
                    {"name": "y", "kind": "VARIABLE"}],
        "constraints": [{"expr": "f(x) == x && f(x) == y || x == 0", "forall": ["x"]}],
        "assumptions_ledger": [{"human_approved": True}],
    })
    assert data["spec_id"] == "no_solution_" and "root_box" not in data
    assert data["constraints"][0]["expr"] == "f(x) == x  and  f(x) == y  or  x == 0"
    assert [s["name"] for s in data["symbols"]] == ["f", "y"]  # x is bound; y is used free and stays
    assert data["assumptions_ledger"] == [{}]


def test_nothing_well_formed_is_an_error() -> None:
    with pytest.raises(SpecError, match="could not be formalised"):
        formalise(Drafts("a", "b", "c"), REQUEST)


@pytest.mark.parametrize("text", [
    REQUEST, "Find two numbers whose sum is 10 and product is 21.",
    "Which perfect square is a number such that doubling it gives 50?",
])
def test_word_problems_pass_preflight(text) -> None:
    assert preflight(text, False).directive == text


@pytest.mark.parametrize("text", [
    "Write a recipe for sourdough bread", "Cut the butter into cubes and set it aside.",
    "Our product is great and the sum of its parts is bigger.", "Summarise the quarterly numbers for the board.",
])
def test_other_text_is_still_refused(text) -> None:
    with pytest.raises(PreflightRefused):
        preflight(text, False)


def test_a_quantifier_written_inside_an_expression_gets_targeted_repair() -> None:
    """A recorded plain-English quasigroup draft: "exists" in the expression, then as a key beside it."""
    laws = [{"axiom_id": "idem", "expr": "op(x, x) == x", "forall": ["x"]},
            {"axiom_id": "left", "expr": "op(x, y) == op(x, z) -> y == z", "forall": ["x", "y", "z"]}]
    base = {"spec_id": "quasigroup", "problem_class": "FINITE_ALGEBRA", "claim_shape": "EXISTS",
            "symbols": [{"name": "op", "kind": "OPERATION", "sort": "Carrier", "arity": 2}],
            "sanity_cases": [{"case_id": f"c{i}", "expected_satisfies": False,
                              "assignment": {"table": table}}
                             for i, table in enumerate(([[0]], [[0, 1], [1, 0]], [[1, 1], [1, 1]]))]}
    wrong = {**base, "constraints": [*laws, {"axiom_id": "nc", "expr": "exists x, y: op(x, y) != op(y, x)"}]}
    right = {**base, "constraints": [*laws, {"axiom_id": "nc", "expr": "op(x, y) != op(y, x)", "exists": ["x", "y"]}]}
    wrong["sanity_cases"][0] = right["sanity_cases"][0] = {
        "case_id": "c0", "expected_satisfies": False, "assignment": {"table": [[0]]}}
    model = Drafts(wrong, right)
    result = formalise(model, "Construct an idempotent, non-commutative quasigroup.")
    assert result.report.passed, result.report.rejections
    assert 'Quantifiers never go inside "expr"' not in model.asked[0]
    assert 'Quantifiers never go inside "expr"' in model.asked[1]
