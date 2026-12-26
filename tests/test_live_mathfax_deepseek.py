"""Bounded live matrix L0-L5 against the real DeepSeek API. Spends money: `pytest -m live`.

Every run has its own hard cap; the caps add up to less than the 2.50 USD ceiling. Set
MATHFAX_LIVE_REPORT=path.json to record what was observed.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest
import specs
from click.testing import CliRunner

from mathfax_agent.cli import main
from mathfax_agent.composition.engines import integer
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.frozen_core.mathir_compiler import compile_problem
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.state_db import StateDB

pytestmark = [pytest.mark.live,
              pytest.mark.skipif(not os.environ.get("DEEPSEEK_API_KEY"), reason="DEEPSEEK_API_KEY is not set")]

CEILING_USD = 2.50
CAPS = {"l0": 0.01, "l1": 0.60, "l2": 0.60, "l3": 0.50, "l4": 0.50, "l5_checkpoint": 0.05, "l5_resumed": 0.20,
        "l5_pause": 0.06, "l5_text": 0.02}
assert sum(CAPS.values()) - CAPS["l5_checkpoint"] <= CEILING_USD  # the resumed cap includes the checkpoint spend
OBSERVED: dict[str, dict] = {}
SUM_OF_THREE_CUBES = {
    "spec_id": "three_cubes_114", "problem_class": "INTEGER_SYSTEM",
    "directive_text": "Find integers with x^3 + y^3 + z^3 = 114, or show that none exist.",
    "symbols": [{"name": "x"}, {"name": "y"}, {"name": "z"}],
    "constraints": [{"axiom_id": "cubes", "expr": "x^3 + y^3 + z^3 == 114"}],
    "sanity_cases": [{"case_id": name, "expected_satisfies": False, "assignment": dict(zip("xyz", v, strict=True))}
                     for name, v in (("zeros", (0, 0, 0)), ("ones", (1, 1, 1)), ("small", (4, 3, 2)))],
}


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    base = Path(os.environ.get("MATHFAX_LIVE_DIR") or tmp_path_factory.mktemp("live"))
    base.mkdir(parents=True, exist_ok=True)
    yield base
    report = os.environ.get("MATHFAX_LIVE_REPORT")
    if report:
        total = sum(v.get("usd", 0.0) for v in OBSERVED.values())
        Path(report).write_text(json.dumps({"runs": OBSERVED, "total_settled_usd": total}, indent=2) + "\n")


def cli(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(main, list(args))
    return result.exit_code, result.output


def run_live(spec, ws: Path, cap: float, *extra: str) -> tuple[int, str]:
    text = spec if isinstance(spec, str) else json.dumps(spec)
    return cli("run", "--spec", text, "--workspace", str(ws), "--budget-usd", str(cap), "--provider", "deepseek",
               *extra)


def ledger(ws: Path) -> list[dict]:
    """Settled model calls, as recorded in the hash chain."""
    con = sqlite3.connect(f"file:{ws / 'state.db'}?mode=ro", uri=True)
    rows = [json.loads(r[0]) for r in con.execute("select payload_jcs from billing_hash_chain order by seq_id")]
    con.close()
    return [r for r in rows if r.get("settled")]


def observe(name: str, ws: Path, exit_code: int) -> dict:
    manifest = json.loads((ws / "run_manifest.json").read_text())
    calls = [r["usage"] for r in ledger(ws) if r.get("usage")]
    prompt = sum(c["prompt_tokens"] for c in calls)
    cached = sum(c["cached_tokens"] for c in calls)
    db = StateDB(ws, read_only=True)
    certs = RunStore(db).certificates()
    usd = db.billing_total_usd()
    db.close()
    OBSERVED[name] = {"verdict": manifest["verdict"], "reason": manifest["reason_code"], "exit": exit_code,
                      "cycles": manifest["cycles"], "calls": len(calls), "prompt_tokens": prompt,
                      "cached_tokens": cached, "cache_hit_ratio": round(cached / prompt, 4) if prompt else None,
                      "usd": usd, "tiers": sorted({f"{c.cert_kind}:{c.trust_tier.value}" for c in certs})}
    assert f"{usd:.6f}" in (ws / "MATH_DOSSIER.md").read_text()
    code, output = cli("audit", "--workspace", str(ws))
    assert code == 0, output
    return OBSERVED[name]


def certificates(ws: Path) -> list:
    db = StateDB(ws, read_only=True)
    certs = RunStore(db).certificates()
    db.close()
    return certs


def cuts(ws: Path) -> int:
    con = sqlite3.connect(f"file:{ws / 'state.db'}?mode=ro", uri=True)
    count = con.execute("select count(*) from cross_track_cuts").fetchone()[0]
    con.close()
    return count


def test_l0a_preflight_refusals_are_free(root) -> None:
    for i, directive in enumerate(("Write a recipe for sourdough bread", "prove x = x\x00")):
        ws = root / f"l0a-{i}"
        code, output = run_live(directive, ws, CAPS["l0"])
        assert code == 5 and "PREFLIGHT_REFUSED" in output and not ws.exists()


def test_l0b_formalization_drift_is_blocked_before_any_spend(root) -> None:
    ws = root / "l0b"
    code, output = run_live(specs.NAT_DRIFT, ws, CAPS["l0"], "--approve-spec")
    seen = observe("L0b", ws, code)
    assert code == 5 and seen["reason"] == "AUTOFORMALIZATION_REJECTED" and seen["usd"] == 0 and seen["calls"] == 0


@pytest.fixture(scope="module")
def l1(root) -> Path:
    ws = root / "l1"
    code, output = run_live(specs.QUASIGROUP, ws, CAPS["l1"], "--approve-spec")
    observe("L1", ws, code)
    return ws


def test_l1_family_lifting(l1) -> None:
    seen = OBSERVED["L1"]
    assert (seen["exit"], seen["verdict"]) == (0, "CERTIFIED_MODEL_FOUND"), seen
    certs = certificates(l1)
    excluded = {c.evidence["predicate"]["order"] for c in certs
                if c.evidence.get("predicate", {}).get("kind") == "order_excluded"}
    orders = {len(c.witness["table"]) for c in certs if c.cert_kind == "FiniteStructureWitnessCert"}
    assert {2, 3} <= excluded and {4, 7} <= orders
    family = [c for c in certs if c.cert_kind == "ParameterizedFamilyWitnessCert"]
    assert family and family[0].trust_tier.value == "TIER_1_LEAN_KERNEL"
    seen["family"] = family[0].witness["formula"]
    assert seen["calls"] >= 2 and 0 < seen["usd"] <= CAPS["l1"]


def test_l2_modular_cuts_then_witness(root) -> None:
    ws = root / "l2"
    code, _ = run_live(specs.DIOPHANTINE, ws, CAPS["l2"], "--approve-spec")
    seen = observe("L2", ws, code)
    assert (code, seen["verdict"]) == (0, "CERTIFIED_MODEL_FOUND"), seen
    certs = certificates(ws)
    lemmas = [c for c in certs if c.cert_kind == "PartialObstructionLemma"]
    witness = next(c.witness for c in certs if c.cert_kind == "ExactAlgebraicWitnessCert")
    assert witness["assignment"] == {"x": "3", "y": "27", "z": "7", "w": "14", "u": "35"}, witness
    cp = compile_problem(MathProblemSpec(**specs.DIOPHANTINE))
    facts = [integer.Fact(p["var"], int(p["p"]), bool(p["zero"])) for c in lemmas
             if (p := c.evidence.get("predicate", {})).get("kind") == "residue"]
    before = integer.ordered_size(cp, integer.search_space(cp, []))
    after = integer.ordered_size(cp, integer.search_space(cp, facts))
    seen.update(lemmas=len(lemmas), cuts=cuts(ws), search_before=before, search_after=after)
    assert cuts(ws) >= 1 and before >= 1000 * after


def test_l3_sos_infeasibility(root) -> None:
    ws = root / "l3"
    code, _ = run_live(specs.QUARTIC, ws, CAPS["l3"], "--approve-spec")
    seen = observe("L3", ws, code)
    assert (code, seen["verdict"]) == (2, "DEFINITIVE_INFEASIBILITY_CERTIFIED"), seen
    assert "PositivstellensatzSosCert:TIER_1_LEAN_KERNEL" in seen["tiers"]


def test_l4_grotzsch_not_three_colorable(root) -> None:
    ws = root / "l4"
    code, _ = run_live(specs.GROTZSCH, ws, CAPS["l4"], "--approve-spec")
    seen = observe("L4", ws, code)
    assert (code, seen["verdict"]) == (2, "DEFINITIVE_INFEASIBILITY_CERTIFIED"), seen
    lrat = [c for c in certificates(ws) if c.cert_kind == "LratUnsatCert"]
    assert lrat and lrat[0].trust_tier.value in ("TIER_1_LEAN_KERNEL", "TIER_2_INDEPENDENT_PROOF_CHECKER")


def test_l5_budget_checkpoint_resume_and_cache_telemetry(root) -> None:
    ws = root / "l5-open"
    code, output = run_live(SUM_OF_THREE_CUBES, ws, CAPS["l5_checkpoint"], "--approve-spec", "--max-cycles", "8")
    first = ledger(ws)
    OBSERVED["L5_checkpoint"] = {"exit": code, "calls_before_resume": len(first)}
    assert code == 3, output
    code, output = cli("resume", "--workspace", str(ws), "--budget-usd", str(CAPS["l5_resumed"]))
    seen = observe("L5_resumed", ws, code)
    assert code in (3, 4, 5), output  # nobody knows an answer, so nothing may be certified
    rows = ledger(ws)
    assert rows[:len(first)] == first
    # a call cut off at its token limit is billed and discarded, so buying that step again is not a repeat
    bought = [(r["cycle"], r["usage"]["stage"]) for r in rows
              if r.get("usage") and r.get("finish_reason") != "length"]
    assert len(bought) == len(set(bought)), "a completed call was bought again"
    calls = [r for r in rows if r.get("usage")]
    later: list[dict] = []
    for tier in sorted({r["tier"] for r in calls}):
        usages = [r["usage"] for r in calls if r["tier"] == tier]
        later += usages[1:]  # the first call of each model is necessarily cold
        seen[f"cache_hit_ratio_{tier}"] = round(sum(u["cached_tokens"] for u in usages)
                                                / sum(u["prompt_tokens"] for u in usages), 4)
    steady = [r["usage"] for tier in sorted({r["tier"] for r in calls})
              for r in [c for c in calls if c["tier"] == tier][2:]]
    for name, group in (("warm_cache_hit_ratio", later), ("third_call_on_cache_hit_ratio", steady)):
        total = sum(u["prompt_tokens"] for u in group)
        seen[name] = round(sum(u["cached_tokens"] for u in group) / total, 4) if total else None
    assert seen["cached_tokens"] > 0


def test_l5_pause_then_approve(root) -> None:
    ws = root / "l5-pause"
    code, output = run_live(specs.GROTZSCH, ws, CAPS["l5_pause"])
    assert code == 5 and "PAUSED_AWAITING_SPEC_APPROVAL" in output and not ledger(ws)
    code, output = cli("resume", "--workspace", str(ws), "--approve-spec")
    seen = observe("L5_pause_resume", ws, code)
    assert code == 2, output
    assert seen["usd"] <= CAPS["l5_pause"]


def test_l5_live_autoformalization_pauses_for_approval(root) -> None:
    ws = root / "l5-text"
    text = "Decide whether there is a real number x with x^2 + 1 = 0."
    code, output = run_live(text, ws, CAPS["l5_text"])
    assert code == 5 and "Formal statement to approve" in output, output
    seen = observe("L5_autoformalize", ws, code)
    assert seen["calls"] >= 1 and seen["reason"] == "PAUSED_AWAITING_SPEC_APPROVAL", output


def test_l5_probe_spec_and_tamper(l1, root) -> None:
    before = len(ledger(l1))
    assert cli("spec", "--workspace", str(l1))[0] == 0
    code, output = cli("probe", "--workspace", str(l1), "--n", "3")
    assert code == 0, output
    assert cli("audit", "--workspace", str(l1))[0] == 0 and len(ledger(l1)) == before
    copy = root / "l5-tamper"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(l1, copy)
    dossier = copy / "MATH_DOSSIER.md"
    data = bytearray(dossier.read_bytes())
    data[len(data) // 2] ^= 0x01
    dossier.write_bytes(bytes(data))
    assert cli("audit", "--workspace", str(copy))[0] == 6
    assert cli("probe", "--workspace", str(copy), "--n", "3")[0] == 6


def test_total_spend_is_under_the_ceiling() -> None:
    total = sum(v.get("usd", 0.0) for v in OBSERVED.values())
    assert total <= CEILING_USD, total
