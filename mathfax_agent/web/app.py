"""Localhost FastAPI application: strict CSP, versioned JSON API, SSE v2.0 and the static workspace."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from mathfax_agent.schemas.errors import MathfaxError, PreflightRefused
from mathfax_agent.service.config import ServerConfig, composer_fields, directive_text
from mathfax_agent.service.errors import ServiceError, not_found
from mathfax_agent.service.evidence import EvidenceService
from mathfax_agent.service.plan_service import PlanService
from mathfax_agent.service.probe_service import ProbeService
from mathfax_agent.service.project_service import SERVER_DIR, ProjectStore
from mathfax_agent.service.run_manager import RunManager
from mathfax_agent.service.sse_v2 import SSE_HEADERS, EventBroker

log = logging.getLogger("mathfax.web")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_TAG = re.compile(r"@project:([A-Za-z0-9_\-]*)")
_PROJECT_ID = re.compile(r"p-[0-9a-f]{10}")


def _error(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "detail": detail, **extra})


def _request_parts(payload: dict[str, Any], max_run_usd: float) -> tuple[str, dict[str, Any], str | None]:
    """Directive, composer fields and parent project. An @project tag names the parent and is not part of the text."""
    directive = directive_text(payload.get("directive"))
    parent = payload.get("parent_id")
    if parent is not None and not isinstance(parent, str):
        raise ServiceError(400, "BAD_REQUEST", "parent_id must be a string")
    tags = sorted(set(_TAG.findall(directive)))
    if len(tags) > 1:
        raise ServiceError(400, "BAD_REQUEST", "use one @project:<id> tag per request")
    if tags:
        if not _PROJECT_ID.fullmatch(tags[0]):
            raise not_found("project")
        parent, directive = tags[0], _TAG.sub("", directive).strip()
    return directive, composer_fields(payload.get("fields"), max_run_usd), parent


def create_app(config: ServerConfig, *, allowed_hosts: tuple[str, ...] = ()) -> FastAPI:
    app = FastAPI(title="Mathfax-Agent Workspace", docs_url=None, redoc_url=None, openapi_url=None)
    store = ProjectStore(config.projects_dir)
    broker = EventBroker(store.root / SERVER_DIR / "events.db")
    runs = RunManager(store, config, broker)
    plans, probes, evidence = PlanService(store, runs), ProbeService(store), EvidenceService(store, runs)
    app.state.store, app.state.runs, app.state.broker = store, runs, broker
    hosts = LOCAL_HOSTS | set(allowed_hosts)
    any_host = "0.0.0.0" in hosts or "::" in hosts

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # DNS-rebinding and cross-site request protection: a run spends money, so only this page may ask for one
        host = urlsplit("//" + request.headers.get("host", "")).hostname or ""
        origin = request.headers.get("origin")
        if not any_host and host not in hosts:
            response: Response = _error(403, "HOST_NOT_ALLOWED", "open the workspace through its localhost address")
        elif (request.method not in ("GET", "HEAD", "OPTIONS") and origin
              and urlsplit(origin).netloc != request.headers.get("host")):
            response = _error(403, "CROSS_ORIGIN_BLOCKED", "cross-origin requests are not accepted")
        else:
            try:
                response = await call_next(request)
            except ServiceError as exc:
                response = _error(exc.status, exc.code, runs.scrub(exc.detail), **exc.extra)
            except PreflightRefused as exc:  # a verdict, not a failed request: nothing was created or spent
                response = JSONResponse({
                    "refused": True, "verdict": "INCONCLUSIVE_OPEN_BOUNDARY", "reason_code": "PREFLIGHT_REFUSED",
                    "exit_code": int(exc.exit_code), "detail": runs.scrub(str(exc)), "spent_usd": 0.0})
            except MathfaxError as exc:
                response = _error(409, exc.reason_code, runs.scrub(str(exc)), exit_code=int(exc.exit_code))
            except Exception as exc:  # logged with traceback; the client learns the type and nothing else
                log.exception("unhandled error on %s %s", request.method, request.url.path)
                response = _error(500, "INTERNAL_ERROR", type(exc).__name__)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/api/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache"
        return response

    # ------------------------------------------------------------------ host and projects
    @app.get("/api/v1/capabilities")
    def capabilities() -> dict[str, Any]:
        return evidence.capabilities()

    @app.get("/api/v1/projects")
    def projects(trashed: bool = False) -> list[dict[str, Any]]:
        return store.list(trashed=trashed)

    @app.get("/api/v1/projects/{project_id}")
    def project(project_id: str) -> dict[str, Any]:
        return store.get(project_id)

    @app.delete("/api/v1/projects/{project_id}")
    def trash(project_id: str) -> dict[str, Any]:
        return store.trash(project_id)

    @app.post("/api/v1/projects/{project_id}/restore")
    def restore(project_id: str) -> dict[str, Any]:
        return store.restore(project_id)

    @app.get("/api/v1/projects/{project_id}/summary")
    def summary(project_id: str) -> dict[str, Any]:
        return store.summary(project_id)

    @app.get("/api/v1/projects/{project_id}/log")
    def processing_log(project_id: str) -> list[dict[str, Any]]:
        """Every recorded step of the project's runs, with the same (run_id, id) pairs the stream uses."""
        return [{**e.data, "run_id": e.run_id, "id": e.event_id}
                for run in store.read(project_id)["runs"] for e in broker.replay_since(run["run_id"])
                if e.event_type == "step_log"]

    # ------------------------------------------------------------------ evidence
    @app.get("/api/v1/projects/{project_id}/dossier")
    def dossier(project_id: str) -> dict[str, Any]:
        return evidence.dossier(project_id)

    @app.get("/api/v1/projects/{project_id}/spec")
    def get_spec(project_id: str) -> dict[str, Any]:
        return evidence.spec(project_id)

    @app.post("/api/v1/projects/{project_id}/spec")
    def make_spec(project_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return evidence.make_spec(project_id, commentary=(payload or {}).get("commentary") is True)

    @app.get("/api/v1/projects/{project_id}/frontier")
    def frontier(project_id: str) -> dict[str, Any]:
        return evidence.frontier(project_id)

    @app.post("/api/v1/projects/{project_id}/probe")
    def probe(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return probes.probe(project_id, payload)

    @app.post("/api/v1/projects/{project_id}/audit")
    def audit(project_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return evidence.audit(project_id, replay=(payload or {}).get("replay", True) is not False)

    @app.get("/api/v1/projects/{project_id}/export/bundle")
    def export_bundle(project_id: str) -> Response:
        return _download(evidence.bundle(project_id), "application/zip", f"{project_id}_audit_bundle.zip")

    @app.get("/api/v1/projects/{project_id}/export/mathir")
    def export_mathir(project_id: str) -> Response:
        return JSONResponse(evidence.mathir(project_id),
                            headers={"Content-Disposition": f'attachment; filename="{project_id}_mathir.json"'})

    @app.get("/api/v1/projects/{project_id}/export/lean")
    def export_lean(project_id: str) -> Response:
        return _download(evidence.lean_target(project_id).encode("utf-8"), "text/plain; charset=utf-8",
                         f"{project_id}_lean_target.lean")

    # ------------------------------------------------------------------ planning and runs
    @app.post("/api/v1/plan")
    def plan(payload: dict[str, Any]) -> dict[str, Any]:
        return plans.plan(*_request_parts(payload, config.max_run_usd))

    @app.get("/api/v1/plan/{project_id}")
    def plan_card(project_id: str) -> dict[str, Any]:
        return plans.card(project_id)

    @app.post("/api/v1/plan/{project_id}/invalidate")
    def invalidate_plan(project_id: str) -> dict[str, Any]:
        return plans.invalidate(project_id)

    def approve(project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        directive, fields, _ = _request_parts(payload, config.max_run_usd)
        return runs.approve(project_id, directive, fields, payload.get("spec_digest"),
                            payload.get("assumptions_digest"))

    @app.post("/api/v1/runs", status_code=202)
    def start_run(payload: dict[str, Any]) -> dict[str, Any]:
        """Without `project_id`: formalise and stop at the approval checkpoint. With it: approve and search."""
        project_id = payload.get("project_id")
        if project_id is not None:
            return approve(str(project_id), payload)
        return runs.start(*_request_parts(payload, config.max_run_usd))

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        return runs.get(run_id)

    @app.post("/api/v1/runs/{run_id}/approve", status_code=202)
    def approve_run(run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return approve(runs.project_of(run_id), payload)

    @app.post("/api/v1/runs/{run_id}/pause", status_code=202)
    def pause(run_id: str) -> dict[str, Any]:
        return runs.signal(run_id, "PAUSE")

    @app.post("/api/v1/runs/{run_id}/stop", status_code=202)
    def stop(run_id: str) -> dict[str, Any]:
        return runs.signal(run_id, "STOP")

    @app.post("/api/v1/runs/{run_id}/resume", status_code=202)
    def resume(run_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        return runs.resume(runs.project_of(run_id), body.get("budget_usd"),
                           confirm_increase=body.get("confirm_cap_increase") is True)

    @app.get("/api/v1/runs/{run_id}/events")
    def events(run_id: str, last_event_id: str | None = Header(default=None, alias="Last-Event-ID")) -> Response:
        if not broker.has_run(run_id):
            return _error(404, "NOT_FOUND", "run was not found")
        cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
        return StreamingResponse(broker.stream(run_id, cursor, is_alive=lambda: runs.is_alive(run_id)),
                                 headers=SSE_HEADERS, media_type="text/event-stream")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.ico", media_type="image/x-icon")

    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True, check_dir=False), name="static")
    return app


def _download(data: bytes, media_type: str, filename: str) -> Response:
    return Response(content=data, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
