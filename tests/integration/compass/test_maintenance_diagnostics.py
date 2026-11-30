"""Durable, correlated native maintenance diagnostics without credentials."""

import asyncio
import json
import stat
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from chrys.service.profiles.models.schema import ModelProfile
from compass.adapters.icode import interactive_model
from compass.adapters.icode.diagnostics import MaintenanceDiagnostics
from compass.adapters.icode.interactive_model import SelectedModel
from compass.adapters.icode.storage import Artifacts
from compass.events import ClaimsUpdated, MaintenanceFailed
from compass.gate.controller import CompassGate
from compass.model_calls.diagnostics import maintenance_id
from compass.model_calls.policy import CallSettings, structured_call
from tests.integration.compass.support import ROOT_TASK
from tests.integration.compass.test_automatic_maintenance import observation
from tests.integration.compass.test_partial_maintenance import PartialProbe


def records(directory, pattern):
    return sorted(
        (json.loads(path.read_text()) for path in (directory / "diagnostics").glob(pattern)),
        key=lambda record: record["recorded_at"],
    )


@pytest.mark.asyncio
async def test_owner_only_diagnostics_redact_credentials_and_do_not_block_on_write_error(tmp_path, monkeypatch):
    secret = 'secret-"token\\value'
    diagnostics = MaintenanceDiagnostics(tmp_path, lambda: {"cursor": 12, "echo": secret}, (secret, "header-secret"))
    token = maintenance_id.set("window-1")
    try:
        call = diagnostics.begin(user_prompt=secret + " header-secret")
        diagnostics.response(call, text=secret, finish_reason="stop")
        await diagnostics.publish(MaintenanceFailed(error="commit", detail={"message": secret}))
        await diagnostics.publish(ClaimsUpdated())
    finally:
        maintenance_id.reset(token)
    paths = list((tmp_path / "diagnostics").rglob("*.json"))
    assert len(paths) == 4
    for path in paths:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        raw = path.read_text()
        assert "secret-" not in raw and "header-secret" not in raw
        assert json.loads(raw)["maintenance_id"] == "window-1"
    assert records(tmp_path, "*/request.json")[0]["state_before"]["cursor"] == 12

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(Artifacts, "write_text", fail)
    diagnostics.begin(user_prompt="safe")
    await diagnostics.publish(MaintenanceFailed(error="schema"))
    assert diagnostics.write_failures == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["timeout", "length", "exception"])
async def test_provider_failures_keep_request_and_raw_result(tmp_path, monkeypatch, outcome):
    diagnostics = MaintenanceDiagnostics(tmp_path, lambda: {"cursor": 0})
    model = SelectedModel(
        ModelProfile(id="test", name="Test", provider="mock", model_id="mock"), diagnostics=diagnostics
    )
    model.client = object()

    async def response(*args, **kwargs):
        if outcome == "timeout":
            await asyncio.Event().wait()
        if outcome == "exception":
            raise ConnectionError("transport closed")
        return SimpleNamespace(text='{"unfinished":', finish_reason="length", usage_details={"input_tokens": 17})

    monkeypatch.setattr(interactive_model, "get_final_response", response)
    with pytest.raises((TimeoutError, RuntimeError, ConnectionError)):
        await model.complete(
            system_prompt="rules",
            user_prompt="input",
            response_schema={"type": "object"},
            max_output_tokens=17,
            timeout_seconds=0.01,
        )
    request = records(tmp_path, "*/request.json")[0]
    reply = records(tmp_path, "*/response.json")[0]
    assert request["call_id"] == reply["call_id"]
    assert "rules" in request["request"]["system_prompt"]
    if outcome == "length":
        assert reply["text"] == '{"unfinished":' and reply["finish_reason"] == "length"
    else:
        assert reply["error_type"] == ("TimeoutError" if outcome == "timeout" else "ConnectionError")


@pytest.mark.asyncio
async def test_schema_repair_calls_have_distinct_ids_in_same_window(tmp_path, monkeypatch):
    from compass.model_calls.policy import ResponseSchemaError

    diagnostics = MaintenanceDiagnostics(tmp_path, dict)
    model = SelectedModel(
        ModelProfile(id="test", name="Test", provider="mock", model_id="mock"), diagnostics=diagnostics
    )
    model.client = object()
    replies = iter(["bad schema", '{"ok": true}'])

    async def response(*args, **kwargs):
        return SimpleNamespace(text=next(replies), finish_reason="stop", usage_details={})

    monkeypatch.setattr(interactive_model, "get_final_response", response)

    def parse(reply):
        if reply.text == "bad schema":
            raise ResponseSchemaError("response", "object")
        return json.loads(reply.text)

    token = maintenance_id.set("window-retry")
    try:
        result = await structured_call(
            model, system_prompt="rules", user_prompt="input", response_schema={}, parse=parse, settings=CallSettings()
        )
    finally:
        maintenance_id.reset(token)
    assert result == {"ok": True}
    requests = records(tmp_path, "*/request.json")
    assert len(requests) == 2
    assert len({r["call_id"] for r in requests}) == 2
    assert {r["maintenance_id"] for r in requests} == {"window-retry"}
    assert len(records(tmp_path, "*/response.json")) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_json", [False, True])
async def test_gate_records_correlated_before_after_state_and_rejection(tmp_path, monkeypatch, bad_json):
    gate = None

    def snapshot():
        session = gate.session
        return {"core": session.contribute_session_state(), "maintenance": asdict(session.maintenance_status())}

    diagnostics = MaintenanceDiagnostics(tmp_path, snapshot)
    model = SelectedModel(
        ModelProfile(id="test", name="Test", provider="mock", model_id="mock"), diagnostics=diagnostics
    )
    model.client = object()
    probe = PartialProbe()

    async def response(client, messages, **kwargs):
        system = messages[0].text
        schema = json.loads(system.split("Return a JSON object matching this schema:\n", 1)[1])
        reply = await probe.complete(
            system_prompt=system,
            user_prompt=messages[1].text,
            response_schema=schema,
            max_output_tokens=10000,
            timeout_seconds=30,
        )
        text = "{}" if bad_json and schema["title"] == "ClaimMaintenanceDelta" else reply.text
        return SimpleNamespace(text=text, finish_reason="stop", usage_details={})

    monkeypatch.setattr(interactive_model, "get_final_response", response)
    gate = CompassGate(
        model=model, artifacts=Artifacts(), directory=tmp_path, cwd=tmp_path, session_id="test", events=diagnostics
    )
    gate.bind()
    gate.capture_user_input("1", ROOT_TASK)
    gate.observe(observation(tmp_path, test=True))
    outcome = await gate.update_brief()
    requests = [r for r in records(tmp_path, "*/request.json") if r["maintenance_id"]]
    events = records(tmp_path, "events/*.json")
    assert requests and events
    window = requests[-1]["maintenance_id"]
    matched = [event for event in events if event["maintenance_id"] == window]
    assert matched
    state = requests[0]["state_before"]["core"]["compass_brief"]["claims"]["state"]
    assert state["processed_evidence_seq"] == 0
    if bad_json:
        assert outcome["processed_evidence_seq"] == 0
        assert any(event["event_type"] == "MaintenanceFailed" for event in matched)
        assert len(requests) == 2
    else:
        assert outcome["processed_evidence_seq"] == 1
        assert outcome["maintenance_error"] == "partial_delta"
        committed = [e for e in matched if e["event_type"] == "ClaimsUpdated"][-1]
        assert committed["event"]["rejected_operations"][0]["operation"] == "requirement_coverage"
        assert committed["state_after"]["core"]["compass_brief"]["claims"]["state"]["processed_evidence_seq"] == 1
    assert maintenance_id.get() is None


@pytest.mark.asyncio
async def test_client_initialization_failure_is_also_diagnosable(tmp_path, monkeypatch):
    diagnostics = MaintenanceDiagnostics(tmp_path, lambda: {"cursor": 3}, ("secret-key",))
    model = SelectedModel(
        ModelProfile(id="test", name="Test", provider="mock", model_id="mock"), diagnostics=diagnostics
    )

    async def fail(profile):
        raise RuntimeError("cannot create client secret-key")

    monkeypatch.setattr(interactive_model, "create_client", fail)
    with pytest.raises(RuntimeError):
        await model.complete(
            system_prompt="rules", user_prompt="input", response_schema={}, max_output_tokens=10, timeout_seconds=1
        )
    reply = records(tmp_path, "*/response.json")[0]
    assert reply["error_type"] == "RuntimeError"
    assert reply["error_message"] == "cannot create client [REDACTED]"
    assert len(records(tmp_path, "*/request.json")) == 1
