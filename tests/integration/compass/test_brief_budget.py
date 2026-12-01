"""Budget automatic delivery without discarding stored requirements or failures."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from chrys.foundation.models.session_surface import SessionSurface
from chrys.kernel.middleware import ChatContext
from chrys.service.agent_middleware.injection import InjectionMiddleware
from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.config import load_brief_budget
from compass.adapters.icode.delivery import CompassBriefDeliveryMiddleware
from compass.briefing.budget import delivery_body
from compass.session import CompassSession
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.support import ROOT_TASK, MaintenanceProbe, host_for, update
from tests.integration.compass.test_failure_review import case
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import runtime_for
from tests.integration.compass.test_unified_delivery import briefs


def test_config_default_custom_and_unlimited(tmp_path, monkeypatch):
    monkeypatch.setenv("CHRYS_CONFIG_DIR", str(tmp_path))
    assert load_brief_budget() == 15000
    for config, expected in [({}, 15000), ({"brief_budget_chars": 20000}, 20000), ({"brief_budget_chars": None}, None)]:
        (tmp_path / "compass.json").write_text(json.dumps(config))
        assert load_brief_budget() == expected


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "[]",
        '{"brief_budget": 15000}',
        '{"brief_budget_chars": true}',
        '{"brief_budget_chars": 999}',
        '{"brief_budget_chars": "15000"}',
    ],
)
def test_invalid_config_is_not_silently_unlimited(tmp_path, raw):
    (tmp_path / "compass.json").write_text(raw)
    with pytest.raises(ValueError):
        load_brief_budget(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [14999, 15000, 15001])
async def test_threshold_keeps_complete_body_until_exceeded(tmp_path, monkeypatch, length):
    gate = new_gate(tmp_path, MaintenanceProbe())
    try:
        session = await gate.ready()
        full = "完整" * (length // 2) + "X" * (length % 2)
        monkeypatch.setattr(session, "brief_for_request", lambda: full)
        before = session.contribute_session_state()
        body, original, actions = delivery_body(session, 15000)
        assert original == length
        if length <= 15000:
            assert body == full and actions == ()
        else:
            assert len(body) <= 15000 and "Brief compressed" in body
            assert actions[0] == "brief_budget_exceeded"
        assert session.contribute_session_state() == before
        assert delivery_body(session, None) == (full, length, ())
    finally:
        await gate.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("budget,count", [(1000, 1), (15000, 1), (15000, 2000)])
async def test_failure_history_is_queryable_without_being_appended_to_delivery(tmp_path, monkeypatch, budget, count):
    gate = new_gate(tmp_path, MaintenanceProbe())
    try:
        session = await gate.ready()
        snapshot, evidence = case()
        failures = tuple(
            replace(evidence[0], sequence=i + 1, excerpt="original failed assertion\n" * 1000) for i in range(count)
        )
        monkeypatch.setattr(session.claims, "snapshot", lambda: snapshot)
        monkeypatch.setattr(session.evidence, "snapshot", lambda: failures)
        monkeypatch.setattr(session, "brief_for_request", lambda: "short brief")
        body, original, actions = delivery_body(session, budget)
        assert len(body) <= budget
        assert bool(actions) == (original > budget)
        if count == 1:
            assert original < 1000 and not actions
        assert body == "short brief" and original == len(body)
        assert "Failure review" not in body
        result = json.loads(await gate.inspect(["failure_review"]))["failure_review"]
        assert len(result) == count
        assert result[-1]["original_output"] == failures[-1].excerpt
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_restored_budget_reprojects_before_request_without_model_call(tmp_path):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    session = await gate.ready()
    goal = GoalState("Goal", (GoalConclusion("Required behavior " * 2000, tag="criteria"),))
    await session.goals.replace(goal)
    gate.save()
    gate.queue_brief(session)
    before = gate.latest_brief()
    assert len(before["body"]) > 15000
    gate.save()
    await gate.aclose()
    restored = new_gate(tmp_path, probe)
    restored.brief_budget_chars = 15000
    try:
        middleware = CompassBriefDeliveryMiddleware(
            restored, lambda: SimpleNamespace(kind="turn", session_id="test"), InjectionMiddleware()
        )
        context = ChatContext(None, [], {})

        async def send():
            for observer in context.request_message_observers:
                observer(context.messages)

        await middleware.process(context, send)
        latest = restored.latest_brief()
        assert len(latest["body"]) <= 15000
        assert latest["sequence"] == before["sequence"] + 1
        assert briefs(context.messages) == [latest["text"]]
        assert restored.pending_brief() is None
        assert not probe.prompts
        assert restored.session.goals.snapshot() == goal
        restored.brief_budget_chars = None
        expanded = await restored.prepare_brief_for_request()
        assert expanded["body"] == before["body"]
    finally:
        await restored.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
@pytest.mark.parametrize("limit", [15000, 2000, None])
async def test_both_native_surfaces_use_configured_budget(tmp_path, monkeypatch, surface, limit):
    monkeypatch.setenv("CHRYS_CONFIG_DIR", str(tmp_path))
    if limit != 15000:
        (tmp_path / "compass.json").write_text(json.dumps({"brief_budget_chars": limit}))
    original = CompassSession.brief_for_request
    monkeypatch.setattr(CompassSession, "brief_for_request", lambda self: original(self) + " long detail" * 2000)
    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [update(), MockResponse(text="done")], surface=surface
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        gate = runtime_for(host).gate
        assert gate.brief_budget_chars == limit
        brief = gate.latest_brief()
        assert brief["uncompressed_chars"] > 15000
        assert bool(brief["compression_actions"]) == (limit is not None)
        assert briefs(client.call_history[-1][0]) == [brief["text"]]
        assert limit is None or len(brief["body"]) <= limit
    finally:
        await host.shutdown()
