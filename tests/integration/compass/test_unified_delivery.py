"""Native TUI/CLI parity, durable delivery and no alternative evaluation harness."""

from types import SimpleNamespace

import pytest

from chrys.foundation.models.session_surface import SessionSurface
from chrys.kernel import Message
from chrys.kernel.middleware import ChatContext
from chrys.service.agent_middleware.injection import InjectionMiddleware
from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.delivery import CompassBriefDeliveryMiddleware
from compass.gate.controller import STATE
from tests.integration.compass.support import FOLLOWUP, ROOT_TASK, MaintenanceProbe, host_for, read, update
from tests.integration.compass.test_automatic_maintenance import observation
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import runtime_for


def briefs(messages):
    return [c.text for m in messages for c in m.contents if c.type == "text" and c.text.startswith("[Compass Brief ")]


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("stored", [False, True])
async def test_native_surfaces_deliver_full_automatic_brief_before_next_request(
    tmp_path, monkeypatch, surface, stream, stored
):
    host, client, probe, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [read()] * 5 + [MockResponse(text="done")],
        surface=surface,
        stream=stream,
        stored=stored,
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        gate = runtime_for(host).gate
        payloads = briefs(client.call_history[4][0])
        assert len(payloads) == 1 and ROOT_TASK in payloads[0]
        assert "Goal:" in payloads[0]
        assert all(
            "[Goal & Claims" not in str(c.result)
            for m in client.call_history[4][0]
            for c in m.contents
            if c.type == "function_result"
        )
        assert len(probe.extractions) == 1 and len(probe.prompts) == 3
        assert len(client.call_history) == 6  # no extra finishing turn
        delivery = gate.state()[STATE]["delivery"]
        assert delivery["requested_sequence"] == 1
        assert gate.pending_brief()["sequence"] == 2  # turn-end snapshot saved, never falsely delivered
        assert briefs(client.call_history[5][0]) == payloads  # retained once in live history
        history = host.engine.current.require_loaded().bindings.backend.history_state
        assert briefs(history["messages"]) == payloads
        assert any(ROOT_TASK in m.text for m in history["messages"])
        assert len(gate.session.evidence.snapshot()) == 5
        assert all("[Compass Brief" not in e.excerpt for e in gate.session.evidence.snapshot())
    finally:
        await host.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_tool_update_and_retry_use_same_delivery_without_duplicate_or_reextraction(tmp_path, monkeypatch, stream):
    host, client, probe, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), MockResponse(text="done")],
        failures={2},
        stream=stream,
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        gate = runtime_for(host).gate
        assert len(probe.extractions) == 1
        assert gate.pending_brief() is None
        assert len(briefs(client.call_history[-1][0])) == 1
        returned = [c.result for m in client.call_history[-1][0] for c in m.contents if c.type == "function_result"]
        assert any('"requirements_ready"' in str(r) for r in returned)
        assert all("[Goal & Claims" not in str(r) for r in returned)
        # Both failed and retried requests carry the same exact envelope once.
        assert sum("[Compass Brief" in text for text in client.requests[1][0]) == 1
        assert sum("[Compass Brief" in text for text in client.requests[2][0]) == 1
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_outbox_restore_passive_query_and_old_ack_cannot_drop_new_requirement(
    tmp_path,
):
    model = MaintenanceProbe()
    gate = new_gate(tmp_path, model)
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    first = gate.pending_brief()
    await gate.inspect(["goal"])
    assert gate.pending_brief() == first
    await gate.aclose()
    gate = new_gate(tmp_path, model)
    assert gate.pending_brief() == first
    await gate.update_requirements()
    assert gate.pending_brief() == first  # unchanged refresh deduplicates
    gate.capture_user_input("2", FOLLOWUP)
    await gate.update_requirements()
    second = gate.pending_brief()
    assert second["sequence"] > first["sequence"]
    assert FOLLOWUP in second["body"]
    gate.acknowledge_request(first["sequence"])
    assert gate.pending_brief() == second
    gate.acknowledge_request(second["sequence"])
    assert gate.pending_brief() is None
    await gate.aclose()
    restored = new_gate(tmp_path, model)
    assert restored.pending_brief() is None
    await restored.aclose()


@pytest.mark.asyncio
async def test_failed_maintenance_does_not_replace_committed_outbox(tmp_path):
    from compass.ports import ModelReply

    model = MaintenanceProbe()
    gate = new_gate(tmp_path, model)
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    first = gate.pending_brief()

    async def invalid(**kwargs):
        return ModelReply("{}")

    model.complete = invalid
    gate.observe(observation(tmp_path, test=True))
    assert (await gate.update_brief())["maintenance_error"]
    assert gate.pending_brief() == first
    await gate.aclose()


@pytest.mark.asyncio
async def test_continuation_and_missing_payload_never_acknowledge(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    payload = gate.pending_brief()
    delivery = CompassBriefDeliveryMiddleware(
        gate,
        lambda: SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="turn1"),
        InjectionMiddleware(),
    )

    async def noop():
        pass

    context = ChatContext(None, [], {"continuation_token": "poll"})
    await delivery.process(context, noop)
    assert not context.request_message_observers
    assert not context.messages
    context = ChatContext(None, [], {})
    await delivery.process(context, noop)
    for observer in context.request_message_observers:
        observer([])
    assert gate.pending_brief() == payload
    for observer in context.request_message_observers:
        observer([Message("user", [payload["text"]])])
    assert gate.pending_brief() is None
    await gate.aclose()


def test_profile_preserves_native_code_behavior_and_only_enables_compass(tmp_path):
    from importlib.resources import files

    import yaml

    from compass.cli import prepare

    original = yaml.safe_load(files("chrys").joinpath("service/profiles/agents/builtins/Code.yaml").read_text())
    path = prepare(tmp_path)
    profile = yaml.safe_load(path.read_text())
    assert profile["extensions"] == list(dict.fromkeys([*original.get("extensions", []), "compass"]))
    for key in original.keys() - {"id", "name", "extensions"}:
        assert profile[key] == original[key], key
    assert list(tmp_path.rglob("*.yaml")) == [path]  # no model, settings or credential overrides
    with pytest.raises(FileExistsError):
        prepare(tmp_path)


def test_cli_invokes_native_command_with_original_task_and_propagates_exit(tmp_path, monkeypatch):
    from compass import cli

    task = tmp_path / "original task.txt"
    task.write_text("Fix this bug. No Compass-specific instructions.")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=7)

    monkeypatch.setattr(cli.subprocess, "run", run)
    monkeypatch.setenv("CHRYS_CONFIG_DIR", "before")
    assert (
        cli.main(
            [
                "--task",
                str(task),
                "--cwd",
                str(tmp_path),
                "--model",
                "My Model",
                "--icode",
                "/bin/icode",
                "--config-dir",
                str(tmp_path),
            ]
        )
        == 7
    )
    command, options = calls[0]
    assert command == [
        "/bin/icode",
        "run",
        "-a",
        "CompassEval",
        "-m",
        "My Model",
        "-t",
        str(task),
        "-C",
        str(tmp_path),
        "--json",
    ]
    assert options["env"]["CHRYS_CONFIG_DIR"] == str(tmp_path)
    assert not options.get("shell") and not options["check"]
    assert task.read_text() == "Fix this bug. No Compass-specific instructions."
    import os

    assert os.environ["CHRYS_CONFIG_DIR"] == "before"
    source = __import__("inspect").getsource(cli)
    assert "ChrysSessionHost" not in source and "CompassRun" not in source


@pytest.mark.asyncio
async def test_provider_binds_existing_host_injection_without_replacing_callbacks(tmp_path):
    from compass.adapters.icode.information import CompassLLMResponseCaptureMiddleware

    gate = new_gate(tmp_path, MaintenanceProbe())
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="first")
    provider = CompassLLMResponseCaptureMiddleware(SimpleNamespace(gate=gate), lambda: origin)
    delivery = provider.delivery
    injection = InjectionMiddleware()
    registered = {}
    context = SimpleNamespace(extend_middleware=lambda key, value: registered.update({key: value}))
    for turn in ("first", "first", "second"):
        origin.invocation_id = turn
        await provider.before_run(
            agent=SimpleNamespace(middleware=[injection]), session=None, context=context, state=None
        )
        assert registered["compass-brief-delivery"] is delivery
        assert registered[provider.source_id] is provider
        assert delivery.injection is injection
    await gate.aclose()


@pytest.mark.asyncio
async def test_latest_snapshot_uses_host_queue_and_retains_user_steering(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    injection = InjectionMiddleware()  # shared host-owned queue
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="first")
    delivery = CompassBriefDeliveryMiddleware(gate, lambda: origin, injection)
    injection.queue("user steering", injection_id="user-message")
    first = gate.latest_brief()
    gate.capture_user_input("2", FOLLOWUP)
    await gate.update_requirements()
    history = [Message("user", ["user steering"])]
    context = ChatContext(None, history, {})

    async def noop():
        pass

    await delivery.process(context, noop)
    await delivery.process(context, noop)  # repeated pipeline entry adds no duplicate
    assert briefs(context.messages) == [gate.latest_brief()["text"]]
    assert FOLLOWUP in briefs(context.messages)[0]
    assert first["text"] not in briefs(context.messages)
    assert not briefs(history) and history[0].text == "user steering"
    pending = injection.drain_pending()
    assert pending == []
    consumed = injection.drain_consumed_injection_messages()
    assert [m.text for m in consumed] == ["user steering", gate.latest_brief()["text"]]
    await gate.aclose()


@pytest.mark.asyncio
async def test_acknowledged_snapshot_survives_restart_without_redelivery(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    payload = gate.latest_brief()
    gate.acknowledge_request(payload["sequence"])
    await gate.aclose()
    restored = new_gate(tmp_path, MaintenanceProbe())
    assert restored.pending_brief() is None
    assert restored.session is None
    delivery = CompassBriefDeliveryMiddleware(
        restored, lambda: SimpleNamespace(kind="turn", session_id=restored.session_id), InjectionMiddleware()
    )
    history = [Message("user", ["continue"])]
    for _ in range(2):
        context = ChatContext(None, history, {})

        async def send(context=context):
            assert not briefs(context.messages)
            assert not context.request_message_observers
            for observer in context.request_message_observers:
                observer(context.messages)

        await delivery.process(context, send)
        assert not briefs(history)
    assert restored.latest_brief() == payload
    await restored.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("skip", ["child", "other_session", "closed"])
async def test_delivery_does_not_leak_to_other_invocations(tmp_path, skip):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id)
    if skip == "child":
        origin.kind = "subagent"
    elif skip == "other_session":
        origin.session_id = "other"
    else:
        await gate.aclose()
    context = ChatContext(None, [Message("user", ["unrelated request"])], {})

    async def noop():
        pass

    await CompassBriefDeliveryMiddleware(gate, lambda: origin, InjectionMiddleware()).process(context, noop)
    assert not briefs(context.messages)
    assert not context.request_message_observers
    if skip != "closed":
        assert gate.pending_brief() is not None
    await gate.aclose()


def test_cli_missing_inputs_and_native_launch_errors_are_explicit(tmp_path, monkeypatch, capsys):
    from compass import cli

    with pytest.raises(SystemExit) as exc:
        cli.main(["--model", "native"])
    assert exc.value.code == 2
    task = tmp_path / "task"
    task.write_text("Original task")

    def fail(*args, **kwargs):
        raise OSError("private details")

    monkeypatch.setattr(cli.subprocess, "run", fail)
    assert (
        cli.main(
            [
                "--task",
                str(task),
                "--cwd",
                str(tmp_path),
                "--model",
                "native",
                "--icode",
                "/missing/icode",
            ]
        )
        == 1
    )
    assert "private details" not in capsys.readouterr().err


@pytest.mark.asyncio
async def test_restored_outbox_ack_persists_before_lazy_core_load(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    sequence = gate.pending_brief()["sequence"]
    await gate.aclose()
    restored = new_gate(tmp_path, MaintenanceProbe())
    assert restored.session is None
    restored.acknowledge_request(sequence)
    await restored.aclose()
    again = new_gate(tmp_path, MaintenanceProbe())
    assert again.pending_brief() is None
    await again.aclose()


@pytest.mark.asyncio
async def test_only_a_new_update_rearms_delivery_and_unsent_request_stays_pending(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    injection = InjectionMiddleware()
    injection.begin_retry()
    delivery = CompassBriefDeliveryMiddleware(
        gate, lambda: SimpleNamespace(kind="turn", session_id=gate.session_id), injection
    )
    history = [Message("user", ["continue"])]

    async def request(confirm=True):
        context = ChatContext(None, history, {})

        async def send():
            if confirm:
                for observer in context.request_message_observers:
                    observer(context.messages)

        await delivery.process(context, send)
        return briefs(context.messages)

    first = await request(confirm=False)
    assert len(first) == 1 and gate.pending_brief() is not None
    injection.restore_for_retry()
    assert await request() == first
    injection.commit_logical_call()
    assert await request() == []
    await gate.inspect(["goal"])
    assert await request() == []  # reading state is not an update
    await gate.update_requirements()
    assert await request() == []  # unchanged update does not create a new version
    gate.capture_user_input("2", FOLLOWUP)
    await gate.update_requirements()
    second = await request()
    assert len(second) == 1 and FOLLOWUP in second[0] and second != first
    assert await request() == []
    assert not briefs(history)
    await gate.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
async def test_host_restart_retains_exact_brief_once_in_next_request(tmp_path, monkeypatch, surface):
    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [update(), MockResponse(text="done")], surface=surface
    )
    try:
        result = await host.run_until_final(ROOT_TASK, timeout=10)
        original = briefs(client.call_history[-1][0])
        assert len(original) == 1
    finally:
        await host.shutdown()
    restored, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [MockResponse(text="continued")], surface=surface, session_id=result.session_id
    )
    try:
        await restored.run_until_final("Continue checking.", timeout=10)
        assert briefs(client.call_history[0][0]).count(original[0]) == 1
        history = restored.engine.current.require_loaded().bindings.backend.history_state
        assert briefs(history["messages"]).count(original[0]) == 1
    finally:
        await restored.shutdown()


@pytest.mark.asyncio
async def test_new_turn_requeues_unsent_snapshot_after_aborted_attempt(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    origin = SimpleNamespace(kind="turn", session_id=gate.session_id, invocation_id="first")
    injection = InjectionMiddleware()
    delivery = CompassBriefDeliveryMiddleware(gate, lambda: origin, injection)

    async def abort():
        raise ConnectionError("before request boundary")

    injection.begin_retry()
    with pytest.raises(ConnectionError):
        await delivery.process(ChatContext(None, [], {}), abort)
    injection.end_retry()
    assert gate.pending_brief()
    origin.invocation_id = "second"
    context = ChatContext(None, [], {})

    async def send():
        for observer in context.request_message_observers:
            observer(context.messages)

    await delivery.process(context, send)
    assert len(briefs(context.messages)) == 1
    assert gate.pending_brief() is None
    await gate.aclose()
