"""Submission review is advisory, refreshes first, and requires an existing Brief."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from chrys.foundation.models.session_surface import SessionSurface
from chrys.service.llm.mock import MockResponse
from compass.evidence.observation import ToolObservation
from compass.ports import ModelReply
from tests.integration.compass.support import FOLLOWUP, ROOT_TASK, MaintenanceProbe, host_for, read, update
from tests.integration.compass.test_automatic_maintenance import observation
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_partial_maintenance import PartialProbe
from tests.integration.compass.test_tool_interface import results, runtime_for
from tests.integration.compass.test_unified_delivery import briefs


def review():
    return MockResponse(tool_calls=[("review_compass_brief", "review", {})])


@pytest.mark.asyncio
@pytest.mark.parametrize("captured", [False, True])
async def test_no_brief_skips_before_loading_or_maintaining(tmp_path, captured):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    if captured:
        gate.capture_user_input("1", ROOT_TASK)
        gate.observe(observation(tmp_path))
    before = deepcopy(gate.state())
    try:
        result = await gate.review_brief()
        assert result["outcome"] == "skipped" and result["reason"] == "no_brief"
        assert result["advisory_only"]
        assert gate.state() == before and gate.session is None and not probe.prompts
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_review_drains_short_pending_tail_before_reading_review_items(tmp_path, monkeypatch):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    gate.observe(observation(tmp_path))
    original = gate.session.final_review
    seen = []

    def checked():
        seen.append(gate.session.claims.snapshot().state.processed_evidence_seq)
        return original()

    monkeypatch.setattr(gate.session, "final_review", checked)
    try:
        result = await gate.review_brief()
        assert result["outcome"] == "review_ready"
        assert result["processed_evidence_seq"] == result["latest_evidence_seq"] == 1
        assert seen == [1]
        assert result["review_items"] == list(original())
        assert result["brief_sequence"] == gate.latest_brief()["sequence"]
        calls = len(probe.prompts)
        repeated = await gate.review_brief()
        assert repeated == result and len(probe.prompts) == calls
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_review_uses_changed_user_contract_and_survives_restore(tmp_path):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    await gate.aclose()
    restored = new_gate(tmp_path, probe)
    restored.capture_user_input("2", FOLLOWUP)
    try:
        result = await restored.review_brief()
        assert result["outcome"] == "review_ready"
        assert any("R2" in item and FOLLOWUP in item for item in result["review_items"])
        assert FOLLOWUP in restored.latest_brief()["body"]
    finally:
        await restored.aclose()


@pytest.mark.asyncio
async def test_changed_tests_and_later_pass_do_not_remove_failure_review(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    gate.observe(
        replace(
            observation(tmp_path, test=True),
            result="FAILED test_counter.py::test_seven - expected 7, got 0",
            exit_code=1,
        )
    )
    await gate.update_brief()
    gate.observe(
        ToolObservation(
            tool_name="write_file",
            tool_kind="filesystem.write",
            arguments={"path": "test_counter.py"},
            result="assertion changed",
            working_dir=str(tmp_path),
        )
    )
    gate.observe(observation(tmp_path, test=True))
    try:
        result = await gate.review_brief()
        assert result["processed_evidence_seq"] == 3
        assert result["failure_evidence_ids"] == ["E-001"]
        assert "changed expectation" in result["failure_review_guidance"]
        assert "expected 7, got 0" in await gate.inspect(["failure_review"])
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_failed_maintenance_does_not_review_old_brief_as_fresh(tmp_path):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    before = gate.latest_brief()

    async def invalid(**kwargs):
        return ModelReply("{}")

    gate.model.complete = invalid
    gate.observe(observation(tmp_path, test=True))
    try:
        result = await gate.review_brief()
        assert result["outcome"] == "review_incomplete" and result["maintenance_error"]
        assert "review_items" not in result and gate.latest_brief() == before
        assert result["advisory_only"] and "outdated" in result["reminder"]
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_partial_maintenance_reviews_accepted_changes_with_explicit_warning(tmp_path):
    gate = new_gate(tmp_path, PartialProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    gate.observe(observation(tmp_path, test=True))
    try:
        result = await gate.review_brief()
        assert result["outcome"] == "review_incomplete" and result["maintenance_error"] == "partial_delta"
        assert result["processed_evidence_seq"] == 1 and result["pending_maintenance_items"] > 0
        assert "Maintenance is partial" in result["reminder"]
        assert gate.session.claims.snapshot().claims and "Maintenance incomplete" not in gate.latest_brief()["body"]
    finally:
        await gate.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_refresh_exception_is_incomplete_but_cancellation_propagates(tmp_path, monkeypatch, cancel):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()

    async def fail(*args, **kwargs):
        raise asyncio.CancelledError() if cancel else RuntimeError("private diagnostic text")

    monkeypatch.setattr(gate, "_update_brief", fail)
    try:
        if cancel:
            with pytest.raises(asyncio.CancelledError):
                await gate.review_brief()
        else:
            result = await gate.review_brief()
            assert result["outcome"] == "review_incomplete" and result["maintenance_error"] == "RuntimeError"
            assert "private diagnostic text" not in json.dumps(result)
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_empty_review_is_not_a_completion_certificate(tmp_path, monkeypatch):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    monkeypatch.setattr(gate.session, "final_review", lambda: ())
    try:
        result = await gate.review_brief()
        assert result["review_items"] == [] and result["advisory_only"]
        assert "not proof of completion" in result["reminder"]
        assert "does not block submission" in result["reminder"]
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_unprocessed_tail_cannot_be_reported_as_complete_review(tmp_path, monkeypatch):
    gate = new_gate(tmp_path, MaintenanceProbe())
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    gate.observe(observation(tmp_path))

    async def no_progress(**kwargs):
        pass

    monkeypatch.setattr(gate.session, "maintain", no_progress)
    try:
        result = await gate.review_brief()
        assert result["outcome"] == "review_incomplete"
        assert result["pending_evidence_steps"] == 1
        assert "remain unprocessed" in result["reminder"]
    finally:
        await gate.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
@pytest.mark.parametrize("stream", [False, True])
async def test_review_result_and_latest_brief_reach_next_native_request(tmp_path, monkeypatch, surface, stream):
    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [update(), read(), review(), MockResponse(text="done")], surface=surface, stream=stream
    )
    try:
        assert (await host.run_until_final(ROOT_TASK, timeout=10)).text == "done"
        assert len(client.call_history) == 4  # No hidden continuation or second review model.
        result = next(json.loads(text) for text in results(client) if '"review_ready"' in text)
        gate = runtime_for(host).gate
        assert result["advisory_only"] and result["processed_evidence_seq"] == 1
        delivered = briefs(client.call_history[-1][0])
        assert delivered[-1] == gate.latest_brief()["text"]
        assert len(delivered) == len(set(delivered)) == 2  # initial and revised Brief, each once
        assert delivered[0] == briefs(client.call_history[1][0])[0]
        assert len(gate.session.evidence.snapshot()) == 1  # Tool review is not repository evidence.
        first = "\n".join(message.text for message in client.call_history[0][0])
        assert "review_compass_brief()" in first and "no separate update call" in first
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_native_no_brief_returns_skipped_without_model_maintenance(tmp_path, monkeypatch):
    host, client, probe, _, _ = await host_for(tmp_path, monkeypatch, [review(), MockResponse(text="done")])
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        assert any('"reason": "no_brief"' in text for text in results(client))
        assert not probe.prompts and not briefs(client.call_history[-1][0])
    finally:
        await host.shutdown()
