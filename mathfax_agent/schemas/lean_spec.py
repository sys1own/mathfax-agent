"""Lean target specification (tag 0x02) and the sealed INIT_LOCK (tag 0x07)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class LeanTargetSpec(BaseModel):
    """The raw Lean 4 source that is the sole ground truth for every Tier-1 verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    namespace: str
    source: str
    primal_goal: str
    dual_goal: str
    parametric_goal: str | None = None


class InitLock(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    spec_seal: str
    lean_target_seal: str
    audit_seal: str
    human_approved: bool
    lean_toolchain: str
