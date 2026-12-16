# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Explicit requirement review: complete input, atomic verdicts, persistence and delivery."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from unittest.mock import AsyncMock

import pytest
from icode_compass_bundle.extensions.compass.adapters.model import SelectedModel, requirement_review_settings
from icode_compass_bundle.extensions.compass.adapters.session.storage import Artifacts
from icode_compass_bundle.extensions.compass.implementation.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    RequirementCoverage,
    serialize_claims,
)
from icode_compass_bundle.extensions.compass.implementation.claims.requirement_review import (
    parse_review,
    review_batches,
    review_input,
)
from icode_compass_bundle.extensions.compass.implementation.claims.store import ClaimDelta
from icode_compass_bundle.extensions.compass.implementation.evidence.models import EvidenceRecord
from icode_compass_bundle.extensions.compass.implementation.gate.controller import STATE, CompassGate
from icode_compass_bundle.extensions.compass.implementation.model_calls.policy import CallSettings, ModelCallError
from icode_compass_bundle.extensions.compass.implementation.ports import ModelReply
from icode_compass_bundle.extensions.compass.implementation.session import CompassSession
from icode_compass_bundle.extensions.compass.implementation.task_contract.extraction import requirement_entries

from chrys.service.profiles.models.schema import ModelProfile


class Reviewer:
    def __init__(self, *, fail_at=0):
        self.calls = []
        self.fail_at = fail_at
        self.reason = "The recorded check supports this requirement."

    async def complete(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == self.fail_at:
            return ModelReply('{"requirements": []}')
        payload = json.loads(kwargs["user_prompt"])
        return ModelReply(
            json.dumps(
                {
                    "requirements": [
                        {
                            "requirement_id": row["requirement_id"],
                            "level": "" if row["claims"] else "!",
                            "reason": self.reason,
                        }
                        for row in payload["requirements"]
                    ]
                }
            )
        )


async def make_session(model, directory=None):
    session = CompassSession(
        artifacts=Artifacts(),
        events=AsyncMock(),
        model=lambda: model,
        directory=directory,
        call_settings=CallSettings(batch_size=4, attempts=1),
    )
    evidence = EvidenceRecord(
        sequence=1,
        kind="test",
        outcome="ok",
        tool_name="shell",
        tool_kind="shell",
        target="pytest tests/test_cache.py",
        action_input="pytest tests/test_cache.py",
        action_class="new_test",
        exit_code=0,
        excerpt="2 passed",
        files=("cache.py",),
    )
    claims = (
        ClaimRecord(
            "C-001",
            "The focused cache checks passed.",
            "observation",
            "test",
            1,
            grounding="new_test",
            evidence_refs=("E-001",),
        ),
        ClaimRecord(
            "C-002",
            "The repository checks passed.",
            "observation",
            "test",
            1,
            grounding="repo_test",
            evidence_refs=("E-001",),
        ),
        ClaimRecord(
            "C-003",
            "An expired check.",
            "observation",
            "test",
            1,
            grounding="new_test",
            evidence_refs=("E-001",),
            needs_refresh=True,
        ),
    )
    snapshot = ClaimSnapshot(
        state=ClaimState(
            revision=1,
            active_ids=("C-001", "C-002"),
            processed_evidence_seq=1,
            requirement_coverage={
                "R1": RequirementCoverage(("C-001",), "new_test"),
                "R2": RequirementCoverage(("C-002",), "repo_test"),
                "R3": RequirementCoverage((), "none", ("C-003",)),
            },
        ),
        claims=claims,
    )
    await session.restore_session_state(
        {
            "compass_brief": {
                "schema_version": 1,
                "goal": {
                    "description": "Cache results",
                    "conclusions": [
                        *[
                            {"content": f"Condition {index}", "tag": "criteria", "status": "pending"}
                            for index in range(1, 13)
                        ],
                        {"content": "No network", "tag": "constraint", "status": "pending"},
                    ],
                },
                "evidence": [asdict(evidence)],
                "claims": serialize_claims(snapshot),
            }
        }
    )
    return session


@pytest.mark.asyncio
async def test_all_requirements_batched_with_active_support_and_shared_evidence():
    model = Reviewer()
    session = await make_session(model)
    before = session.claims.snapshot()
    assert await session.review_requirement_statuses() == 13
    assert len(model.calls) == 4
    rows = [row for call in model.calls for row in json.loads(call["user_prompt"])["requirements"]]
    assert [row["requirement_id"] for row in rows] == [*(f"R{i}" for i in range(1, 13)), "K1"]
    assert rows[1]["claims"][0]["id"] == "C-002"  # Already-unmarked requirements are included.
    assert rows[2]["claims"] == []  # Expired support is not input to the verdict.
    assert len(json.loads(model.calls[0]["user_prompt"])["evidence"]) == 1
    after = session.claims.snapshot()
    assert after.claims == before.claims
    assert after.state.processed_evidence_seq == before.state.processed_evidence_seq
    assert after.state.requirement_coverage["R1"].claim_ids == ("C-001",)
    assert after.state.requirement_coverage["R3"].expired_ids == ("C-003",)
    assert after.state.requirement_coverage["R1"].level == ""
    assert after.state.requirement_coverage["K1"].level == "!"
    assert "R1" not in session.open_markers()
    assert model.reason not in session.brief_for_request()
    assert "Review:" not in session.brief_for_request()
    assert session.open_items()["groups"][0]["why"] == model.reason


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"requirement_id": "R2", "level": "", "reason": "OK"}],
        [{"requirement_id": "R1", "level": "done", "reason": "OK"}],
        [{"requirement_id": "R1", "level": "?", "reason": " "}],
        [{"requirement_id": "R1", "level": "?", "reason": "x" * 601}],
        [{"requirement_id": "R1", "level": "?", "reason": "OK", "claim_ids": []}],
        [{"requirement_id": "R1", "level": "?", "reason": "OK"}] * 2,
    ],
)
def test_malformed_or_incomplete_verdicts_are_rejected(rows):
    with pytest.raises(ModelCallError):
        parse_review(json.dumps({"requirements": rows}), frozenset({"R1"}))


@pytest.mark.asyncio
async def test_later_batch_failure_does_not_write_partial_statuses(tmp_path):
    model = Reviewer(fail_at=2)
    session = await make_session(model, tmp_path / "ledger")
    before = session.contribute_session_state()
    with pytest.raises(ModelCallError):
        await session.review_requirement_statuses()
    assert len(model.calls) == 2
    assert session.contribute_session_state() == before
    assert not (tmp_path / "ledger/claims/brief-0002.txt").exists()


@pytest.mark.asyncio
async def test_read_restore_and_ordinary_maintenance(tmp_path):
    model = Reviewer()
    session = await make_session(model, tmp_path / "ledger")
    await session.review_requirement_statuses()
    expected = session.claims.snapshot().state.requirement_coverage
    brief = session.brief_for_request()
    assert session.brief_for_request() == brief
    restored = CompassSession(artifacts=Artifacts(), events=AsyncMock(), model=lambda: model)
    await restored.restore_session_state(session.contribute_session_state())
    assert restored.claims.snapshot().state.requirement_coverage == expected
    assert restored.brief_for_request() == brief
    await restored.claims.commit(
        ClaimDelta(),
        phase="test",
        evidence_delta_ids=frozenset(),
        processed_evidence_seq=1,
        processed_step=1,
        requirement_ids=frozenset(expected),
    )
    assert restored.claims.snapshot().state.requirement_coverage == expected
    assert restored.brief_for_request() == brief
    assert len(model.calls) == 4  # Ordinary commit adds no review calls.


@pytest.mark.asyncio
async def test_pending_edit_invalidates_only_affected_review():
    session = await make_session(Reviewer())
    await session.review_requirement_statuses()
    saved = session.contribute_session_state()
    saved["compass_brief"]["evidence"].append(
        asdict(
            EvidenceRecord(
                sequence=2,
                kind="change",
                outcome="ok",
                tool_name="write_file",
                tool_kind="filesystem.write",
                target="cache.py",
                files=("cache.py",),
                action_class="change",
            )
        )
    )
    await session.restore_session_state(saved)
    projected = session._current_claims().state.requirement_coverage
    assert projected["R1"].level == "none"
    assert projected["R1"].reason == ""
    assert projected["K1"].level == "!"
    assert projected["K1"].reason


@pytest.mark.asyncio
async def test_oversize_group_and_batch_limit_fail_before_model_call():
    model = Reviewer()
    session = await make_session(model)
    payload = review_input(
        requirement_entries(session.goals.snapshot()), session._current_claims(), session.evidence.snapshot()
    )
    payload["requirements"][-1]["requirement"] = "x" * 50000
    with pytest.raises(ModelCallError, match="group_too_large"):
        review_batches(payload, CallSettings())
    session._call_settings = CallSettings(batch_size=1, max_batches=2)
    before = session.claims.snapshot()
    with pytest.raises(ModelCallError, match="batch_limit"):
        await session.review_requirement_statuses()
    assert session.claims.snapshot() is before
    assert not model.calls


@pytest.mark.parametrize("maintenance_error", ["", "partial_delta"])
@pytest.mark.parametrize("closing_ran", [False, True])
@pytest.mark.asyncio
async def test_gate_queues_final_verdicts_and_reuses_only_identical_input(
    tmp_path, monkeypatch, maintenance_error, closing_ran
):
    model = Reviewer()
    session = await make_session(model, tmp_path / "ledger")
    gate = CompassGate(model=model, artifacts=Artifacts(), directory=tmp_path, cwd=tmp_path, session_id="test")
    gate.bind()
    gate.state()[STATE] = {"version": 1, "pending": [], "core": session.contribute_session_state()}
    gate.session = session
    gate._checkpoint = gate.state()[STATE]
    gate.queue_brief(session)
    gate.save()

    async def update(_session, **kwargs):
        return {"maintenance_error": maintenance_error, "latest_evidence_seq": 1, "failure_review": []}

    async def closing(_session):
        row = {"open_before": len(session.open_markers()), "open_after": len(session.open_markers()), "key": [1, 1]}
        gate.state()[STATE]["closing_review"] = row
        return row, closing_ran

    status = replace(session.maintenance_status(), error=maintenance_error)
    monkeypatch.setattr(session, "maintenance_status", lambda: status)
    monkeypatch.setattr(gate, "_update_brief", update)
    monkeypatch.setattr(gate, "_closing_review", closing)
    first = await gate.review_brief()
    expected_outcome = "review_incomplete" if maintenance_error else "review_ready"
    assert first["outcome"] == expected_outcome
    assert first["maintenance_error"] == maintenance_error
    assert first["requirements_reviewed"] == 13
    assert model.reason not in gate.pending_brief()["body"]
    assert first["open_items"]["groups"][0]["why"] == model.reason
    second = await gate.review_brief()
    assert second["outcome"] == expected_outcome
    assert len(model.calls) == 4
    saved = gate.store.load()
    assert saved["core"]["compass_brief"]["claims"]["state"]["requirement_coverage"]["R1"]["level"] == ""
    goal = session.goals.snapshot()
    await session.goals.replace(
        replace(
            goal,
            conclusions=(replace(goal.conclusions[0], content="Changed requirement wording"), *goal.conclusions[1:]),
        )
    )
    model.reason = "A new explanation for changed input."
    updated = await gate.review_brief()
    assert len(model.calls) == 8
    assert model.reason not in gate.latest_brief()["body"]
    assert updated["open_items"]["groups"][0]["why"] == model.reason


@pytest.mark.asyncio
async def test_review_rejects_results_if_input_changes_during_call():
    model = Reviewer()
    session = await make_session(model)
    original = model.complete

    async def changing(**kwargs):
        reply = await original(**kwargs)
        await session.goals.replace(replace(session.goals.snapshot(), description="Changed task"))
        return reply

    model.complete = changing
    before = session.claims.snapshot()
    with pytest.raises(ModelCallError, match="input_changed"):
        await session.review_requirement_statuses()
    assert session.claims.snapshot() is before


def test_profile_window_and_unicode_input_are_budgeted():
    profile = ModelProfile(id="test", name="Test", max_context_tokens=16000, max_output_tokens=4000)
    settings = requirement_review_settings(profile)
    assert settings.output_tokens == 4000
    assert settings.batch_chars + settings.output_tokens + 1024 <= profile.max_context_tokens
    group = {"requirement_id": "R1", "requirement": "界" * 4000, "claims": [], "supporting_claims": [], "evidence": []}
    with pytest.raises(ModelCallError, match="group_too_large"):
        review_batches({"requirements": [group]}, settings)


def test_large_contract_splits_without_losing_or_splitting_requirements():
    settings = requirement_review_settings(ModelProfile(id="test", name="Test"))
    groups = [
        {
            "requirement_id": f"R{i}",
            "requirement": "condition " * 1000,
            "claims": [],
            "supporting_claims": [],
            "evidence": [],
        }
        for i in range(1, 65)
    ]
    batches = review_batches({"requirements": groups}, settings)
    flattened = [row for batch in batches for row in batch["requirements"]]
    assert len(batches) > 4
    assert [row["requirement_id"] for row in flattened] == [row["requirement_id"] for row in groups]
    assert all(len(row["requirement"]) == 10000 for row in flattened)


@pytest.mark.asyncio
async def test_gate_reports_incomplete_without_queuing_partial_verdicts(tmp_path, monkeypatch):
    model = Reviewer(fail_at=2)
    session = await make_session(model, tmp_path / "ledger")
    gate = CompassGate(model=model, artifacts=Artifacts(), directory=tmp_path, cwd=tmp_path, session_id="test")
    gate.bind()
    gate.state()[STATE] = {"version": 1, "pending": [], "core": session.contribute_session_state()}
    gate.session = session
    gate._checkpoint = gate.state()[STATE]
    gate.queue_brief(session)
    gate.save()
    previous = gate.latest_brief()
    monkeypatch.setattr(
        gate,
        "_update_brief",
        AsyncMock(
            return_value={
                "maintenance_error": "",
                "latest_evidence_seq": 1,
                "failure_review": [],
            }
        ),
    )
    monkeypatch.setattr(gate, "_closing_review", AsyncMock(return_value=({"open_before": 12, "open_after": 12}, False)))
    result = await gate.review_brief()
    assert result["outcome"] == "review_incomplete"
    assert "invalid_schema" in result["requirement_review_error"]
    assert result["requirements_reviewed"] == 0
    assert gate.latest_brief() == previous
    assert session.claims.snapshot().state.requirement_coverage["R1"].level == "new_test"


@pytest.mark.asyncio
async def test_adapter_checks_actual_repair_prompt_before_sending():
    model = SelectedModel(ModelProfile(id="test", name="Test", max_context_tokens=16000, max_output_tokens=4000))
    with pytest.raises(ModelCallError, match="context_budget"):
        await model.complete(
            system_prompt="Review requirements",
            user_prompt="界" * 5000,
            response_schema={"title": "CompassRequirementReview"},
            max_output_tokens=4000,
            timeout_seconds=1,
        )
    assert model.client is None


@pytest.mark.parametrize("blocker", ["maintenance_failure", "closing_failure", "pending_evidence"])
@pytest.mark.asyncio
async def test_gate_does_not_review_an_unready_ledger(tmp_path, monkeypatch, blocker):
    model = Reviewer()
    session = await make_session(model, tmp_path / "ledger")
    gate = CompassGate(model=model, artifacts=Artifacts(), directory=tmp_path, cwd=tmp_path, session_id="test")
    gate.bind()
    gate.state()[STATE] = {"version": 1, "pending": [], "core": session.contribute_session_state()}
    gate.session = session
    gate._checkpoint = gate.state()[STATE]
    gate.queue_brief(session)
    before = session.claims.snapshot()
    if blocker == "pending_evidence":
        evidence = session.evidence.snapshot()
        monkeypatch.setattr(session.evidence, "snapshot", lambda: (*evidence, replace(evidence[0], sequence=2)))
    monkeypatch.setattr(
        gate,
        "_update_brief",
        AsyncMock(
            return_value={
                "maintenance_error": "model_failed" if blocker == "maintenance_failure" else "partial_delta",
                "latest_evidence_seq": 2 if blocker == "pending_evidence" else 1,
                "failure_review": [],
            }
        ),
    )
    closing = {"open_before": 12, "open_after": 12}
    if blocker == "closing_failure":
        closing["error"] = "model_failed"
    monkeypatch.setattr(gate, "_closing_review", AsyncMock(return_value=(closing, False)))
    result = await gate.review_brief()
    assert result["outcome"] == "review_incomplete"
    assert not model.calls
    assert session.claims.snapshot() == before
