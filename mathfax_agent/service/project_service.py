"""Projects on disk. Each project is a workspace plus a small `project.json` with what the ledger cannot know.

The workspace ledger (state.db) is the authoritative source of every verdict, certificate and cost. The JSON
file only records the request, the plan digests, the run ids and the last server-side error.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from mathfax_agent.control.live_pipeline import TERMINAL
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.governance.budget_governor import usage_totals
from mathfax_agent.governance.primal_dual_engine import p_impossible
from mathfax_agent.schemas.certificates import BaseModelWitnessCert
from mathfax_agent.schemas.claims import claim_outcome, claim_statement
from mathfax_agent.schemas.exit_codes import VERDICT_EXIT
from mathfax_agent.service.errors import ServiceError, not_found
from mathfax_agent.storage.state_db import DB_NAME, StateDB

PROJECT_ID = re.compile(r"^p-[0-9a-f]{10}$")
META_NAME = "project.json"
TRASH = ".trash"
SERVER_DIR = ".server"
FINAL_REASONS = ("OPEN_BOUNDARY_STALL", "ALL_STRATEGIES_EXHAUSTED", "AUTOFORMALIZATION_REJECTED")


def group_of(verdict: str, reason: str) -> str:
    """The rail's verdict family."""
    if verdict == "CERTIFIED_MODEL_FOUND":
        return "MODEL_CERTIFIED"
    if verdict == "DEFINITIVE_INFEASIBILITY_CERTIFIED":
        return "INFEASIBILITY_PROOF"
    if verdict == "BUDGET_EXHAUSTED_CHECKPOINTED" or reason.startswith("OPERATOR_") or verdict == "INTERRUPTED":
        return "CHECKPOINTED"
    if verdict == "PAUSED_AWAITING_SPEC_APPROVAL":
        return "AWAITING_APPROVAL"
    if reason in ("AUTOFORMALIZATION_REJECTED", "PREFLIGHT_REFUSED"):
        return "REFUSED"
    if verdict == "INCONCLUSIVE_OPEN_BOUNDARY":
        return "OPEN_BOUNDARY"
    if verdict == "STALLED_CIRCUIT_BREAKER":
        return "STALLED"
    if reason in ("FATAL_INTEGRITY_HALT", "FATAL_TOOLCHAIN_HALT") or verdict.startswith("FATAL_"):
        return "HALT"
    if verdict == "FAILED":
        return "FAILED"
    return verdict  # RUNNING or DRAFT


class ProjectStore:
    def __init__(self, projects_dir: str | Path) -> None:
        self.root = Path(projects_dir).resolve()
        (self.root / TRASH).mkdir(parents=True, exist_ok=True)
        (self.root / SERVER_DIR).mkdir(exist_ok=True)
        self._lock = threading.RLock()
        self.running: set[str] = set()

    # ------------------------------------------------------------------ paths and meta
    def path(self, project_id: str, *, trashed: bool = False) -> Path:
        if not PROJECT_ID.fullmatch(project_id or ""):
            raise not_found("project")
        folder = self.root / (TRASH if trashed else "") / project_id
        if not (folder / META_NAME).is_file():
            raise not_found("project")
        return folder

    def workspace(self, project_id: str) -> Path:
        return self.path(project_id) / "workspace"

    def has_state(self, project_id: str) -> bool:
        return (self.workspace(project_id) / DB_NAME).is_file()

    def read(self, project_id: str, *, trashed: bool = False) -> dict[str, Any]:
        with self._lock:
            return json.loads((self.path(project_id, trashed=trashed) / META_NAME).read_text(encoding="utf-8"))

    def _write(self, folder: Path, meta: dict[str, Any]) -> None:
        partial = folder / f"{META_NAME}.partial"
        partial.write_text(json.dumps(meta, indent=1, sort_keys=True), encoding="utf-8")
        partial.replace(folder / META_NAME)

    def update(self, project_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            meta = {**self.read(project_id), **changes, "updated_at": time.time()}
            self._write(self.path(project_id), meta)
            return meta

    def create(self, directive: str, fields: dict[str, Any], parent_id: str | None = None) -> dict[str, Any]:
        if parent_id is not None:
            self.path(parent_id)
        project_id = f"p-{uuid.uuid4().hex[:10]}"
        folder = self.root / project_id
        folder.mkdir(parents=True)
        now = time.time()
        meta = {
            "project_id": project_id, "name": _title(directive), "created_at": now, "updated_at": now,
            "parent_id": parent_id, "request": {"directive": directive, "fields": fields}, "plan": None,
            "runs": [], "error": None,
        }
        self._write(folder, meta)
        return meta

    # ------------------------------------------------------------------ ledger views
    def ledger(self, project_id: str) -> dict[str, Any]:
        """Verdict, spend and progress, read from the ledger (read-only)."""
        out: dict[str, Any] = {
            "verdict": None, "reason_code": "", "message": "", "cycles": 0, "settled_usd": 0.0, "cap_usd": None,
            "locked": False, "formalised": False, "problem_class": None, "task_mode": None, "certificates": [],
            "telemetry": None, "claim": None, "claim_outcome": None,
        }
        if not self.has_state(project_id):
            return out
        db = StateDB(self.workspace(project_id), read_only=True)
        try:
            store = RunStore(db)
            verdict = db.get("verdict") or {}
            spec = db.get("spec") or {}
            cycles = store.cycles()
            usage = usage_totals(db)
            out.update(
                verdict=verdict.get("verdict"), reason_code=verdict.get("reason_code", ""),
                message=verdict.get("message", ""), cycles=cycles[-1][0].cycle_index if cycles else 0,
                settled_usd=db.billing_total_usd(), cap_usd=(db.get("config") or {}).get("budget_usd"),
                locked=db.get("init_lock") is not None, formalised=bool(spec),
                problem_class=spec.get("problem_class"), task_mode=spec.get("task_mode"),
                certificates=[{
                    "cert_id": c.cert_id, "kind": c.cert_kind, "tier": c.trust_tier.value,
                    "witness": c.witness if isinstance(c, BaseModelWitnessCert) else None,
                } for c in store.certificates()])
            if spec:
                witness = next((c["witness"] for c in out["certificates"] if c["witness"]), None)
                out["claim"] = claim_statement(spec)
                if out["verdict"] not in (None, "PAUSED_AWAITING_SPEC_APPROVAL"):
                    out["claim_outcome"] = claim_outcome(spec, out["verdict"], witness)
            if cycles:
                receipt, meta, packet = cycles[-1]
                out["telemetry"] = {
                    "cycle": receipt.cycle_index, "mode": meta.active_mode, "delta_p": receipt.delta_total,
                    "p_impossible": round(p_impossible(meta.log_odds_imp), 6), "diagnosis": packet.causal_scope,
                    "cache_hit_ratio": usage["cache_hit_ratio"] if usage["calls"] else None,
                }
        finally:
            db.close()
        return out

    def view(self, meta: dict[str, Any]) -> dict[str, Any]:
        """Meta plus ledger plus the derived status, as the web layer sends it."""
        project_id = meta["project_id"]
        ledger = self.ledger(project_id)
        error = meta.get("error")
        if project_id in self.running:
            verdict, reason = "RUNNING", ""
        elif error:
            verdict, reason = "FAILED", error["code"]
        elif ledger["verdict"]:
            verdict, reason = ledger["verdict"], ledger["reason_code"]
        else:
            verdict, reason = ("INTERRUPTED" if ledger["locked"] else "DRAFT"), ""
        resumable = (project_id not in self.running and ledger["locked"] and ledger["verdict"] not in TERMINAL
                     and ledger["reason_code"] not in FINAL_REASONS)
        exit_code = int(VERDICT_EXIT[verdict]) if verdict in VERDICT_EXIT else None
        return {
            "project_id": project_id, "name": meta["name"], "created_at": meta["created_at"],
            "updated_at": meta["updated_at"], "parent_id": meta["parent_id"], "request": meta["request"],
            "run_id": meta["runs"][-1]["run_id"] if meta["runs"] else None, "runs": meta["runs"],
            "status": verdict, "reason_code": reason, "group": group_of(verdict, reason), "exit_code": exit_code,
            "note": error["detail"] if error else ledger["message"], "running": project_id in self.running,
            "resumable": resumable, "plan_valid": bool(meta.get("plan") and meta["plan"]["valid"]),
            **{k: ledger[k] for k in ("cycles", "settled_usd", "cap_usd", "locked", "formalised", "problem_class",
                                      "task_mode", "certificates", "telemetry", "claim", "claim_outcome")},
        }

    def get(self, project_id: str) -> dict[str, Any]:
        return self.view(self.read(project_id))

    def metas(self, *, trashed: bool = False) -> list[dict[str, Any]]:
        base = self.root / TRASH if trashed else self.root
        with self._lock:
            found = [json.loads((folder / META_NAME).read_text(encoding="utf-8")) for folder in base.iterdir()
                     if PROJECT_ID.fullmatch(folder.name) and (folder / META_NAME).is_file()]
        return sorted(found, key=lambda m: m["created_at"], reverse=True)

    def list(self, *, trashed: bool = False) -> list[dict[str, Any]]:
        metas = self.metas(trashed=trashed)
        if trashed:
            return [{"project_id": m["project_id"], "name": m["name"]} for m in metas]
        return [self.view(m) for m in metas]

    # ------------------------------------------------------------------ trash and undo
    def trash(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            if project_id in self.running:
                raise ServiceError(409, "RUN_IN_PROGRESS", "stop the run before moving the project to the trash")
            shutil.move(str(self.path(project_id)), str(self.root / TRASH / project_id))
        return {"project_id": project_id, "trashed": True}

    def restore(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            shutil.move(str(self.path(project_id, trashed=True)), str(self.root / project_id))
        return self.get(project_id)

    def summary(self, project_id: str) -> dict[str, Any]:
        """The `Ask` link mode: a few lines from the ledger, with no model call."""
        view = self.get(project_id)
        lines = [view["name"], f"status {view['status']} ({view['reason_code'] or 'no reason code'})",
                 f"cycles {view['cycles']}, spent ${view['settled_usd']:.6f}"]
        lines += [f"{c['cert_id']}: {c['tier']}" for c in view["certificates"]] or ["no certificate"]
        return {"project_id": project_id, "tokens_used": 0, "lines": lines}


def _title(directive: str) -> str:
    text = directive.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
            text = str(data.get("directive_text") or data.get("spec_id") or text)
        except ValueError:
            pass
    text = " ".join(text.split())
    return text if len(text) <= 72 else text[:71].rstrip() + "…"
