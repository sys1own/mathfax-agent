"""Live benchmark of plain-English formalization. Calls the model and costs money, so pytest does not collect it.

    python tests/formalization_bench.py dev|holdout [--reps 3] [--only name,name] [--out rows.json]

Each request has a hand-written reference specification. Outcomes: ok (accepted by the gate and equivalent to the
reference), WRONG_PASS (accepted but different), false_reject (equivalent but rejected), true_reject (different
and rejected), no_spec (no usable specification). Preflight is not exercised. Tune on `dev` only; `holdout` is for
measuring, and once its failures have been read for tuning it needs replacing.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from formalization_judge import equivalent

from mathfax_agent.control.deepseek_provider import LazyDeepSeek
from mathfax_agent.control.formalizer import formalise
from mathfax_agent.governance.budget_governor import BudgetGovernor
from mathfax_agent.schemas.errors import MathfaxError
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.state_db import StateDB

CAP_USD = 0.10  # per request

DUMMY = [{"case_id": f"d{i}", "expected_satisfies": False, "assignment": {}} for i in range(3)]


def spec(cls, symbols=(), constraints=(), **extra):
    return {"spec_id": "ref", "problem_class": cls, "symbols": list(symbols),
            "constraints": [{"axiom_id": f"c{i}", **c} for i, c in enumerate(constraints)],
            "sanity_cases": DUMMY, **extra}


OP = {"name": "op", "kind": "OPERATION", "sort": "Carrier", "arity": 2}


def q(expr, names="x y", kind="forall"):
    return {"expr": expr, kind: names.split()}


def ints(*names, **bounds):
    return [{"name": n, "sort": "Int", **bounds} for n in names]


def reals(*names):
    return [{"name": n, "sort": "Real"} for n in names]


def c(*exprs):
    return [{"expr": e} for e in exprs]


NONCOMM = q("op(x, y) != op(y, x)", "x y", "exists")
FUNC = {"name": "f", "kind": "FUNCTION", "sort": "Int", "arity": 1}

DEV = {
    "quasigroup": ("Find a finite set with a binary operation such that x*x = x and (x*y)*x = y for all x and y, "
                   "but the operation is not commutative.",
                   spec("FINITE_ALGEBRA", [OP], [q("op(x, x) == x", "x"), q("op(op(x, y), x) == y"), NONCOMM])),
    "idem_comm": ("Is there a finite magma that is idempotent and commutative but not associative?",
                  spec("FINITE_ALGEBRA", [OP], [q("op(x, x) == x", "x"), q("op(x, y) == op(y, x)"),
                                                q("op(op(x, y), z) != op(x, op(y, z))", "x y z", "exists")])),
    "semigroup": ("Find a semigroup that is not commutative.",
                  spec("FINITE_ALGEBRA", [OP], [q("op(op(x, y), z) == op(x, op(y, z))", "x y z"), NONCOMM])),
    "two_laws": ("Find a finite algebra with a binary operation satisfying (x*y)*y = x and y*(y*x) = x for all x "
                 "and y, that is not commutative.",
                 spec("FINITE_ALGEBRA", [OP], [q("op(op(x, y), y) == x"), q("op(y, op(y, x)) == x"), NONCOMM])),
    "pythagoras": ("Find positive integers x, y and z with x^2 + y^2 = z^2 and x < y, all at most 100.",
                   spec("INTEGER_SYSTEM", ints("x", "y", "z", lower="1", upper="100"),
                        c("x^2 + y^2 == z^2", "x < y"))),
    "pell_none": ("Show that there are no integers x and y with x^2 - 3 y^2 = 2.",
                  spec("INTEGER_SYSTEM", ints("x", "y"), c("x^2 - 3*y^2 == 2"))),
    "linear_int": ("Find integers x and y such that 6x + 15y = 10, or prove that none exist.",
                   spec("INTEGER_SYSTEM", ints("x", "y"), c("6*x + 15*y == 10"))),
    "quartic": ("Decide whether there exist real numbers x and y with x^4 + y^4 - 1 = 0 and x^2 y^2 - 3/4 >= 0.",
                spec("REAL_SEMIALGEBRAIC", reals("x", "y"), c("x^4 + y^4 - 1 == 0", "x^2*y^2 - 3/4 >= 0"))),
    "disc_line": ("Prove that no real numbers x and y satisfy both x^2 + y^2 <= 1 and x + y >= 2.",
                  spec("REAL_SEMIALGEBRAIC", reals("x", "y"), c("x^2 + y^2 <= 1", "x + y >= 2"))),
    "sum_product": ("Find real numbers a and b with a + b = 3 and a*b >= 2.",
                    spec("REAL_SEMIALGEBRAIC", reals("a", "b"), c("a + b == 3", "a*b >= 2"))),
    "ideal": ("Show that the equations x + y = 1, x*y = 1 and x = y have no common solution.",
              spec("POLYNOMIAL_IDEAL", reals("x", "y"), c("x + y == 1", "x*y == 1", "x == y"))),
    "k4": ("Is the complete graph on 4 vertices 3-colorable?",
           spec("HYPERGRAPH_COLORING", structure={"vertices": 4, "colors": 3,
                "hyperedges": [[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]]})),
    "c5": ("Can the cycle on vertices 0,1,2,3,4 (edges between consecutive vertices and between 4 and 0) be coloured "
           "with 2 colours so that adjacent vertices differ?",
           spec("HYPERGRAPH_COLORING", structure={"vertices": 5, "colors": 2,
                "hyperedges": [[0, 1], [1, 2], [2, 3], [3, 4], [4, 0]]})),
    "cauchy": ("Find a function f from the integers to the integers with f(x + y) = f(x) + f(y) for all x and y, "
               "and f(1) = 3.",
               spec("FUNCTIONAL_EQUATION", [FUNC], [q("f(x + y) == f(x) + f(y)"), {"expr": "f(1) == 3"}])),
    "cubic_root": ("Locate a root of x^3 - 2x - 5 = 0 in the interval from 2 to 3.",
                   spec("REAL_ROOT", reals("x"), c("x^3 - 2*x - 5 == 0"), root_box=[["2", "3"]])),
}

HOLDOUT = {
    "h_xyx": ("Find a finite binary operation satisfying x*(y*x) = y for all x and y that is not associative.",
              spec("FINITE_ALGEBRA", [OP], [q("op(x, op(y, x)) == y"),
                                            q("op(op(x, y), z) != op(x, op(y, z))", "x y z", "exists")])),
    "h_left": ("Is there a finite structure with one binary operation where x*x = x and x*(x*y) = y for all x and y, "
               "and some pair of elements does not commute?",
               spec("FINITE_ALGEBRA", [OP], [q("op(x, x) == x", "x"), q("op(x, op(x, y)) == y"), NONCOMM])),
    "h_identity": ("Find a finite magma with an identity element e (so e*x = x and x*e = x for all x) that is "
                   "commutative but not associative.",
                   spec("FINITE_ALGEBRA", [OP, {"name": "e", "sort": "Carrier"}],
                        [q("op(e, x) == x", "x"), q("op(x, e) == x", "x"), q("op(x, y) == op(y, x)"),
                         q("op(op(x, y), z) != op(x, op(y, z))", "x y z", "exists")])),
    "h_fermat": ("Are there positive integers a, b and c, each at most 50, with a^3 + b^3 = c^3?",
                 spec("INTEGER_SYSTEM", ints("a", "b", "c", lower="1", upper="50"), c("a^3 + b^3 == c^3"))),
    "h_seven": ("Find integers m and n with 7 m^2 + 2 = n^2, or show that there are none.",
                spec("INTEGER_SYSTEM", ints("m", "n"), c("7*m^2 + 2 == n^2"))),
    "h_circle": ("Are there real numbers u and v such that u^2 + v^2 = 1 and u*v = 2?",
                 spec("REAL_SEMIALGEBRAIC", reals("u", "v"), c("u^2 + v^2 == 1", "u*v == 2"))),
    "h_nonneg": ("Show that x^2 + y^2 + 1 = 0 has no real solutions.",
                 spec("REAL_SEMIALGEBRAIC", reals("x", "y"), c("x^2 + y^2 + 1 == 0"))),
    "h_ordered": ("Find real numbers x, y, z with x + y + z = 6, x*y*z = 6 and x <= y <= z.",
                  spec("REAL_SEMIALGEBRAIC", reals("x", "y", "z"),
                       c("x + y + z == 6", "x*y*z == 6", "x <= y", "y <= z"))),
    "h_triangle": ("Can the triangle with vertices 0, 1 and 2 be coloured with two colours so that no edge is "
                   "monochromatic?",
                   spec("HYPERGRAPH_COLORING", structure={"vertices": 3, "colors": 2,
                        "hyperedges": [[0, 1], [1, 2], [0, 2]]})),
    "h_shift": ("Find a function f on the integers satisfying f(f(x)) = x + 2 for every integer x.",
                spec("FUNCTIONAL_EQUATION", [FUNC], [q("f(f(x)) == x + 2", "x")])),
    "h_distinct": ("Find two distinct positive integers p and q with p*q = p + q + 11.",
                   spec("INTEGER_SYSTEM", ints("p", "q", lower="1"), c("p*q == p + q + 11", "p != q"))),
    "h_bounded": ("Find integers x and y between -20 and 20 with x^2 + y^2 = 3.",
                  spec("INTEGER_SYSTEM", ints("x", "y", lower="-20", upper="20"), c("x^2 + y^2 == 3"))),
}


def one(name: str, directive: str, reference: dict, rep: int) -> dict:
    ref = MathProblemSpec.model_validate(reference)
    with tempfile.TemporaryDirectory() as tmp:
        db = StateDB(tmp)
        row: dict = {"name": name, "rep": rep}
        start = time.monotonic()
        try:
            result = formalise(LazyDeepSeek(BudgetGovernor(db, CAP_USD), None), directive)
            same, why = equivalent(result.report.spec, ref)
            accepted = ("ok" if same else "WRONG_PASS") if result.report.passed else None
            row["outcome"] = accepted or ("false_reject" if same else "true_reject")
            row["why"] = why or "; ".join(f.code for f in result.report.rejections)
            row["revised"] = bool(result.revisions)
            row["spec"] = result.report.spec.model_dump(mode="json")
        except MathfaxError as exc:
            row.update(outcome="no_spec", why=str(exc)[:300])
        row.update(seconds=round(time.monotonic() - start, 1), usd=db.billing_total_usd())
        return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("which", choices=("dev", "holdout"))
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--only", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    requests = DEV if args.which == "dev" else HOLDOUT
    names = args.only.split(",") if args.only else list(requests)
    jobs = [(name, *requests[name], rep) for name in names for rep in range(args.reps)]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda job: one(*job), jobs))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=1)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
    print(args.which, len(rows), "runs", counts, f"revised {sum(r.get('revised', False) for r in rows)}",
          f"usd {sum(r['usd'] for r in rows):.4f}")
    for row in rows:
        if row["outcome"] != "ok":
            print(f"  {row['name']}#{row['rep']} {row['outcome']}: {row['why'][:160]}")


if __name__ == "__main__":
    sys.exit(main())
