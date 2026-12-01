"""Transport parity through the native host; no alternative model/run loop."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from chrys.foundation.models.session_surface import SessionSurface
from chrys.kernel import Content, Message
from chrys.kernel.middleware import ChatContext
from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.config import load_brief_options
from compass.adapters.icode.delivery import CompassBriefDeliveryMiddleware
from tests.integration.compass.support import ROOT_TASK, MaintenanceProbe, host_for, read, update
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import brief, runtime_for
from tests.integration.compass.test_unified_delivery import briefs


def configure(tmp_path, monkeypatch, mode):
    (tmp_path / "compass.json").write_text(json.dumps({"delivery_mode": mode}))
    monkeypatch.setattr("compass.adapters.icode.config.conventional_config_dir", lambda: tmp_path)


def tool_briefs(messages):
    return [
        str(c.result).split("\n\n[Compass Brief ", 1)[1]
        for m in messages
        for c in m.contents
        if c.type == "function_result" and "\n\n[Compass Brief " in str(c.result)
    ]


@pytest.mark.parametrize("mode", ["injection", "tool"])
def test_delivery_mode_config(tmp_path, mode):
    assert load_brief_options(tmp_path)["delivery_mode"] == "injection"
    (tmp_path / "compass.json").write_text(json.dumps({"delivery_mode": mode}))
    assert load_brief_options(tmp_path)["delivery_mode"] == mode


@pytest.mark.parametrize("mode", [None, True, "auto", [], {}])
def test_invalid_delivery_mode_is_rejected(tmp_path, mode):
    (tmp_path / "compass.json").write_text(json.dumps({"delivery_mode": mode}))
    with pytest.raises(ValueError, match="delivery_mode"):
        load_brief_options(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["injection", "tool"])
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
@pytest.mark.parametrize("stream", [False, True])
async def test_automatic_delivery_uses_only_selected_transport_and_retains_history(
    tmp_path, monkeypatch, mode, surface, stream
):
    configure(tmp_path, monkeypatch, mode)
    host, client, probe, _, _ = await host_for(
        tmp_path, monkeypatch, [read()] * 5 + [MockResponse(text="done")], surface=surface, stream=stream
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        gate = runtime_for(host).gate
        first, later = client.call_history[4][0], client.call_history[5][0]
        visible = briefs if mode == "injection" else tool_briefs
        other = tool_briefs if mode == "injection" else briefs
        assert len(visible(first)) == 1 and ROOT_TASK in visible(first)[0]
        assert visible(later) == visible(first)
        assert not other(later)
        history = host.engine.current.require_loaded().bindings.backend.history_state
        assert visible(history["messages"]) == visible(first)
        assert len(probe.extractions) == 1 and len(probe.prompts) == 3
        assert len(client.call_history) == 6
        assert gate.pending_brief()["sequence"] == 2  # Final maintenance waits; no false delivery.
        assert all("[Compass Brief" not in e.excerpt for e in gate.session.evidence.snapshot())
        if mode == "tool":
            returned = [str(c.result) for m in first for c in m.contents if c.type == "function_result"]
            assert any(s.startswith("def f(items): return list(items)\n\n[Compass Brief") for s in returned)
    finally:
        await host.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_explicit_update_and_retry_deliver_tool_brief_once(tmp_path, monkeypatch, stream):
    configure(tmp_path, monkeypatch, "tool")
    host, client, probe, _, _ = await host_for(
        tmp_path, monkeypatch, [update(), brief(), MockResponse(text="done")], failures={2}, stream=stream
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        assert len(probe.extractions) == 1
        assert len(tool_briefs(client.call_history[-1][0])) == 1
        assert not briefs(client.call_history[-1][0])
        assert runtime_for(host).gate.pending_brief() is None
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_tool_transport_waits_for_complete_actual_request_and_can_retry(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="one")
    delivery = CompassBriefDeliveryMiddleware(gate, lambda: origin, mode="tool")
    delivery.bind(SimpleNamespace(middleware=[]))  # No InjectionMiddleware needed.
    try:
        offered = await asyncio.gather(delivery.tool_result("original"), delivery.tool_result("parallel"))
        assert sum(x is not None for x in offered) == 1
        full = next(x for x in offered if x is not None)
        assert gate.pending_brief()  # Returning text alone is not delivery.
        for text in [full[:-20], full]:
            message = Message("tool", contents=[Content.from_function_result(call_id="r1", result=text)])
            context = ChatContext(None, [message], {})

            async def send(context=context):
                for observer in context.request_message_observers:
                    observer(context.messages)

            await delivery.process(context, send)
            assert bool(gate.pending_brief()) == (text != full)
            if text != full:
                assert await delivery.tool_result("retry") is not None
        assert await delivery.tool_result("unchanged") is None
    finally:
        await gate.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [("tool", "injection"), ("injection", "tool")])
async def test_restart_switch_keeps_acknowledged_history_without_duplicates(tmp_path, monkeypatch, first, second):
    configure(tmp_path, monkeypatch, first)
    host, client, _, _, _ = await host_for(tmp_path, monkeypatch, [update(), MockResponse(text="done")])
    await host.run_until_final(ROOT_TASK, timeout=10)
    session_id = host.engine.session_id
    old_texts = briefs(client.call_history[-1][0]) + tool_briefs(client.call_history[-1][0])
    await host.shutdown()
    configure(tmp_path, monkeypatch, second)
    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [read(), MockResponse(text="done")], session_id=session_id
    )
    try:
        await host.run_until_final("Continue checking", timeout=10)
        texts = briefs(client.call_history[-1][0]) + tool_briefs(client.call_history[-1][0])
        assert all(texts.count(t) == 1 for t in old_texts)
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_tool_mode_waits_for_a_tool_and_recovers_from_pre_request_failure(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="one")
    delivery = CompassBriefDeliveryMiddleware(gate, lambda: origin, mode="tool")
    context = ChatContext(None, [], {})
    try:

        async def no_tool_request():
            for observer in context.request_message_observers:
                observer(context.messages)

        await delivery.process(context, no_tool_request)
        assert not context.messages
        assert gate.pending_brief()
        assert await delivery.tool_result("original") is not None

        async def fail_before_request():
            raise RuntimeError("request preparation failed")

        with pytest.raises(RuntimeError, match="preparation failed"):
            await delivery.process(ChatContext(None, [], {}), fail_before_request)
        assert gate.pending_brief()
        assert await delivery.tool_result("retry") is not None
        origin.kind = "subagent"
        assert await delivery.tool_result("subagent") is None
    finally:
        await gate.aclose()
