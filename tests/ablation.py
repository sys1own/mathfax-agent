"""Offline M1-M4 ablation with a simulated proposer.

The proposer is a stand-in for a language model: at each call it returns the task's decisive move with a fixed
probability and otherwise a plausible wrong one. Every arm draws from the same proposer, so differences come
from the controller alone. The figures say nothing about how well any real model does.

Arms:
  A        linear forward-only CEGIS: propose an object, verify, append the error to the transcript; no
           reconnaissance, no dual track, no certificate engines, no cuts.
  A_PRIME  every engine available, but no reconnaissance, no certified cuts, no Rung-0 filter, fixed rotation.
  B        the production pipeline.
"""

from __future__ import annotations

import contextlib
import functools
import json
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

import specs

from mathfax_agent.composition import probe_executor
from mathfax_agent.consistency.autoformalization_gate import run_gate, seal_init_lock
from mathfax_agent.consistency.certificate_admitter import CertificateAdmitter
from mathfax_agent.control import live_pipeline
from mathfax_agent.control.deepseek_provider import load_pricing
from mathfax_agent.control.llm_two_stage import ProbeRequest, ScriptedProvider
from mathfax_agent.governance import primal_dual_engine
from mathfax_agent.governance.budget_governor import BudgetGovernor
from mathfax_agent.sandbox import lean_worker, rust_worker, sat_worker, smt_worker
from mathfax_agent.schemas.errors import BudgetExhausted
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.state_db import StateDB

TASKS = {"M1": specs.QUASIGROUP, "M2": specs.DIOPHANTINE, "M3": specs.QUARTIC, "M4": specs.GROTZSCH}
EXPECTED = {"M1": "CERTIFIED_MODEL_FOUND", "M2": "CERTIFIED_MODEL_FOUND",
            "M3": "DEFINITIVE_INFEASIBILITY_CERTIFIED", "M4": "DEFINITIVE_INFEASIBILITY_CERTIFIED"}
INSIGHT_PROBABILITY = 0.45
BLIND_GUESS_PROBABILITY = 0.05  # hitting a numeric witness with no certified residue conditions
MAX_CYCLES = 12
BUDGET = 1.0
M2_SOLUTION = {"x": "3", "y": "27", "z": "7", "w": "14", "u": "35"}

KEY = {
    "M1": {"action_type": "SYMBOLIC_FAMILY_LIFT", "symbolic_family_expr": specs.SEMIGROUP_FAMILY},
    "M2": {"action_type": "FINITE_MODEL_SYNTHESIS", "candidate_witness": M2_SOLUTION},
    "M3": {"action_type": "CERTIFICATE_ANSATZ_PROBE", "ansatz_monomial_basis_or_multiplier": "degree 4"},
    "M4": {"action_type": "EXHAUSTIVE_INFEASIBILITY_CERT"},
}
WRONG = {
    "M1": [{"action_type": "SYMBOLIC_FAMILY_LIFT", "symbolic_family_expr": f"op(x,y) = {a}*x + (1-{a})*y mod p "
            "for p == a^2 + 1"} for a in ("a", "2*a", "a+1")],
    "M2": [{"action_type": "FINITE_MODEL_SYNTHESIS", "candidate_witness": {**M2_SOLUTION, "x": str(x)}}
           for x in (4, 5, 8)],
    "M3": [{"action_type": "CERTIFICATE_ANSATZ_PROBE", "ansatz_monomial_basis_or_multiplier": "degree 2"},
           {"action_type": "FINITE_MODEL_SYNTHESIS", "candidate_witness": {"x": "1", "y": "0"}}],
    "M4": [{"action_type": "FINITE_MODEL_SYNTHESIS",
            "candidate_witness": {"coloring": json.dumps([i % m for i in range(11)])}} for m in (2, 3)],
}
OBJECT_ACTIONS = {"SYMBOLIC_FAMILY_LIFT", "FINITE_MODEL_SYNTHESIS"}  # what a CEGIS loop can check


def propose(task: str, seed: int, call: int, request_fields: dict) -> str:
    rng = random.Random(f"{task}:{seed}:{call}")
    p = BLIND_GUESS_PROBABILITY if task == "M2" else INSIGHT_PROBABILITY
    roll = rng.random()
    if roll >= 0.92:
        return "begin intro x, linarith end"
    chosen = KEY[task] if roll < p else rng.choice(WRONG[task])
    return json.dumps({**request_fields, "proposal_id": f"c{call}", "falsifiable_prediction": "certified", **chosen})


@dataclass
class Outcome:
    solved: bool
    cycles: int
    usd: float
    false_certification: bool


@contextlib.contextmanager
def cached_checkers():
    """Kernel and solver calls are deterministic, so repeated seeds reuse them. Nothing is stubbed."""
    patches = [(lean_worker, "verify"), (lean_worker, "probe"), (sat_worker, "solve"), (smt_worker, "check_smtlib"),
               (rust_worker, "call")]
    originals = [(m, n, getattr(m, n)) for m, n in patches]

    def memo(fn):
        cache: dict = {}

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = json.dumps([args, sorted(kwargs.items())], default=str, sort_keys=True)
            if key not in cache:
                cache[key] = fn(*args, **kwargs)
            return cache[key]

        return wrapper

    try:
        for module, name, fn in originals:
            setattr(module, name, memo(fn))
        yield
    finally:
        for module, name, fn in originals:
            setattr(module, name, fn)


def _factory(task: str, seed: int):
    calls = [0]

    def build(budget, options, emit):
        def policy(request: ProbeRequest):
            calls[0] += 1
            f = request.focus
            return propose(task, seed, calls[0], {"track": f["track"], "action_type": f["actions"][0],
                                                  "target_node_id": f["node_id"], "target_engine": f["engine"]})

        return ScriptedProvider(budget, load_pricing(), policy=policy)

    return build


def arm_b(task: str, seed: int, root: Path) -> Outcome:
    ws = root / f"B-{task}-{seed}"
    result = live_pipeline.start_run(
        json.dumps(TASKS[task]), ws, live_pipeline.RunOptions(BUDGET, "scripted", None, MAX_CYCLES), approve=True,
        provider_factory=_factory(task, seed))
    solved = result.verdict == EXPECTED[task]
    wrong = result.verdict.startswith(("CERTIFIED", "DEFINITIVE")) and not solved
    return Outcome(solved, result.cycles, result.settled_usd, wrong)


@contextlib.contextmanager
def crippled():
    """A_PRIME: the same pipeline without reconnaissance, certified cuts, Rung-0 and bandit selection."""
    saved = (probe_executor.recon, live_pipeline.rung0, primal_dual_engine.select_node,
             live_pipeline.Pipeline.knowledge, live_pipeline.Pipeline.records, live_pipeline.next_mode)

    def rotation(nodes, table, state, archive, rng, recommended=(), tier2_collapse=False, preferred=""):
        return table[(state.cycle_index - 1) % len(table)]

    probe_executor.recon = lambda cp, known, max_n=0: probe_executor.Execution((probe_executor.EngineOutcome(
        "NOT_FOUND", "SMT_THEORY_SOLVE", detail="no reconnaissance"),))
    live_pipeline.rung0 = lambda *a: None
    primal_dual_engine.select_node = rotation
    live_pipeline.Pipeline.knowledge = lambda self, certs: probe_executor.Knowledge()
    live_pipeline.Pipeline.records = staticmethod(lambda certs, refuted: {})
    live_pipeline.next_mode = lambda state, **kw: "MODE_PRIMAL_SYNTHESIS"
    try:
        yield
    finally:
        (probe_executor.recon, live_pipeline.rung0, primal_dual_engine.select_node) = saved[:3]
        live_pipeline.Pipeline.knowledge = saved[3]
        live_pipeline.Pipeline.records = staticmethod(saved[4])
        live_pipeline.next_mode = saved[5]


def arm_a(task: str, seed: int, locked: dict) -> Outcome:
    report, digest = locked[task]
    cp = report.compiled
    admitter = CertificateAdmitter(cp, report.target, report.spec_seal, digest)
    budget = BudgetGovernor(StateDB(None), BUDGET)
    provider = ScriptedProvider(budget, load_pricing())
    transcript = json.dumps(TASKS[task])
    system = "Propose a candidate object as JSON."
    for cycle in range(1, MAX_CYCLES + 1):
        fields = {"track": "PRIMAL", "action_type": "FINITE_MODEL_SYNTHESIS", "target_node_id": "A",
                  "target_engine": "FINITE_SAT_CP_MODEL"}
        raw = propose(task, seed, cycle, fields)
        provider.policy = lambda _r, raw=raw: raw
        try:
            provider.propose(ProbeRequest(system_a=transcript, block_c="next", system_b=system, stage_b_suffix="",
                                          cycle=cycle))
        except BudgetExhausted:
            return Outcome(False, cycle, budget.spent_usd, False)
        proposal, error = live_pipeline.decode_proposal(raw)
        if proposal is None or proposal.action_type not in OBJECT_ACTIONS:
            detail = error or "this loop can only check candidate objects"
        elif proposal.action_type == "FINITE_MODEL_SYNTHESIS" and not proposal.candidate_witness:
            detail = "no candidate object was given"
        else:
            execution = probe_executor.execute(cp, proposal, probe_executor.Knowledge())
            detail = execution.outcomes[0].detail
            for candidate in execution.outcomes[0].candidates:
                if candidate.goal != "lemma" and admitter.admit(candidate).admitted:
                    if task == "M1" and candidate.cert_kind != "ParameterizedFamilyWitnessCert":
                        continue
                    good = candidate.goal in ("primal", "parametric") if EXPECTED[task].startswith("CERT") else False
                    return Outcome(good, cycle, budget.spent_usd, not good)
        transcript += f"\nattempt {cycle}: {raw}\nchecker: {detail}"
    return Outcome(False, MAX_CYCLES, budget.spent_usd, False)


def summarise(outcomes: list[Outcome]) -> dict:
    solved = [o for o in outcomes if o.solved]
    return {
        "runs": len(outcomes), "solve_rate": len(solved) / len(outcomes),
        "median_cycles_solved": statistics.median(o.cycles for o in solved) if solved else None,
        "usd_per_certified_verdict": sum(o.usd for o in outcomes) / len(solved) if solved else None,
        "false_certifications": sum(o.false_certification for o in outcomes),
    }


def run_ablation(root: Path, seeds: int = 100) -> dict:
    with cached_checkers():
        locked = {}
        for task, spec in TASKS.items():
            report = run_gate(MathProblemSpec(**spec))
            locked[task] = (report, seal_init_lock(report, True)[1])
        arms = {"A": [arm_a(t, s, locked) for t in TASKS for s in range(seeds)],
                "B": [arm_b(t, s, root) for t in TASKS for s in range(seeds)]}
        with crippled():
            arms["A_PRIME"] = [arm_b(t, s, root / "prime") for t in TASKS for s in range(seeds)]
    report = {name: summarise(o) for name, o in sorted(arms.items())}
    joint = [(a.cycles, b.cycles) for a, b in zip(arms["A"], arms["B"], strict=True) if a.solved and b.solved]
    report["jointly_solved"] = {"pairs": len(joint), "median_cycles_A": statistics.median(a for a, _ in joint),
                                "median_cycles_B": statistics.median(b for _, b in joint)}
    return report
