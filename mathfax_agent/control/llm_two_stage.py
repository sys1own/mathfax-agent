"""Provider contract for the two-stage probe (reasoning prose, then constrained JSON) and the scripted provider."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from mathfax_agent.governance.budget_governor import ROLE_SEARCH, BudgetGovernor
from mathfax_agent.schemas.errors import BudgetExhausted, ConfigError

CACHE_GRANULARITY_TOKENS = 64
CACHE_MINIMUM_TOKENS = 1024


@dataclass(frozen=True)
class CallUsage:
    model: str
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    cost_usd: float
    finish_reason: str = "stop"


@dataclass(frozen=True)
class ProbeRequest:
    system_a: str  # Block A || Block B: the cacheable prefix
    block_c: str
    system_b: str  # Stage B static schema prefix (Block A_B)
    stage_b_suffix: str
    cycle: int
    role: str = ROLE_SEARCH
    focus: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProbeResponse:
    stage_a_text: str
    raw_proposal: str
    usages: tuple[CallUsage, ...] = ()


class Provider(Protocol):
    name: str

    def propose(self, request: ProbeRequest) -> ProbeResponse: ...

    def repair(self, request: ProbeRequest, bad: str, error: str, *, attempt: int = 1) -> ProbeResponse: ...

    def complete(self, system: str, user: str, *, label: str, max_tokens: int = 900) -> str: ...


def _common_prefix(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def default_move(request: ProbeRequest) -> dict[str, Any]:
    """The generic policy: take the focus node's default action with parameters that escalate on retry."""
    f = request.focus
    attempts = int(f.get("probe_attempts", 0))
    action = f["actions"][0]
    move: dict[str, Any] = {
        "proposal_id": f"c{request.cycle}", "track": f["track"], "action_type": action,
        "target_node_id": f["node_id"], "target_engine": f["engine"],
        "falsifiable_prediction": "the engine returns a certified result or an exact counterexample",
    }
    if action == "CERTIFICATE_ANSATZ_PROBE":
        move["ansatz_monomial_basis_or_multiplier"] = f"multiplier certificate, degree {4 + 2 * attempts}"
    if action == "FINITE_MODEL_SYNTHESIS":
        move["finite_domain_bounds"] = [2, 8 + 2 * attempts]
    return move


class ScriptedProvider:
    """Offline stand-in. `policy(request)` returns a proposal (dict or raw text); the default is generic.

    With a budget and pricing it books modeled costs (chars/3 tokens; prefix cache in 64-token steps above
    1024 tokens) through the same hold/settle path as the live provider.
    """

    name = "scripted"

    def __init__(self, budget: BudgetGovernor | None = None, pricing: Any = None,
                 policy: Callable[[ProbeRequest], Any] | None = None) -> None:
        self.budget, self.pricing = budget, pricing
        self.policy = policy or default_move
        self._previous: dict[str, str] = {}

    def _price(self, model: str, prompt: str, completion: str) -> CallUsage:
        tokens = math.ceil(len(prompt) / 3)
        shared = _common_prefix(self._previous.get(model, ""), prompt) // 3
        cached = shared // CACHE_GRANULARITY_TOKENS * CACHE_GRANULARITY_TOKENS
        cached = cached if cached >= CACHE_MINIMUM_TOKENS else 0
        self._previous[model] = prompt
        produced = math.ceil(len(completion) / 3) + 200
        cost = self.pricing.models[model].compute_usd(tokens, cached, produced) if self.pricing else 0.0
        return CallUsage(model, tokens, cached, produced, cost)

    def _book(self, usages: tuple[CallUsage, ...], request: ProbeRequest) -> None:
        if self.budget is None or self.pricing is None:
            return
        total = sum(u.cost_usd for u in usages)
        hold = self.budget.hold(total, role=request.role, tier="scripted", cycle=request.cycle, label="modeled")
        if hold is None:
            raise BudgetExhausted(f"modeled cycle of ${total:.5f} does not fit under the cap")
        for u in usages:
            self.budget.settle(u.cost_usd, request.role, u.model, request.cycle, hold_id=hold, usage={
                "stage": "modeled", "prompt_tokens": u.prompt_tokens, "cached_tokens": u.cached_tokens,
                "completion_tokens": u.completion_tokens, "modeled": True})
        self.budget.release(hold)

    def _raw(self, request: ProbeRequest) -> str:
        out = self.policy(request)
        return out if isinstance(out, str) else json.dumps(out, sort_keys=True)

    def propose(self, request: ProbeRequest) -> ProbeResponse:
        raw = self._raw(request)
        prose = f"Scripted analysis for cycle {request.cycle}."
        usages = ()
        if self.pricing:
            usages = (self._price(self.pricing.roles["reasoning"], request.system_a + request.block_c, prose * 8),
                      self._price(self.pricing.roles["fast"], request.system_b + prose + request.stage_b_suffix, raw))
        self._book(usages, request)
        return ProbeResponse(prose, raw, usages)

    def repair(self, request: ProbeRequest, bad: str, error: str, *, attempt: int = 1) -> ProbeResponse:
        raw = self._raw(request)
        usages = (self._price(self.pricing.roles["fast"], request.system_b + bad + error, raw),) if self.pricing else ()
        self._book(usages, request)
        return ProbeResponse("", raw, usages)

    def complete(self, system: str, user: str, *, label: str, max_tokens: int = 900) -> str:
        raise ConfigError("the scripted provider cannot formalise natural language; give a MathIR JSON spec")
