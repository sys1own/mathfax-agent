"""Runs the real pipeline on a worker thread and turns what happens into SSE events.

A run_id names one segment: start, approve or resume. Each segment ends with exactly one terminal event.
One segment runs at a time: the solver bindings are not safe to drive from two threads at once, so planning
takes the same lock. Pause finishes the current cycle; stop also cancels the model stream.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from mathfax_agent.control.deepseek_provider import KEY_ENV_VAR, LazyDeepSeek, load_pricing
from mathfax_agent.control.live_pipeline import (
    MAX_CYCLES,
    Event,
    RunOptions,
    RunResult,
    resume_run,
    start_run,
)
from mathfax_agent.control.llm_two_stage import Provider, ScriptedProvider
from mathfax_agent.control.preflight_scope import preflight
from mathfax_agent.docs_writer.publish import publish
from mathfax_agent.governance.budget_governor import BudgetGovernor, usage_totals
from mathfax_agent.sandbox.toolchain import check_overrides
from mathfax_agent.schemas.errors import MathfaxError
from mathfax_agent.service.activity import Activity
from mathfax_agent.service.config import CARRIER_HINTS, ServerConfig
from mathfax_agent.service.errors import ServiceError, not_found
from mathfax_agent.service.project_service import ProjectStore
from mathfax_agent.service.sse_v2 import EventBroker
from mathfax_agent.storage.sealing import SealTag, seal_jcs
from mathfax_agent.storage.state_db import StateDB

log = logging.getLogger("mathfax.run")
AWAITING = "PAUSED_AWAITING_SPEC_APPROVAL"


def plan_digests(directive: str, fields: dict[str, Any], db: StateDB) -> dict[str, str]:
    """What an approval is bound to: the request as typed, the composer fields and the formalised records."""
    spec = db.get("spec")
    body = {
        "kind": "web_spec_digest", "directive": directive, "fields": fields, "spec": spec,
        "target": db.get("target"), "audit": db.get("audit"),
    }
    ledger = {"kind": "web_assumptions", "ledger": spec.get("assumptions_ledger", [])}
    return {
        "spec_digest": seal_jcs(SealTag.CHECKPOINT_STATE, body),
        "assumptions_digest": seal_jcs(SealTag.CHECKPOINT_STATE, ledger),
    }


class RunManager:
    def __init__(self, store: ProjectStore, config: ServerConfig, broker: EventBroker) -> None:
        self.store, self.config, self.broker = store, config, broker
        self.engine = threading.Lock()
        self._lock = threading.RLock()
        self._threads: dict[str, threading.Thread] = {}
        self._signals: dict[str, str] = {}
        self._activities: dict[str, Activity] = {}

    # ------------------------------------------------------------------ shared pieces
    def options(self, fields: dict[str, Any]) -> RunOptions:
        return RunOptions(
            budget_usd=fields["budget_usd"], provider=self.config.provider, pricing_path=self.config.pricing,
            max_cycles=MAX_CYCLES, task_mode=fields["task_mode"], paradigm_hint=fields["paradigm_hint"],
            carrier_hint=CARRIER_HINTS[fields["carrier_hint"]], recon_max_n=fields["recon_max_n"])

    def provider_factory(self, say, should_cancel, activity=None):
        if self.config.provider_factory:
            return self.config.provider_factory

        def make(budget: BudgetGovernor, options: RunOptions, _emit: Event) -> Provider:
            if options.provider == "scripted":
                return ScriptedProvider(budget, load_pricing(options.pricing_path))
            return LazyDeepSeek(budget, options.pricing_path, progress=say, should_cancel=should_cancel,
                                activity=activity)
        return make

    def scrub(self, text: str) -> str:
        """No host paths or keys in anything sent to the browser."""
        text = text.replace(str(self.store.root), "<projects>")
        key = os.environ.get(KEY_ENV_VAR, "")
        if len(key) >= 8:
            text = text.replace(key, "[REDACTED]")
        return text[:900]

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        if not self.engine.acquire(blocking=False):
            raise ServiceError(409, "ENGINE_BUSY", "another verification is running; wait for it or stop it")
        try:
            yield
        finally:
            self.engine.release()

    # ------------------------------------------------------------------ queries
    def is_alive(self, run_id: str) -> bool:
        thread = self._threads.get(run_id)
        return thread is not None and thread.is_alive()

    def project_of(self, run_id: str) -> str:
        for meta in self.store.metas():
            if any(r["run_id"] == run_id for r in meta["runs"]):
                return meta["project_id"]
        raise not_found("run")

    def get(self, run_id: str) -> dict[str, Any]:
        return {"run_id": run_id, **self.store.get(self.project_of(run_id))}

    # ------------------------------------------------------------------ commands
    def start(self, directive: str, fields: dict[str, Any], parent_id: str | None = None) -> dict[str, Any]:
        """Formalise and check a request, then stop at the approval checkpoint."""
        preflight(directive, allow_file=False)  # refusals cost nothing and create nothing
        check_overrides()
        return self._launch(None, "run", directive=directive, fields=fields, parent_id=parent_id)

    def approve(self, project_id: str, directive: str, fields: dict[str, Any], spec_digest: Any,
                assumptions_digest: Any) -> dict[str, Any]:
        """Start the search, only for the exact statement and fields that were reviewed."""
        if not isinstance(spec_digest, str) or not spec_digest or not isinstance(assumptions_digest, str) \
                or not assumptions_digest:
            raise ServiceError(400, "SPEC_DIGEST_REQUIRED",
                               "approval needs the spec_digest and assumptions_digest of the statement you reviewed")
        check_overrides()
        self.store.require_intact(project_id)
        meta = self.store.read(project_id)
        plan = meta.get("plan")
        view = self.store.view(meta)
        if view["status"] != AWAITING or not plan:
            raise ServiceError(409, "NOT_AWAITING_APPROVAL", "this project is not waiting for an approval")
        if not plan["valid"]:
            raise ServiceError(409, "SPEC_DIGEST_INVALIDATED", "the composer changed after planning; plan again")
        db = StateDB(self.store.workspace(project_id), read_only=True)
        try:
            current = plan_digests(directive, fields, db)
        finally:
            db.close()
        if (spec_digest, assumptions_digest) != (current["spec_digest"], current["assumptions_digest"]) \
                or spec_digest != plan["spec_digest"]:
            raise ServiceError(409, "SPEC_DIGEST_MISMATCH",
                               "the digest does not match the planned statement and fields; plan again")
        return self._launch(project_id, "approve")

    def resume(self, project_id: str, budget_usd: Any = None, confirm_increase: bool = False) -> dict[str, Any]:
        check_overrides()
        self.store.require_intact(project_id)
        view = self.store.get(project_id)
        if view["status"] == AWAITING:
            raise ServiceError(409, "APPROVAL_REQUIRED", "this run is waiting for the formal statement to be approved")
        if not view["resumable"]:
            raise ServiceError(409, "NOTHING_TO_RESUME", f"a run in state {view['status']} cannot be resumed")
        cap = None
        if budget_usd is not None:
            if isinstance(budget_usd, bool) or not isinstance(budget_usd, int | float) \
                    or not 0 <= budget_usd < float("inf"):
                raise ServiceError(400, "BAD_REQUEST", "budget_usd must be a finite number, zero or more")
            cap = float(min(budget_usd, self.config.max_run_usd))
            if view["cap_usd"] is not None and cap > view["cap_usd"] + 1e-12 and confirm_increase is not True:
                raise ServiceError(409, "CAP_INCREASE_NOT_CONFIRMED",
                                   f"this run is capped at ${view['cap_usd']:g}; resuming at ${cap:g} raises it")
        max_cycles = view["cycles"] + MAX_CYCLES if view["reason_code"] == "CYCLE_LIMIT" else None
        return self._launch(project_id, "resume", budget_usd=cap, max_cycles=max_cycles)

    def signal(self, run_id: str, kind: str) -> dict[str, Any]:
        self.project_of(run_id)
        if not self.is_alive(run_id):
            raise ServiceError(409, "RUN_NOT_RUNNING", "there is no running worker to signal")
        self._signals[run_id] = kind
        self._step(run_id, "CONTROL", f"{kind.lower()} requested; the run stops at a checkpoint")
        return {"run_id": run_id, "requested": kind}

    def wait(self, run_id: str, timeout: float = 300.0) -> None:
        thread = self._threads.get(run_id)
        if thread:
            thread.join(timeout)

    def _retry_of(self, directive: str, fields: dict[str, Any], parent_id: str | None) -> str | None:
        """An earlier attempt at this exact request that errored before formalising anything is started over."""
        for meta in self.store.metas():
            if not meta["error"] or meta["request"]["directive"] != directive or meta["parent_id"] != parent_id:
                continue
            view = self.store.view(meta)
            if view["status"] == "ERRORED_UNSEALED" and not view["formalised"] and not view["locked"]:
                self.store.update(meta["project_id"], request={"directive": directive, "fields": fields})
                return meta["project_id"]
        return None

    # ------------------------------------------------------------------ worker
    def _launch(self, project_id: str | None, kind: str, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            if not self.engine.acquire(blocking=False):
                raise ServiceError(409, "ENGINE_BUSY", "another verification is running; wait for it or stop it")
            try:
                if project_id is None:
                    project_id = self._retry_of(kwargs["directive"], kwargs["fields"], kwargs["parent_id"]) \
                        or self.store.create(kwargs["directive"], kwargs["fields"], kwargs["parent_id"])["project_id"]
                run_id = f"r-{uuid.uuid4().hex[:12]}"
                meta = self.store.read(project_id)
                self.store.running.add(project_id)
                self.store.update(project_id, error=None, runs=[
                    *meta["runs"], {"run_id": run_id, "kind": kind, "started_at": time.time()}])
                self.broker.publish(run_id, "state", {"status": "RUNNING", "kind": kind, "project_id": project_id})
                self._step(run_id, "INIT", self._opening(kind, self.store.read(project_id), kwargs))
                thread = threading.Thread(target=self._work, args=(run_id, project_id, kind), kwargs=kwargs,
                                          daemon=True)
                self._threads[run_id] = thread
                thread.start()
            except BaseException:
                self.engine.release()
                raise
        return {"run_id": run_id, "project_id": project_id, "status": "RUNNING"}

    def _opening(self, kind: str, meta: dict[str, Any], kwargs: dict[str, Any]) -> str:
        request = meta["request"]
        fields = request.get("fields") or {}
        title = " ".join(request.get("directive", "").split())
        title = title if len(title) <= 70 else f"{title[:69]}…"
        verb = {"run": "Starting verification for", "approve": "Approved; starting the search for",
                "resume": "Resuming", "plan": "Planning (nothing is searched)"}[kind]
        mode = (fields.get("task_mode") or "Auto Primal-Dual").replace("_", " ").title()
        cap = kwargs.get("budget_usd")
        cap = fields.get("budget_usd") if cap is None else cap
        shown = "server default" if cap is None else f"${cap:.2f}"
        return f'{verb} "{title}" (Mode: {mode}, Cap: {shown})'

    def _step(self, run_id: str, stage: str, text: str, mark: str = "info", **extra: Any) -> None:
        self.broker.publish(run_id, "step_log", {"stage": stage, "mark": mark, "text": self.scrub(text),
                                                 "at": time.time(), **extra})

    def activity(self, run_id: str) -> Activity:
        activity = Activity(lambda stage, text, extra: self._step(run_id, stage, text, **extra))
        self._activities[run_id] = activity
        return activity

    def reporter(self, run_id: str, project_id: str, activity: Activity) -> Callable[[dict[str, Any]], None]:
        """What the provider says about its calls: what started, how far it is and what it cost."""
        def report(data: dict[str, Any]) -> None:
            if "billed" in data:
                what = "formalisation" if data["stage"].startswith(("autoformalize", "revise")) \
                    else data["stage"].replace("_", " ")
                activity.note("BILLED", f"{what} billed ${data['billed']:.4f} ({data['tokens']:,} tokens)")
                if data["stage"].startswith(("autoformalize", "revise")):  # the gate runs next, without a model
                    activity.phase("AUDIT", "AUTOFORMALIZATION AUDIT",
                                   "Auditing the formal statement (Lean elaboration and probes)")
                self._telemetry(run_id, project_id, {})
                self.broker.publish(run_id, "budget_update", {"project_id": project_id})
            elif "phase" in data:
                activity.phase(data["stage"], data["phase"], data["text"])
            else:
                activity.tokens(data["tokens"])
        return report

    def _telemetry(self, run_id: str, project_id: str, extra: dict[str, Any]) -> None:
        db = StateDB(self.store.workspace(project_id), read_only=True)
        try:
            usage = usage_totals(db)
            cap = (db.get("config") or {}).get("budget_usd")
            data = {"spent_usd": db.billing_total_usd(), "cap_usd": cap, "calls": usage["calls"],
                    "cache_hit_ratio": usage["cache_hit_ratio"] if usage["calls"] else None, **extra}
        finally:
            db.close()
        self.broker.publish(run_id, "telemetry", data)

    def _on_event(self, run_id: str, project_id: str, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "phase":
            if activity := self._activities.get(run_id):
                activity.phase(event["stage"], event["phase"], event["text"])
            return
        if kind == "autoformalization_audit":
            bad = [f for f in event["findings"] if f["severity"] == "REJECT"]
            self._step(run_id, "AUDIT", "autoformalization audit "
                       + ("passed" if event["passed"] else "rejected: " + "; ".join(f["code"] for f in bad)),
                       "ok" if event["passed"] else "fail")
        elif kind == "locked":
            self._step(run_id, "LOCK", f"INIT_LOCK {event['init_lock'][:16]} verified", "ok")
        elif kind == "cycle_started":
            what = "reconnaissance, no model call" if event["node"] == "recon" else f"strategy {event['node']}"
            self._step(run_id, "PROBE", f"cycle {event['cycle']}: {what}")
            self._telemetry(run_id, project_id,
                            {"cycle": event["cycle"], "mode": event["mode"], "node": event["node"]})
        elif kind == "certificate":
            self._step(run_id, "VERIFY", f"cycle {event['cycle']}: {event['kind']} admitted as {event['tier']}", "ok")
            self.broker.publish(run_id, "certificate", {k: v for k, v in event.items() if k != "type"})
        elif kind == "cycle_completed":
            self._step(run_id, "CYCLE", f"cycle {event['cycle']}: {event['diagnosis']}, delta_p "
                       f"{event['delta_p']:.3f}, {event['certificates']} certificate(s)")
            self._telemetry(run_id, project_id, {k: event[k] for k in ("cycle", "mode", "delta_p", "p_impossible")})
        elif kind == "provider":
            self._step(run_id, "MODEL", event["message"])
        elif kind == "closing_reserve":
            self._step(run_id, "BUDGET", f"cycle {event['cycle']}: the search budget is spent; one closing cycle "
                       f"is paid from the protected reserve (${event['available_usd']:.4f} left)", "warn")

    def _work(self, run_id: str, project_id: str, kind: str, *, directive: str = "",
              fields: dict[str, Any] | None = None, parent_id: str | None = None, budget_usd: float | None = None,
              max_cycles: int | None = None) -> None:
        workspace = self.store.workspace(project_id)

        activity = self.activity(run_id)

        def on_event(event: dict[str, Any]) -> None:
            self._on_event(run_id, project_id, event)

        factory = self.provider_factory(lambda line: self._step(run_id, "MODEL", line),
                                        lambda: self._signals.get(run_id) == "STOP",
                                        self.reporter(run_id, project_id, activity))
        common = {"on_event": on_event, "provider_factory": factory, "control": lambda: self._signals.get(run_id)}
        terminal: tuple[str, dict[str, Any]]
        try:
            with activity:
                if kind == "run":
                    self._step(run_id, "PREFLIGHT", "request accepted; formalising and checking the statement")
                    result = start_run(directive, workspace, self.options(fields), approve=False, allow_file=False,
                                       **common)
                else:
                    result = resume_run(workspace, approve=kind == "approve", budget_usd=budget_usd,
                                        max_cycles=max_cycles, **common)
            terminal = ("run_completed", self._finish(run_id, project_id, result, directive, fields))
        except MathfaxError as exc:
            terminal = ("run_failed", self._record_error(project_id, exc.reason_code, str(exc), int(exc.exit_code)))
        except Exception as exc:  # reported as what it is; the traceback stays in the server log
            log.exception("run %s failed", run_id)
            terminal = ("run_failed", self._record_error(project_id, "INTERNAL_ERROR", type(exc).__name__, 1))
        finally:
            self._signals.pop(run_id, None)
            self._activities.pop(run_id, None)
        self.store.running.discard(project_id)
        self.engine.release()
        # published last, so that a client reacting to it sees the project idle and the engine free
        self.broker.publish(run_id, terminal[0], terminal[1], terminal=True)

    def _finish(self, run_id: str, project_id: str, result: RunResult, directive: str,
                fields: dict[str, Any] | None) -> dict[str, Any]:
        self.record_outcome(project_id, result, directive, fields)
        self._step(run_id, "VERDICT", f"{result.verdict} ({result.reason_code}), exit {result.exit_code}",
                   "ok" if result.exit_code in (0, 2) else "warn")
        if result.verdict == AWAITING:
            self.broker.publish(run_id, "spec_approval", {"project_id": project_id})
        return {"verdict": result.verdict, "reason_code": result.reason_code, "exit_code": result.exit_code,
                "cycles": result.cycles, "spent_usd": result.settled_usd, "project_id": project_id}

    def record_outcome(self, project_id: str, result: RunResult, directive: str,
                       fields: dict[str, Any] | None) -> None:
        """Publish the dossier of a finished segment and, at the checkpoint, bind the digests to approve."""
        workspace = self.store.workspace(project_id)
        db = StateDB(workspace, read_only=True)
        try:
            formalised = db.get("spec") is not None
            plan = ({**plan_digests(directive, fields, db), "valid": True}
                    if result.verdict == AWAITING and fields is not None else None)
        finally:
            db.close()
        if formalised:
            publish(workspace, result)
        if plan:
            self.store.update(project_id, plan=plan)

    def _record_error(self, project_id: str, code: str, detail: str, exit_code: int) -> dict[str, Any]:
        detail = self.scrub(detail)
        self.store.update(project_id, error={"code": code, "detail": detail})
        return {"code": code, "detail": detail, "exit_code": exit_code, "project_id": project_id}
