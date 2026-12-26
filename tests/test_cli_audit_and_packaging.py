"""CLI behaviour, the sealed/unsealed Trust Wall, tamper detection and a non-editable wheel install."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sysconfig
import venv
from pathlib import Path

import pytest
import specs
from click.testing import CliRunner

from mathfax_agent.cli import main

REPO = Path(__file__).resolve().parents[1]


def cli(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == code, f"{args}: exit {result.exit_code}\n{result.output}"
    return result.output


def run_spec(spec, ws: Path, *extra: str, code: int = 0, budget: str = "1") -> str:
    text = spec if isinstance(spec, str) else json.dumps(spec)
    return cli("run", "--spec", text, "--workspace", str(ws), "--budget-usd", budget, "--provider", "scripted",
               *extra, code=code)


@pytest.fixture(scope="module")
def certified(tmp_path_factory) -> Path:
    ws = tmp_path_factory.mktemp("certified") / "ws"
    run_spec(specs.QUARTIC, ws, "--approve-spec", code=2)
    return ws


def copy_of(ws: Path, tmp_path: Path) -> Path:
    target = tmp_path / "copy"
    shutil.copytree(ws, target)
    return target


def flip_byte(path: Path, offset: int | None = None) -> None:
    data = bytearray(path.read_bytes())
    at = len(data) // 2 if offset is None else offset
    data[at] ^= 0x01
    path.write_bytes(bytes(data))


def test_certified_run_publishes_and_audits(certified) -> None:
    dossier = (certified / "MATH_DOSSIER.md").read_text()
    assert "DEFINITIVE_INFEASIBILITY_CERTIFIED" in dossier and "TIER_1_LEAN_KERNEL" in dossier
    assert "TIER_3" not in dossier and "MATH_DOSSIER_SEAL 0x16" in dossier
    assert "audit clean" in cli("audit", "--workspace", str(certified))
    assert "verdict=DEFINITIVE_INFEASIBILITY_CERTIFIED" in cli("status", "--workspace", str(certified))
    manifest = json.loads((certified / "run_manifest.json").read_text())
    assert manifest["exit_code"] == 2 and f"{float(manifest['settled_usd']):.6f}" in dossier


def test_exploration_spec_is_outside_the_seal(certified, tmp_path) -> None:
    ws = copy_of(certified, tmp_path)
    cli("spec", "--workspace", str(ws))
    path = ws / "EXPLORATION_SPEC.md"
    path.write_text(path.read_text() + "\nAnything at all.\n")
    assert "UNSEALED" in path.read_text() and "audit clean" in cli("audit", "--workspace", str(ws))


def test_probe_is_exact_and_free(certified) -> None:
    before = (certified / "run_manifest.json").read_bytes()
    assert "violates" in cli("probe", "--workspace", str(certified), "--point", '{"x":"1","y":"0"}')
    assert (certified / "run_manifest.json").read_bytes() == before
    cli("probe", "--workspace", str(certified), "--point", "not json", code=1)


def _dossier(ws: Path) -> None:
    flip_byte(ws / "MATH_DOSSIER.md")


def _lean(ws: Path) -> None:
    flip_byte(sorted((ws / "certificates").glob("*.lean"))[0])


def _certificate_json(ws: Path) -> None:
    flip_byte(sorted((ws / "certificates").glob("*.json"))[0])


def _manifest(ws: Path) -> None:
    path = ws / "run_manifest.json"
    path.write_text(path.read_text().replace('"exit_code": 2', '"exit_code": 0'))


def _stray(ws: Path) -> None:
    (ws / "certificates" / "PlantedCert.lean").write_text("theorem planted : False := sorry\n")


def _missing(ws: Path) -> None:
    (ws / "MATH_DOSSIER.md").unlink()


def _sql(statement: str):
    def apply(ws: Path) -> None:
        con = sqlite3.connect(ws / "state.db")
        with con:
            for (name,) in con.execute("select name from sqlite_master where type='trigger'").fetchall():
                con.execute(f"drop trigger {name}")
            assert con.execute(statement).rowcount >= 1
        con.close()

    return apply


@pytest.mark.parametrize("tamper", [
    _dossier, _lean, _certificate_json, _manifest, _stray, _missing,
    _sql("update billing_hash_chain set actual_usd = 0 where actual_usd > 0"),
    _sql("delete from billing_hash_chain where seq_id = (select max(seq_id) from billing_hash_chain)"),
], ids=["dossier", "lean", "certificate", "manifest", "stray", "missing", "billing-column", "billing-truncated"])
def test_any_tamper_fails_closed(certified, tmp_path, tamper) -> None:
    ws = copy_of(certified, tmp_path)
    tamper(ws)
    assert "FATAL_INTEGRITY_HALT" in cli("audit", "--workspace", str(ws), code=6)
    cli("probe", "--workspace", str(ws), "--point", '{"x":"1","y":"0"}', code=6)


def test_missing_workspace_is_never_created(tmp_path) -> None:
    ws = tmp_path / "nothing"
    for command in ("audit", "status", "spec", "resume"):
        cli(command, "--workspace", str(ws), code=1)
    cli("probe", "--workspace", str(ws), "--n", "3", code=1)
    assert not ws.exists()


@pytest.mark.parametrize("directive", ["Write a recipe for sourdough bread", "prove x = x\x00", "   "])
def test_preflight_refusal_costs_nothing_and_creates_nothing(tmp_path, directive) -> None:
    ws = tmp_path / "ws"
    assert "PREFLIGHT_REFUSED" in run_spec(directive, ws, code=5)
    assert not ws.exists()


def test_formalization_drift_is_blocked_before_lock(tmp_path) -> None:
    ws = tmp_path / "ws"
    output = run_spec(specs.NAT_DRIFT, ws, "--approve-spec", code=5)
    assert "autoformalization audit: REJECTED" in output and "spent_usd=0.000000" in output
    manifest = json.loads((ws / "run_manifest.json").read_text())
    assert not manifest["init_lock_seal"] and not manifest["certificates"]
    assert "not sealed" in (ws / "MATH_DOSSIER.md").read_text()
    cli("audit", "--workspace", str(ws))


def test_pause_for_approval_then_resume(tmp_path) -> None:
    ws = tmp_path / "ws"
    output = run_spec(specs.QUARTIC, ws, code=5)
    assert "PAUSED_AWAITING_SPEC_APPROVAL" in output and "Formal statement to approve" in output
    cli("audit", "--workspace", str(ws))
    cli("resume", "--workspace", str(ws), code=5)
    cli("resume", "--workspace", str(ws), "--approve-spec", code=2)
    cli("audit", "--workspace", str(ws))


def test_budget_checkpoint_resumes_without_rebuying(tmp_path) -> None:
    ws = tmp_path / "ws"
    run_spec(specs.QUARTIC, ws, "--approve-spec", code=3, budget="0.006")
    con = sqlite3.connect(ws / "state.db")
    first = con.execute("select entry_hash_blake3 from billing_hash_chain order by seq_id").fetchall()
    con.close()
    cli("audit", "--workspace", str(ws))
    cli("resume", "--workspace", str(ws), "--budget-usd", "1", code=2)
    con = sqlite3.connect(ws / "state.db")
    after = con.execute("select entry_hash_blake3 from billing_hash_chain order by seq_id").fetchall()
    cycles = con.execute("select count(*) from progress_ledger").fetchone()[0]
    rows = [json.loads(r[0]) for r in con.execute("select payload_jcs from billing_hash_chain where actual_usd > 0")]
    paid = [(r["cycle"], r["tier"]) for r in rows if r["kind"] == "SETTLE"]
    con.close()
    assert after[:len(first)] == first and cycles == 3  # recon plus two probe cycles
    assert len(paid) == len(set(paid)), "a completed model call was bought again"
    cli("audit", "--workspace", str(ws))


@pytest.mark.parametrize("value", ["nan", "inf", "-1"])
def test_budget_must_be_finite(tmp_path, value) -> None:
    run_spec(specs.QUARTIC, tmp_path / "ws", code=1, budget=value)
    assert not (tmp_path / "ws").exists()


@pytest.mark.parametrize("args", [[], ["--nope"], ["nope"], ["run"], ["audit"], ["probe", "--workspace", "x"]])
def test_usage_errors_never_look_like_a_verdict(args) -> None:
    cli(*args, code=1)


def test_capabilities_reports_this_host() -> None:
    report = json.loads(cli("capabilities", "--json"))
    assert report["tools"]["lean"].startswith("4.36.0") or "4.36.0" in report["tools"]["lean"]
    assert len(report["engines"]) == 8


def test_non_editable_wheel_install(tmp_path) -> None:
    """Build a wheel, install it into a fresh venv and run it from outside the source tree."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "MATHFAX_CORE_CLI", "MATHFAX_PRICING_FILE", "VIRTUAL_ENV")}
    home = Path(os.environ.get("MATHFAX_WHEEL_VENV") or tmp_path / "venv")
    venv.create(home, with_pip=True, clear=True)
    python = home / "bin" / "python"

    def pip(*args: str) -> None:
        subprocess.run([python, "-m", "pip", *args], check=True, env=env, capture_output=True, timeout=900)

    pip("wheel", str(REPO), "--no-deps", "-q", "-w", str(tmp_path / "dist"))
    wheel = next((tmp_path / "dist").glob("mathfax_agent-*.whl"))
    assert not wheel.name.endswith("none-any.whl")
    pip("install", "--no-deps", "-q", str(wheel))
    site = subprocess.run([python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"], env=env,
                          check=True, capture_output=True, text=True).stdout.strip()
    # third-party dependencies come from the test interpreter; mathfax itself only from the wheel
    Path(site, "zz_test_deps.pth").write_text(sysconfig.get_paths()["purelib"] + "\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    env.pop("CARGO_TARGET_DIR", None)
    env["PATH"] = f"{home / 'bin'}{os.pathsep}{env['PATH']}"

    def installed(*args: str, code: int = 0) -> str:
        done = subprocess.run([str(home / "bin" / "mathfax"), *args], cwd=outside, env=env, capture_output=True,
                              text=True, timeout=600)
        assert done.returncode == code, done.stdout + done.stderr
        return done.stdout

    script = ("import mathfax_agent, mathfax_agent.sandbox.rust_worker as r\n"
              "from mathfax_agent.control.deepseek_provider import load_pricing\n"
              "print(mathfax_agent.__file__, r.find_binary(), sorted(load_pricing().roles), sep='\\n')")
    where = subprocess.run([python, "-c", script], cwd=outside, env=env, check=True, capture_output=True,
                           text=True).stdout.splitlines()
    assert where[0].startswith(site) and where[1].startswith(site) and where[2] == "['fast', 'reasoning']"
    packaged = Path(where[0]).parent / "static"
    shipped = {p.relative_to(packaged) for p in packaged.rglob("*") if p.is_file()}
    source = REPO / "mathfax_agent" / "static"
    assert shipped == {p.relative_to(source) for p in source.rglob("*") if p.is_file()}
    assert "--projects-dir" in installed("serve", "--help")
    assert json.loads(installed("capabilities", "--json"))["tools"]["rust_core"].startswith(site)
    installed("run", "--spec", json.dumps(specs.QUARTIC), "--workspace", "ws", "--budget-usd", "1",
              "--provider", "scripted", "--approve-spec", code=2)
    assert "audit clean" in installed("audit", "--workspace", "ws")
