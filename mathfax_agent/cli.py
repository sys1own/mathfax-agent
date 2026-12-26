"""`mathfax` command line. Exit codes are the unified 0-7 table in schemas/exit_codes.py."""

from __future__ import annotations

import importlib
import json
import math
import sys
from pathlib import Path

import click

from mathfax_agent import __version__
from mathfax_agent.control import probe as probes
from mathfax_agent.control.live_pipeline import RunOptions, RunResult, resume_run, start_run
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.docs_writer import exploration_spec
from mathfax_agent.docs_writer.audit import audit as audit_workspace
from mathfax_agent.docs_writer.audit import verify_state
from mathfax_agent.docs_writer.publish import publish
from mathfax_agent.frozen_core.capabilities import CAPABILITIES
from mathfax_agent.frozen_core.mathir_compiler import compile_problem
from mathfax_agent.sandbox import lean_worker, rust_worker, sat_worker
from mathfax_agent.schemas.certificates import BaseModelWitnessCert
from mathfax_agent.schemas.claims import claim_outcome, claim_statement
from mathfax_agent.schemas.errors import MathfaxError, SpecError
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.frozen_lock import verify_lock
from mathfax_agent.storage.state_db import DB_NAME, StateDB


def _fail(exc: MathfaxError) -> None:
    click.echo(f"{exc.reason_code}: {exc}", err=True)
    sys.exit(int(exc.exit_code))


class _Group(click.Group):
    """Map every failure onto the unified exit codes.

    Click exits 2 on a usage error, which here means "infeasibility certified", so usage errors are made exit 1.
    """

    def make_context(self, *args, **kwargs) -> click.Context:
        try:
            return super().make_context(*args, **kwargs)
        except click.UsageError as exc:
            exc.exit_code = 1
            raise

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except click.UsageError as exc:
            exc.exit_code = 1
            raise
        except MathfaxError as exc:
            _fail(exc)
        except (click.ClickException, click.exceptions.Exit, SystemExit, KeyboardInterrupt):
            raise
        except Exception as exc:  # noqa: BLE001 - last-resort mapping to exit 1
            click.echo(f"RUNTIME_ERROR: {type(exc).__name__}: {exc}", err=True)
            sys.exit(1)


def _budget(_ctx, _param, value: float | None) -> float | None:
    if value is not None and (not math.isfinite(value) or value < 0):
        raise click.BadParameter("must be a finite, non-negative number of US dollars")
    return value


def _emit(event: dict) -> None:
    kind = event.pop("type")
    if kind == "autoformalization_audit":
        click.echo(f"autoformalization audit: {'passed' if event['passed'] else 'REJECTED'}")
        for f in event["findings"]:
            if f["severity"] != "INFO":
                click.echo(f"  [{f['severity']}] {f['code']}: {f['detail']}")
        return
    if kind == "finished":
        usage = event["usage"]
        click.echo(f"model calls={usage['calls']} prompt_tokens={usage['prompt_tokens']} "
                   f"cached_tokens={usage['cached_tokens']} cache_hit_ratio={usage['cache_hit_ratio']:.4f}")
        return
    click.echo(f"{kind}: " + " ".join(f"{k}={v}" for k, v in event.items()))


def _finish(workspace: str, result: RunResult) -> None:
    db = StateDB(workspace, read_only=True)
    try:
        formalised = db.get("spec") is not None
        pending = db.get("target") if result.verdict == "PAUSED_AWAITING_SPEC_APPROVAL" else None
        findings = db.get("audit", {}).get("findings", []) if pending else []
        spec = db.get("spec") or {}
        witness = next((c.witness for c in RunStore(db).certificates() if isinstance(c, BaseModelWitnessCert)), None)
    finally:
        db.close()
    if formalised:
        publish(workspace, result)
    if claim_statement(spec):
        click.echo(f"claim: {claim_statement(spec)}")
    if pending:
        click.echo("\nFormal statement to approve:\n" + pending["source"])
        click.echo(f"existence:     {pending.get('primal_goal')}\n"
                   f"impossibility: {pending.get('dual_goal') or 'not expressible for this problem class'}")
        for finding in findings:
            if finding["severity"] == "WARNING":
                click.echo(f"warning: {finding['code']}: {finding['detail']}")
    click.echo(f"verdict={result.verdict} reason={result.reason_code} exit={result.exit_code} "
               f"cycles={result.cycles} certificates={len(result.certificates)} spent_usd={result.settled_usd:.6f}")
    if claim_statement(spec) and not pending:
        click.echo(claim_outcome(spec, result.verdict, witness))
    if result.message not in ("certified", ""):
        click.echo(result.message)
    sys.exit(result.exit_code)


@click.group(cls=_Group)
@click.version_option(__version__)
def main() -> None:
    """Certified mathematical search: solvers and the Lean kernel decide; the model only proposes."""


@main.command()
@click.option("--spec", "source", required=True, help="MathIR JSON file, inline JSON, or plain-language text.")
@click.option("--workspace", required=True, type=click.Path(file_okay=False))
@click.option("--budget-usd", required=True, type=float, callback=_budget, help="Hard cap on model spend (USD).")
@click.option("--provider", type=click.Choice(["deepseek", "scripted"]), default="deepseek", show_default=True)
@click.option("--approve-spec", is_flag=True, help="Approve the formal statement without pausing.")
@click.option("--pricing", type=click.Path(exists=True, dir_okay=False), help="Override the packaged pricing.json.")
@click.option("--max-cycles", type=click.IntRange(0, 200), default=12, show_default=True)
def run(source, workspace, budget_usd, provider, approve_spec, pricing, max_cycles) -> None:
    """Start a run in a new workspace."""
    options = RunOptions(budget_usd, provider, pricing, max_cycles)
    _finish(workspace, start_run(source, workspace, options, approve=approve_spec, on_event=_emit))


@main.command()
@click.option("--workspace", required=True, type=click.Path(file_okay=False))
@click.option("--approve-spec", is_flag=True)
@click.option("--budget-usd", type=float, callback=_budget, help="Raise (or lower) the cap before continuing.")
@click.option("--max-cycles", type=click.IntRange(0, 200))
def resume(workspace, approve_spec, budget_usd, max_cycles) -> None:
    """Continue a paused, interrupted or budget-checkpointed run."""
    _finish(workspace, resume_run(workspace, approve=approve_spec, budget_usd=budget_usd, max_cycles=max_cycles,
                                  on_event=_emit))


@main.command()
@click.option("--workspace", required=True, type=click.Path(file_okay=False))
def audit(workspace) -> None:
    """Re-verify every seal, the ledger and every certificate offline."""
    for line in audit_workspace(workspace):
        click.echo(f"ok  {line}")
    click.echo("audit clean")


def _read(workspace: str) -> StateDB:
    if not (Path(workspace) / DB_NAME).is_file():
        raise SpecError(f"no run in {workspace}")
    return StateDB(workspace, read_only=True)


@main.command()
@click.option("--workspace", required=True, type=click.Path(file_okay=False))
def status(workspace) -> None:
    """Show verdict, progress and spend (read-only). A workspace that fails its integrity check exits 6."""
    _read(workspace).close()
    state = verify_state(workspace)
    db = _read(workspace)
    store = RunStore(db)
    failed = db.get("start_error")
    verdict = db.get("verdict") or ({"verdict": "ERRORED_UNSEALED", "reason_code": failed["code"]} if failed
                                    else {"verdict": "RUNNING_OR_INTERRUPTED", "reason_code": "-"})
    cycles = store.cycles()
    click.echo(f"verdict={verdict['verdict']} reason={verdict['reason_code']}")
    click.echo(f"integrity={state}" + ("" if state == "VERIFIED" else " (nothing here is sealed evidence)"))
    click.echo(f"cycles={cycles[-1][0].cycle_index if cycles else 0} spent_usd={db.billing_total_usd():.6f} "
               f"cap_usd={(db.get('config') or {}).get('budget_usd')}")
    for cert in store.certificates():
        click.echo(f"  {cert.cert_id}  {cert.trust_tier.value}")


@main.command()
@click.option("--workspace", required=True, type=click.Path(file_okay=False))
@click.option("--n", type=click.IntRange(1, 100_000), help="Carrier order, or family parameter.")
@click.option("--point", help="JSON assignment (or {\"coloring\": [...]}) to evaluate exactly.")
def probe(workspace, n, point) -> None:
    """Zero-token check of a point or small instance, after a clean audit."""
    if (n is None) == (point is None):
        raise click.UsageError("give exactly one of --n or --point")
    audit_workspace(workspace, replay_proofs=False)
    db = _read(workspace)
    cp = compile_problem(MathProblemSpec.model_validate(db.get("spec")))
    certs = RunStore(db).certificates()
    click.echo(probes.probe_point(cp, point) if point is not None else probes.probe_order(cp, n, certs))
    click.echo("(a probe is not a certificate)")


@main.command()
@click.option("--workspace", required=True, type=click.Path(file_okay=False))
def spec(workspace) -> None:
    """Write or refresh the unsealed EXPLORATION_SPEC.md."""
    _read(workspace).close()
    verify_state(workspace)
    db = _read(workspace)
    if db.get("spec") is None:
        raise SpecError("the run has no formal specification yet")
    click.echo(f"wrote {exploration_spec.write(workspace, db)} (unsealed, not evidence)")


@main.command()
@click.option("--json", "as_json", is_flag=True)
def capabilities(as_json) -> None:
    """Report which solvers and checkers are actually available on this host."""
    def attempt(fn):
        try:
            return fn()
        except (MathfaxError, OSError) as exc:
            return f"UNAVAILABLE ({exc})"

    def module(name: str) -> str:
        try:
            found = importlib.import_module(name)
        except ImportError:
            return "not installed"
        if name == "z3":
            return str(found.get_version_string())
        return str(getattr(found, "__version__", "installed"))

    lean = attempt(lambda: lean_worker.find_lean()[1])
    tools = {
        "lean": lean, "rust_core": attempt(rust_worker.find_binary),
        "cadical": sat_worker.find_cadical() or "not installed", "z3": module("z3"), "cvc5": module("cvc5"),
        "pyscipopt": module("pyscipopt"), "python-flint": module("flint"),
        **{name: path or "not installed" for name, path in lean_worker.optional_checkers().items()},
        "frozen_core_merkle": attempt(verify_lock),
    }
    engines = {c.engine.value: c.implemented for c in CAPABILITIES.values()}
    tiers = {
        "TIER_1_LEAN_KERNEL": "available" if not str(lean).startswith("UNAVAILABLE") else "UNAVAILABLE",
        "TIER_2_INDEPENDENT_PROOF_CHECKER": "LRAT checker, exact rational checks, Krawczyk and Arb enclosures",
        "TIER_3_UNVERIFIED_HEURISTIC": "never certifies",
    }
    if as_json:
        click.echo(json.dumps({"tools": tools, "engines": engines, "tiers": tiers}, indent=2))
        return
    for title, table in (("Tools", tools), ("Engines", engines), ("Trust tiers", tiers)):
        click.echo(title)
        for name, value in table.items():
            click.echo(f"  {name}: {value}")


@main.command()
@click.option("--projects-dir", required=True, type=click.Path(file_okay=False))
@click.option("--provider", type=click.Choice(["deepseek", "scripted"]), default="deepseek", show_default=True)
@click.option("--pricing", type=click.Path(exists=True, dir_okay=False), help="Override the packaged pricing.json.")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=click.IntRange(0, 65535), default=8000, show_default=True)
@click.option("--open", "open_browser", is_flag=True, help="Open the workspace in the default browser.")
def serve(projects_dir, provider, pricing, host, port, open_browser) -> None:
    """Serve the local web workspace. MATHFAX_WEB_MAX_RUN_USD caps the budget of any one run."""
    import uvicorn

    from mathfax_agent.service.config import ServerConfig
    from mathfax_agent.web.app import LOCAL_HOSTS, create_app

    config = ServerConfig(Path(projects_dir), provider, pricing)
    app = create_app(config, allowed_hosts=(host,))
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/"
    click.echo(f"Mathfax-Agent workspace on {url} (per-run cap ${config.max_run_usd:.2f})")
    if host not in LOCAL_HOSTS:
        click.echo("warning: there is no authentication; anyone who can reach this address can spend your budget",
                   err=True)
    if open_browser:
        import threading
        import webbrowser

        threading.Timer(1.0, webbrowser.open, (url,)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
