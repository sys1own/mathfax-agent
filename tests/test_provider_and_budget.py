"""DeepSeek client and budget governor against a mock transport: no network, no spend."""

from __future__ import annotations

import json
from typing import get_args

import httpx
import pytest

from mathfax_agent.control.deepseek_provider import DeepSeekProvider, load_pricing
from mathfax_agent.control.formalizer import SYSTEM as AUTOFORMALIZE_SYSTEM
from mathfax_agent.control.llm_two_stage import ProbeRequest
from mathfax_agent.governance.budget_governor import BudgetGovernor, usage_totals
from mathfax_agent.schemas.errors import BudgetExhausted, ConfigError, ProviderError
from mathfax_agent.schemas.mathir import Role, TaskMode
from mathfax_agent.storage.hash_chain import verify_entries
from mathfax_agent.storage.state_db import StateDB

REQUEST = ProbeRequest(system_a="A" * 6000, block_c="C", system_b="B" * 3000, stage_b_suffix="TARGET", cycle=1,
                       focus={})


def transport(script: list[tuple[str, str]], seen: list | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if seen is not None:
            seen.append(body)
        content, finish = script.pop(0)
        chunks = [{"choices": [{"delta": {"content": content}, "finish_reason": finish}]},
                  {"choices": [], "usage": {"prompt_tokens": 2000, "completion_tokens": 100,
                                            "prompt_cache_hit_tokens": 1536}}]
        text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=text)

    return httpx.MockTransport(handle)


def provider(db: StateDB, script, cap: float = 1.0, seen: list | None = None) -> DeepSeekProvider:
    return DeepSeekProvider(BudgetGovernor(db, cap), api_key="test-key", transport=transport(script, seen))


def test_pricing_ships_inside_the_package_and_covers_both_tiers() -> None:
    table = load_pricing()
    assert table.roles == {"reasoning": "deepseek-v4-pro", "fast": "deepseek-flash"}


def test_two_stage_call_settles_cached_tokens_and_is_never_bought_twice(tmp_path) -> None:
    db = StateDB(tmp_path)
    seen: list = []
    response = provider(db, [("analysis PROPOSAL: x", "stop"), ('{"a": 1}', "stop")], seen=seen).propose(REQUEST)
    assert [b["model"] for b in seen] == ["deepseek-v4-pro", "deepseek-flash"]
    assert seen[1]["response_format"] == {"type": "json_object"} and response.raw_proposal == '{"a": 1}'
    totals = usage_totals(db)
    assert totals["calls"] == 2 and totals["cached_tokens"] == 3072 and totals["cache_hit_ratio"] == 0.768
    assert verify_entries(db.billing_entries())[0]
    again = provider(db, []).propose(REQUEST)  # memoised: the mock has no replies left
    assert again.raw_proposal == '{"a": 1}' and usage_totals(db)["settled_usd"] == totals["settled_usd"]


def test_truncated_output_is_billed_then_discarded(tmp_path) -> None:
    db = StateDB(tmp_path)
    client = provider(db, [("partial", "length"), ("partial again", "length")])
    with pytest.raises(ProviderError) as raised:
        client.propose(REQUEST)
    assert raised.value.reason_code == "PROVIDER_TRUNCATED"
    assert usage_totals(db)["calls"] == 2 and db.billing_total_usd() > 0


def test_protected_closing_reserve_blocks_before_dispatch(tmp_path) -> None:
    db = StateDB(tmp_path)
    governor = BudgetGovernor(db, 1.0)
    assert governor.reserve_usd == pytest.approx(0.125)
    assert governor.hold(0.9, role="SEARCH", tier="x", cycle=1) is None
    assert governor.hold(0.9, role="CERTIFY", tier="x", cycle=1) is not None
    seen: list = []
    with pytest.raises(BudgetExhausted):
        provider(db, [], cap=0.001, seen=seen).propose(REQUEST)
    assert not seen


def test_a_hold_left_open_by_a_crash_is_booked_at_worst_case(tmp_path) -> None:
    db = StateDB(tmp_path)
    BudgetGovernor(db, 1.0).hold(0.25, role="SEARCH", tier="x", cycle=1)
    assert BudgetGovernor(db, 1.0).spent_usd == 0.25


def test_missing_key_is_a_configuration_error(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ConfigError):
        DeepSeekProvider(BudgetGovernor(StateDB(tmp_path), 1.0))


def test_autoformalization_prompt_offers_only_values_the_schema_accepts() -> None:
    for literal in (TaskMode, Role):
        assert " | ".join(get_args(literal)) in AUTOFORMALIZE_SYSTEM
    assert "REQUIREMENT" not in AUTOFORMALIZE_SYSTEM and "EXISTENCE |" not in AUTOFORMALIZE_SYSTEM
