"""Configurable item excerpts apply only to oversized automatic Briefs."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from chrys.foundation.models.session_surface import SessionSurface
from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.config import load_brief_options
from compass.briefing.budget import delivery_body
from compass.briefing.render import (
    render_active_brief,
    render_active_brief_with_actions,
)
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState
from compass.session import CompassSession
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.support import (
    ROOT_TASK,
    MaintenanceProbe,
    host_for,
    update,
)
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import runtime_for
from tests.integration.compass.test_unified_delivery import briefs

REQUIREMENT = "HEAD_" + "r" * 1000 + "_TAIL"
CLAIM = "HEAD_" + "c" * 1000 + "_TAIL"


def fixture(*, kind="observation", pending=False, many=False):
    claim = ClaimRecord("C-001", CLAIM, kind, "icode", 1)
    snapshot = ClaimSnapshot(ClaimState(active_ids=(claim.id,)), (claim,))
    if pending:
        snapshot = replace(
            snapshot,
            state=replace(
                snapshot.state,
                maintenance_rejections=({"operation": "augment", "payload": {}, "reason": "unknown claim"},),
            ),
        )
    rows = (
        GoalConclusion(REQUIREMENT, tag="criteria"),
        GoalConclusion(REQUIREMENT, tag="constraint"),
    )
    if many:
        rows = tuple(replace(row, content=f"{i} {row.content}") for i in range(50) for row in rows)
    goal = GoalState("Example goal", rows)
    return snapshot, goal


def body_session(snapshot, goal, length):
    return SimpleNamespace(
        claims=SimpleNamespace(snapshot=lambda: snapshot),
        goals=SimpleNamespace(snapshot=lambda: goal),
        evidence=SimpleNamespace(snapshot=lambda: ()),
        brief_for_request=lambda: "完整" * (length // 2) + "X" * (length % 2),
        _current_claims=lambda: snapshot,
        _repo_path=lambda: "",
    )


def excerpts(body):
    requirement = next(line for line in body.splitlines() if " R1:" in line).split(": ", 1)[1]
    constraint = next(line for line in body.splitlines() if " K1:" in line).split(": ", 1)[1]
    claim = next(line for line in body.splitlines() if line.startswith("- C-001")).split("] ", 1)[1].rsplit(" (", 1)[0]
    return requirement, constraint, claim


def test_item_config_defaults_and_partial_override(tmp_path):
    assert load_brief_options(tmp_path) == {
        "delivery_mode": "injection",
        "brief_budget_chars": 15000,
        "requirement_excerpt_chars": 80,
        "claim_excerpt_chars": 160,
    }
    (tmp_path / "compass.json").write_text('{"requirement_excerpt_chars": 200}')
    assert load_brief_options(tmp_path) == {
        "delivery_mode": "injection",
        "brief_budget_chars": 15000,
        "requirement_excerpt_chars": 200,
        "claim_excerpt_chars": 160,
    }


@pytest.mark.parametrize("key", ["requirement_excerpt_chars", "claim_excerpt_chars"])
@pytest.mark.parametrize("value", [None, True, 0, 15, 80.5, "80"])
def test_invalid_item_budget_is_rejected(tmp_path, key, value):
    (tmp_path / "compass.json").write_text(json.dumps({key: value}))
    with pytest.raises(ValueError, match=key):
        load_brief_options(tmp_path)


@pytest.mark.parametrize("length,budget", [(14999, 15000), (15000, 15000), (20000, None)])
def test_item_limits_do_not_shorten_under_threshold_or_unlimited(length, budget):
    session = body_session(*fixture(), length)
    body, original, actions = delivery_body(session, budget, requirement_excerpt_chars=16, claim_excerpt_chars=16)
    assert body == session.brief_for_request() and original == length and not actions


@pytest.mark.parametrize("req_limit,claim_limit", [(80, 160), (32, 48), (200, 320)])
@pytest.mark.parametrize("pending", [False, True])
def test_over_threshold_excerpts_follow_config_including_maintenance_warning(req_limit, claim_limit, pending):
    snapshot, goal = fixture(pending=pending)
    goal = replace(goal, conclusions=goal.conclusions * 10)
    session = body_session(snapshot, goal, 15001)
    body, _, actions = delivery_body(
        session,
        15000,
        requirement_excerpt_chars=req_limit,
        claim_excerpt_chars=claim_limit,
    )
    requirement, constraint, claim = excerpts(body)
    assert len(requirement) == req_limit and len(constraint) == req_limit
    assert len(claim) == claim_limit
    for text in (requirement, constraint, claim):
        assert text.startswith("HEAD_") and text.endswith("_TAIL") and " … " in text
    assert "brief_budget_exceeded" in actions and len(body) <= 15000
    assert session.goals.snapshot().conclusions[0].content == REQUIREMENT
    assert session.claims.snapshot().claims[0].statement == CLAIM


def test_stated_claim_keeps_complete_decision_and_contract_tokens_survive():
    snapshot, goal = fixture(kind="stated")
    token = "important_contract_identifier"
    goal = replace(goal, conclusions=(GoalConclusion(REQUIREMENT + f" `{token}`", tag="criteria"),))
    session = body_session(snapshot, goal, 15001)
    body, _, _ = delivery_body(session, 15000, requirement_excerpt_chars=16, claim_excerpt_chars=16)
    assert CLAIM in body and token in body


def test_compact_fallback_and_priority_claim_use_custom_limits():
    snapshot, goal = fixture(kind="observation", many=True)
    snapshot = replace(snapshot, claims=(replace(snapshot.claims[0], conflicts_with=("C-999",)),))
    body, actions = render_active_brief_with_actions(
        snapshot,
        goal,
        (),
        brief_budget_chars=3000,
        requirement_excerpt_chars=16,
        claim_excerpt_chars=32,
    )
    assert "brief_compacted" in actions and len(body) <= 5000
    assert "HEAD_" + "r" * 20 not in body
    claim_line = next(line for line in body.splitlines() if line.startswith("- C-001"))
    assert len(claim_line.split("] ", 1)[1].rsplit(" (", 1)[0]) == 32
    assert "R50" in body and "K50" in body


@pytest.mark.asyncio
@pytest.mark.parametrize("key,value", [("requirement_excerpt_chars", 200), ("claim_excerpt_chars", 320)])
async def test_item_only_config_change_reprojects_saved_outbox_without_model(tmp_path, key, value):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    session = await gate.ready()
    await session.goals.replace(GoalState("Goal", (GoalConclusion(REQUIREMENT * 20, tag="criteria"),)))
    gate.brief_budget_chars = 15000
    gate.save()
    gate.queue_brief(session)
    before = gate.latest_brief()
    gate.save()
    await gate.aclose()
    restored = new_gate(tmp_path, probe)
    restored.brief_budget_chars = 15000
    setattr(restored, key, value)
    try:
        latest = await restored.prepare_brief_for_request()
        assert latest["sequence"] == before["sequence"] + 1 and latest[key] == value
        assert len(latest["body"]) <= 15000 and not probe.prompts
        assert REQUIREMENT * 20 in await restored.inspect(["R1"])
    finally:
        await restored.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
async def test_native_delivery_reads_item_options_from_same_config(tmp_path, monkeypatch, surface):
    monkeypatch.setenv("CHRYS_CONFIG_DIR", str(tmp_path))
    (tmp_path / "compass.json").write_text(json.dumps({"requirement_excerpt_chars": 32, "claim_excerpt_chars": 48}))
    snapshot, goal = fixture()
    original = CompassSession._current_claims
    snapshot = replace(snapshot, claims=(replace(snapshot.claims[0], statement=CLAIM * 20),))
    monkeypatch.setattr(CompassSession, "_current_claims", lambda self: snapshot)
    monkeypatch.setattr(
        CompassSession,
        "brief_for_request",
        lambda self: render_active_brief(snapshot, goal, ()) + "padding" * 3000,
    )
    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [update(), MockResponse(text="done")], surface=surface
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        gate = runtime_for(host).gate
        latest = gate.latest_brief()
        assert latest["requirement_excerpt_chars"] == 32 and latest["claim_excerpt_chars"] == 48
        delivered = briefs(client.call_history[-1][0])
        assert delivered == [latest["text"]] and len(latest["body"]) <= 15000
        claim_line = next(line for line in delivered[0].splitlines() if line.startswith("- C-001"))
        assert len(claim_line.split("] ", 1)[1].rsplit(" (", 1)[0]) == 48
        assert original(gate.session).claims == ()  # Rendering did not create stored claims.
    finally:
        await host.shutdown()
