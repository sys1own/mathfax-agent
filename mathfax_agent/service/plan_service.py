"""Plan with Flash: formalise and check a request, and show exactly what would be approved. Never searches."""

from __future__ import annotations

from typing import Any

from mathfax_agent.control.live_pipeline import start_run
from mathfax_agent.control.preflight_scope import preflight
from mathfax_agent.sandbox.toolchain import check_overrides
from mathfax_agent.schemas.claims import claim_statement
from mathfax_agent.schemas.errors import MathfaxError
from mathfax_agent.service.errors import ServiceError
from mathfax_agent.service.project_service import ProjectStore
from mathfax_agent.service.run_manager import RunManager
from mathfax_agent.service.texrender import constraints_tex
from mathfax_agent.storage.state_db import StateDB


class PlanService:
    def __init__(self, store: ProjectStore, runs: RunManager) -> None:
        self.store, self.runs = store, runs

    def plan(self, directive: str, fields: dict[str, Any], parent_id: str | None = None) -> dict[str, Any]:
        preflight(directive, allow_file=False)
        check_overrides()
        with self.runs.exclusive():
            project_id = self.store.create(directive, fields, parent_id)["project_id"]
            factory = self.runs.provider_factory(lambda _line: None, lambda: False)
            try:
                result = start_run(directive, self.store.workspace(project_id), self.runs.options(fields),
                                   approve=False, provider_factory=factory, allow_file=False)
                self.runs.record_outcome(project_id, result, directive, fields)
            except MathfaxError as exc:
                detail = self.runs.scrub(str(exc))
                self.store.update(project_id, error={"code": exc.reason_code, "detail": detail})
                spent = self.store.ledger(project_id)["settled_usd"]
                if not spent:  # nothing was billed and nothing formalised: leave no broken project behind
                    self.store.discard(project_id)
                    project_id = None
                raise ServiceError(422, exc.reason_code, detail, project_id=project_id, spent_usd=spent) from exc
        return self.card(project_id)

    def card(self, project_id: str) -> dict[str, Any]:
        """The review card of a project: the Lean statement, the audit and the digests an approval must quote."""
        meta = self.store.read(project_id)
        view = self.store.view(meta)
        if not view["formalised"]:
            return {"project_id": project_id, "status": view["status"], "reason_code": view["reason_code"],
                    "message": view["note"], "passed": False, "spent_usd": view["settled_usd"], "formalised": False}
        db = StateDB(self.store.workspace(project_id), read_only=True)
        try:
            spec, target, audit = db.get("spec"), db.get("target"), db.get("audit")
            questions = db.get("clarifications", [])
        finally:
            db.close()
        plan = meta.get("plan") if view["status"] == "PAUSED_AWAITING_SPEC_APPROVAL" else None
        return {
            "project_id": project_id, "formalised": True, "status": view["status"],
            "reason_code": view["reason_code"], "message": view["note"], "passed": audit["passed"],
            "spent_usd": view["settled_usd"], "problem_class": spec["problem_class"], "task_mode": spec["task_mode"],
            "routed_engines": spec["routed_engines"], "lean_source": target["source"],
            "primal_goal": target["primal_goal"], "dual_goal": target["dual_goal"],
            "parametric_goal": target.get("parametric_goal"), "findings": audit["findings"],
            "sanity_transcript": audit["sanity_transcript"], "sanity_cases": spec["sanity_cases"],
            "assumptions_ledger": spec["assumptions_ledger"], "clarifications": questions, "spec": spec,
            "claim": claim_statement(spec),
            "claim_note": "the run searches for a counterexample" if spec.get("claim_shape") == "UNIVERSAL" else "",
            "constraints": constraints_tex(spec),
            "spec_digest": plan["spec_digest"] if plan and plan["valid"] else None,
            "assumptions_digest": plan["assumptions_digest"] if plan and plan["valid"] else None,
            "request": meta["request"],
        }

    def invalidate(self, project_id: str) -> dict[str, Any]:
        """Called as soon as a composer field changes: the reviewed digest can no longer be approved."""
        meta = self.store.read(project_id)
        if meta.get("plan"):
            self.store.update(project_id, plan={**meta["plan"], "valid": False})
        return {"project_id": project_id, "valid": False}
