"""Server settings and the request fields of the composer."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

from mathfax_agent.composition.engines import finite_model
from mathfax_agent.control.live_pipeline import ProviderFactory
from mathfax_agent.schemas.control_contracts import Paradigm
from mathfax_agent.schemas.mathir import TaskMode
from mathfax_agent.service.errors import ServiceError

MAX_RUN_ENV_VAR = "MATHFAX_WEB_MAX_RUN_USD"
DEFAULT_MAX_RUN_USD = 1.0
MAX_DIRECTIVE_CHARS = 8000
CARRIER_HINTS = {
    "": "", "FINITE": "a finite carrier Fin n", "INTEGERS": "the integers", "RATIONALS": "the rationals",
    "REALS": "the real numbers", "ABSTRACT": "an abstract carrier with an uninterpreted operation",
}


def max_run_usd_from_env() -> float:
    raw = os.environ.get(MAX_RUN_ENV_VAR, "")
    try:
        value = float(raw) if raw else DEFAULT_MAX_RUN_USD
    except ValueError as exc:
        raise ServiceError(500, "CONFIG_ERROR", f"{MAX_RUN_ENV_VAR} is not a number") from exc
    if not math.isfinite(value) or value < 0:
        raise ServiceError(500, "CONFIG_ERROR", f"{MAX_RUN_ENV_VAR} must be zero or more")
    return value


@dataclass
class ServerConfig:
    projects_dir: Path
    provider: str = "deepseek"
    pricing: str | None = None
    max_run_usd: float = field(default_factory=max_run_usd_from_env)
    provider_factory: ProviderFactory | None = None  # tests inject a transport here


def _choice(raw: dict[str, Any], name: str, allowed: tuple[str, ...]) -> str:
    value = raw.get(name) or ""
    if value not in ("", *allowed):
        raise ServiceError(400, "BAD_REQUEST", f"{name} must be empty or one of {', '.join(allowed)}")
    return value


def composer_fields(raw: Any, max_run_usd: float) -> dict[str, Any]:
    """Validate the composer fields and clamp the budget to the server cap. The result is what gets digested."""
    raw = raw or {}
    if not isinstance(raw, dict):
        raise ServiceError(400, "BAD_REQUEST", "fields must be an object")
    budget = raw.get("budget_usd")
    budget = max_run_usd if budget in (None, "") else budget
    if isinstance(budget, bool) or not isinstance(budget, int | float) or not math.isfinite(budget) or budget < 0:
        raise ServiceError(400, "BAD_REQUEST", "budget_usd must be a finite number of US dollars, zero or more")
    depth = raw.get("recon_max_n") or 0
    if type(depth) is not int or not (depth == 0 or 2 <= depth <= finite_model.MAX_ORDER):
        raise ServiceError(400, "BAD_REQUEST", f"recon_max_n must be empty or from 2 to {finite_model.MAX_ORDER}")
    return {
        "task_mode": _choice(raw, "task_mode", get_args(TaskMode)),
        "paradigm_hint": _choice(raw, "paradigm_hint", get_args(Paradigm)),
        "carrier_hint": _choice(raw, "carrier_hint", tuple(k for k in CARRIER_HINTS if k)),
        "recon_max_n": depth,
        "budget_usd": float(min(budget, max_run_usd)),
    }


def directive_text(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ServiceError(400, "BAD_REQUEST", "directive must be a string")
    if len(raw) > MAX_DIRECTIVE_CHARS:
        raise ServiceError(400, "BAD_REQUEST", f"the directive exceeds {MAX_DIRECTIVE_CHARS} characters")
    return raw.strip()
