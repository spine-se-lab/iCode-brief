"""Plugin-only refresh boundaries: pending work, persistence and real delivery."""

import asyncio
import json

import pytest

from chrys.service.llm.mock import MockResponse
from compass.ports import ModelReply
from tests.integration.compass.support import ROOT_TASK, MaintenanceProbe, host_for, read, update
from tests.integration.compass.test_automatic_maintenance import observation
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import brief, results, runtime_for


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", [1, 3, 4])
async def test_explicit_refresh_drains_short_tail_once_and_restores(tmp_path, tail):
    model = MaintenanceProbe()
    gate = new_gate(tmp_path, model)
    gate.capture_user_input("1", ROOT_TASK)
    for _ in range(4):
        gate.observe(observation(tmp_path))
    await gate.automatic_brief()
    for _ in range(tail):
        gate.observe(observation(tmp_path))
    assert await gate.automatic_brief() is None  # ordinary work remains batched
    before = len(model.prompts)
    outcomes = await asyncio.gather(gate.update_brief(), gate.update_brief())
    assert [outcome["outcome"] for outcome in outcomes] == ["updated", "unchanged"]
    assert outcomes[0]["reason"] == "explicit_refresh"
    assert outcomes[0]["processed_evidence_seq"] == outcomes[0]["latest_evidence_seq"] == 4 + tail
    assert len(model.prompts) == before + 1
    await gate.aclose()
    restored = new_gate(tmp_path, model)
    assert (await restored.update_brief())["outcome"] == "unchanged"
    assert await restored.finish_turn() is None
    assert len(model.prompts) == before + 1


@pytest.mark.asyncio
async def test_failed_flush_retains_cursor_and_explicit_retry_processes_it(tmp_path):
    model = MaintenanceProbe()
    gate = new_gate(tmp_path, model)
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    gate.observe(observation(tmp_path))
    calls = []

    async def invalid(**kwargs):
        calls.append(kwargs)
        return ModelReply("{}")

    model.complete = invalid
    failed = await gate.update_brief()
    assert failed["maintenance_error"]
    assert failed["processed_evidence_seq"] == 0
    assert failed["latest_evidence_seq"] == 1
    attempts = len(calls)
    assert await gate.finish_turn() is None  # don't retry the same failed attempt
    assert len(calls) == attempts
    await gate.aclose()
    model.complete = MaintenanceProbe().complete
    restored = new_gate(tmp_path, model)
    result = await restored.update_brief()
    assert result["processed_evidence_seq"] == 1
    assert not result["maintenance_error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_turn_end_flushes_initialized_tail_without_another_agent_call(tmp_path, monkeypatch, stream):
    host, client, probe, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), read(), MockResponse(text="finished")],
        stream=stream,
    )
    try:
        reply = await host.run_until_final(ROOT_TASK, timeout=10)
        assert reply.text == "finished"
        gate = runtime_for(host).gate
        state = gate.session.claims.snapshot().state
        assert state.processed_evidence_seq == 1 and state.last_maintenance_ok
        assert state.revision == 1
        assert len(client.call_history) == 3
        # There was no next agent request: saved history is NOT a delivery receipt.
        assert all("[Goal & Claims" not in text for text in results(client))
        data = [json.JSONDecoder().raw_decode(p.split("INPUT:\n", 1)[1])[0] for p in probe.prompts if "INPUT:\n" in p]
        assert data[-1]["evidence_delta"][-1]["id"] == "E-001"
        assert any(s["text"] == "finished" for s in data[-1]["agent_statements"])
        # Read the actual durable session into a fresh gate.
        from compass.adapters.icode.storage import Artifacts
        from compass.gate.controller import CompassGate

        restored = CompassGate(
            model=MaintenanceProbe(),
            artifacts=Artifacts(),
            directory=gate.directory,
            cwd=tmp_path,
            session_id=gate.session_id,
        )
        restored.bind()
        assert (await restored.ready()).claims.snapshot().state.processed_evidence_seq == 1
    finally:
        await host.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_explicit_tail_brief_reaches_actual_next_agent_request(tmp_path, monkeypatch, stream):
    host, client, _, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), read(), brief(), MockResponse(text="checked")],
        stream=stream,
    )
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        payload = next(
            json.loads(text)
            for text in results(client)
            if text.startswith('{"outcome"') and "maintenance_error" in json.loads(text)
        )
        assert payload["reason"] == "explicit_refresh"
        assert payload["processed_evidence_seq"] == payload["latest_evidence_seq"] == 1
        from tests.integration.compass.test_unified_delivery import briefs

        assert "Goal:" in briefs(client.call_history[-1][0])[-1]
        assert "brief" not in payload
        assert runtime_for(host).gate.session.claims.snapshot().state.revision == 1
        assert len(client.call_history) == 4
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_turn_end_timeout_does_not_replace_final_response(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from compass.adapters.icode import information
    from compass.gate.controller import CompassGate

    async def blocked(self):
        await asyncio.Event().wait()

    monkeypatch.setattr(CompassGate, "finish_turn", blocked)
    monkeypatch.setattr(information, "asyncio", SimpleNamespace(timeout=lambda seconds: asyncio.timeout(0)))
    host, client, _, _, _ = await host_for(tmp_path, monkeypatch, [MockResponse(text="answer")])
    try:
        assert (await host.run_until_final(ROOT_TASK, timeout=10)).text == "answer"
        assert len(client.call_history) == 1
    finally:
        await host.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["update_brief", "finish_turn"])
async def test_changed_assertion_and_green_run_keep_prior_failed_scope(tmp_path, boundary):
    from compass.evidence.observation import ToolObservation

    task = "Updating a label returns counter 7 when its input counter is 7."
    failure = "test_preserves_counter failed: expected counter 7, observed counter 0."

    class Model(MaintenanceProbe):
        async def complete(self, *, user_prompt, response_schema, **kwargs):
            if response_schema["title"] == "IssueRequirementExtraction":
                return ModelReply(
                    json.dumps(
                        {"requirements": [{"id": "R1", "text": task}], "constraints": [], "signature_changes": []}
                    )
                )
            if response_schema["title"] != "ClaimMaintenanceDelta":
                return await super().complete(user_prompt=user_prompt, response_schema=response_schema, **kwargs)
            data = json.JSONDecoder().raw_decode(user_prompt.split("INPUT:\n", 1)[1])[0]
            self.prompts.append(data)
            item = data["evidence_delta"][-1]
            statement = (
                failure if item["exit_code"] == 1 else "Modified suite passed after changing the expected counter to 0."
            )
            payload = {key: [] for key in response_schema["required"]}
            payload["new_claims"] = [
                {
                    "statement": statement,
                    "kind": "observation",
                    "evidence_refs": [item["id"]],
                    "evidence_digest": statement,
                    "verdict": "supported",
                    "assumes_external_provision": False,
                }
            ]
            payload["requirement_coverage"] = [{"requirement_id": "R1", "covered_by": ["<new:0>"]}]
            return ModelReply(json.dumps(payload))

    model = Model()
    gate = new_gate(tmp_path, model)
    gate.capture_user_input("1", task)
    gate.observe(
        ToolObservation(
            tool_name="shell",
            tool_kind="shell",
            arguments={"command": "python -m pytest tests/test_counter.py"},
            result=failure,
            exit_code=1,
            working_dir=str(tmp_path),
        )
    )
    failed = await gate.update_brief()
    assert failed["processed_evidence_seq"] == 1 and not failed["maintenance_error"]
    edit = {
        "path": "tests/test_counter.py",
        "old_string": "assert result['counter'] == 7",
        "new_string": "assert result['counter'] == 0",
    }
    gate.observe(
        ToolObservation(
            tool_name="edit_file",
            tool_kind="filesystem.write",
            arguments=edit,
            result="edited",
            working_dir=str(tmp_path),
        )
    )
    gate.observe(
        ToolObservation(
            tool_name="shell",
            tool_kind="shell",
            arguments={"command": "python -m pytest tests/test_counter.py"},
            result="1 passed",
            exit_code=0,
            working_dir=str(tmp_path),
        )
    )
    result = await getattr(gate, boundary)()
    assert result["processed_evidence_seq"] == 3 and not result["maintenance_error"]
    assert "Failure review" not in result["brief"]
    assert result["failure_review"][0]["evidence_id"] == "E-001"
    assert "expected counter 7" in result["failure_review"][0]["original_output"]
    assert "a green run alone" in result["completion_review"]
    assert (
        json.loads([p for p in model.prompts if isinstance(p, dict)][-1]["evidence_delta"][0]["action_input"]) == edit
    )
    await gate.aclose()
    restored = new_gate(tmp_path, model)
    text = await restored.inspect(["failure_review"])
    assert "E-001" in text and "expected counter 7" in text
