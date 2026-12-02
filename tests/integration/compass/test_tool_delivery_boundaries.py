"""December 2 review: optional Brief delivery must not damage tool results."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec

import pytest

from chrys.foundation.tool_kinds import set_tool_kind
from chrys.kernel import Content, Message, tool
from chrys.kernel.middleware import ChatContext
from chrys.service.agent_middleware.events import tool_events
from chrys.service.hooks.schema import HookDecision, HooksFile
from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.delivery import CompassBriefDeliveryMiddleware
from compass.adapters.icode.interactive_model import SelectedModel
from compass.gate.controller import STATE
from tests.integration.compass.support import ROOT_TASK, MaintenanceProbe, host_for, read, update
from tests.integration.compass.test_delivery_modes import configure
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import runtime_for
from tests.support.tool_packs import install_tools


@pytest.fixture
async def delivery(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="one")
    try:
        yield CompassBriefDeliveryMiddleware(gate, lambda: origin, mode="tool")
    finally:
        await gate.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("has_pending", [True, False])
async def test_busy_maintenance_does_not_block_tool_with_or_without_pending_brief(delivery, has_pending):
    gate = delivery.gate
    if not has_pending:
        gate.acknowledge_request(gate.pending_brief()["sequence"])
    before = gate.pending_brief()
    async with gate.lock:
        assert await asyncio.wait_for(delivery.tool_result("original result"), 0.5) is None
    assert gate.pending_brief() == before
    assert delivery._queued_sequence is None
    if has_pending:
        assert await delivery.tool_result("later result") == "later result\n\n" + before["text"]


@pytest.mark.asyncio
async def test_reprojection_race_has_internal_timeout_and_later_delivery_can_retry(delivery, monkeypatch):
    gate = delivery.gate
    before = gate.pending_brief()

    async def prepare():
        # Another operation takes the lock after the fast check has passed.
        await gate.lock.acquire()
        return before

    monkeypatch.setattr(gate, "prepare_brief_for_request", prepare)
    try:
        assert await asyncio.wait_for(delivery.tool_result("original"), 2) is None
        assert gate.pending_brief() == before
        assert delivery._queued_sequence is None
    finally:
        gate.lock.release()
    monkeypatch.setattr(gate, "prepare_brief_for_request", AsyncMock(return_value=before))
    assert await delivery.tool_result("retry") == "retry\n\n" + before["text"]


@pytest.mark.asyncio
async def test_external_cancellation_is_not_swallowed(delivery, monkeypatch):
    started = asyncio.Event()
    before = delivery.gate.pending_brief()

    async def prepare():
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(delivery.gate, "prepare_brief_for_request", prepare)
    task = asyncio.create_task(delivery.tool_result("original"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert delivery.gate.pending_brief() == before
    assert delivery._queued_sequence is None


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["complete", "truncated", "header_only", "wrong_identity", "wrong_version"])
async def test_actual_request_requires_complete_current_brief_even_with_suffix(delivery, variant):
    before = delivery.gate.pending_brief()
    full = await delivery.tool_result("original")
    text = {
        "complete": full,
        "truncated": full[:-1],
        "header_only": "original\n\n" + before["text"].splitlines()[0],
        "wrong_identity": full.replace(delivery.gate.session_id, "another-session"),
        "wrong_version": full.replace(f":{before['sequence']}]", f":{before['sequence'] + 1}]", 1),
    }[variant] + "\n\nordinary hook note"
    context = ChatContext(None, [Message("tool", [Content.from_function_result(call_id="t1", result=text)])], {})

    async def send():
        for observer in context.request_message_observers:
            observer(context.messages)

    await delivery.process(context, send)
    if variant == "complete":
        assert delivery.gate.pending_brief() is None
        assert await delivery.tool_result("next") is None
    else:
        assert delivery.gate.pending_brief() == before
        assert await delivery.tool_result("retry") is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("retry", [False, True])
async def test_native_hook_suffix_acknowledges_once_and_persists_one_copy(tmp_path, monkeypatch, stream, retry):
    configure(tmp_path, monkeypatch, "tool")
    monkeypatch.setattr("chrys.service.hooks.loader.load_hooks_dir", lambda _: HooksFile())

    after = create_autospec(
        tool_events.fire_after_tool_hooks, return_value=HookDecision(extra_context=["ordinary hook note"])
    )

    monkeypatch.setattr("chrys.service.agent_middleware.events.tool_events.fire_after_tool_hooks", after)
    host, client, _, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), read(), MockResponse(text="done")],
        stream=stream,
        failures={2} if retry else (),
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        gate = runtime_for(host).gate
        returned = [
            str(c.result) for m in client.call_history[-1][0] for c in m.contents if c.type == "function_result"
        ]
        first = next(text for text in returned if "[Compass Brief " in text)
        brief = first.split("\n\n[Compass Brief ", 1)[1].rsplit("\n\nordinary hook note", 1)[0]
        assert sum(text.count("[Compass Brief " + brief) for text in returned) == 1
        assert any(
            "def f(items): return list(items)" in text and text.endswith("ordinary hook note") for text in returned
        )
        assert gate.state()[STATE]["delivery"]["requested_sequence"] == 1
        history = host.engine.current.require_loaded().bindings.backend.history_state
        assert (
            sum(
                str(c.result).count("[Compass Brief " + brief)
                for m in history["messages"]
                for c in m.contents
                if c.type == "function_result"
            )
            == 1
        )
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_native_parallel_slow_maintenance_preserves_web_result_and_delivers_later(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch, "tool")
    monkeypatch.setattr("chrys.service.hooks.loader.load_hooks_dir", lambda _: HooksFile())
    responses = [
        MockResponse(tool_calls=[("update_compass_requirements", "u1", {}), ("web_fetch", "w1", {})]),
        read(),
        MockResponse(text="done"),
    ]
    host, client, probe, _, _ = await host_for(tmp_path, monkeypatch, responses)
    started = asyncio.Event()

    async def maintain(self, *, system_prompt, user_prompt, response_schema, max_output_tokens, timeout_seconds):
        if response_schema["title"] == "IssueRequirementExtraction":
            started.set()
            await asyncio.sleep(11)  # Exceeds the real host hook's 10-second deadline.
        return await probe.complete(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_schema=response_schema,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
        )

    monkeypatch.setattr(SelectedModel, "complete", maintain)

    @tool
    async def web_fetch() -> str:
        """Return fixed test content without any network request."""
        await started.wait()
        return "Important original web result"

    set_tool_kind(web_fetch, "web_fetch")
    install_tools(monkeypatch, [web_fetch])
    try:
        await host.run_until_final(ROOT_TASK, timeout=30)
        results = [c for m in client.call_history[-1][0] for c in m.contents if c.type == "function_result"]
        web = next(str(c.result) for c in results if c.call_id == "w1")
        assert "Important original web result" in web
        assert not any("withheld" in str(c.result) for c in results)
        assert sum(str(c.result).count("[Compass Brief ") for c in results) == 1
        assert runtime_for(host).gate.state()[STATE]["delivery"]["requested_sequence"] == 1
    finally:
        await host.shutdown()
