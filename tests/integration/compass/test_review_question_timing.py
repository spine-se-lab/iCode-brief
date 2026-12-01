"""2026-12-01 handoff: per-question time and partial-maintenance delivery."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("resolution_sequence", [3, 5, 6])
async def test_augmented_question_has_own_clock_and_survives_restore(resolution_sequence):
    from compass.claims.maintenance import ClaimMaintenance
    from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCheck, serialize_claims
    from compass.claims.store import ClaimStore
    from compass.evidence.models import EvidenceRecord
    from compass.ports import ModelReply
    from compass.session import CompassSession
    from compass.task_contract.models import GoalConclusion, GoalState

    requirement = "Configuration inherits unspecified values."
    question = "Does the public loader inherit unspecified fields when one local field is set?"
    claim = ClaimRecord(
        "C-001", "Configuration inheritance needs checking.", "stated", "test", 1, evidence_refs=("E-003",)
    )
    initial_check = RequirementCheck(
        "R1", claim.id, requirement, claim.statement, ((requirement, "", "not_stated"),), 1
    )
    store = ClaimStore()
    initial = serialize_claims(
        ClaimSnapshot(
            ClaimState(
                active_ids=(claim.id,), processed_evidence_seq=3, processed_step=3, requirement_checks=(initial_check,)
            ),
            (claim,),
        )
    )
    await store.restore(initial)
    old_output = "Public loader expected x=7,y=8; actual x=7,y=8."
    evidence = [
        EvidenceRecord(sequence=1, step=1, kind="change", outcome="ok", tool_name="shell"),
        EvidenceRecord(sequence=3, step=3, kind="test", outcome="ok", tool_name="shell", excerpt=old_output),
        EvidenceRecord(
            sequence=5,
            step=5,
            kind="test",
            outcome="ok",
            tool_name="shell",
            excerpt=old_output,
        ),
    ]
    tracker = SimpleNamespace(
        snapshot=lambda: tuple(evidence),
        created_paths=frozenset,
        recorded_output=AsyncMock(side_effect=lambda item: item.excerpt),
    )
    goals = SimpleNamespace(
        snapshot=lambda: GoalState(
            description="Check public loader behavior",
            conclusions=(GoalConclusion(content=requirement, tag="criteria"),),
        )
    )
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=store,
        evidence_tracker=tracker,
        goal_tracker=goals,
        session_id="probe",
    )
    base = {
        "requirement_id": "R1",
        "claim_id": claim.id,
        "items": [{"requirement_item": requirement, "claim_item": "", "relation": "not_stated"}],
        "verdict": "consistent",
        "incompatibility": "",
        "requirement_excerpt": requirement,
        "claim_excerpt": "",
    }
    rounds = []

    async def maintain(ref, comparison):
        delta = {
            key: []
            for key in (
                "new_claims",
                "augment",
                "merge",
                "conflicts",
                "contradiction_scan",
                "deactivate",
                "requirement_coverage",
                "coverage_retractions",
            )
        }
        delta["augment"] = [{"id": claim.id, "evidence_refs": [ref], "evidence_digest": "Additional loader check"}]
        replies = [delta, {"checks": [comparison]}]
        client = SimpleNamespace(complete=AsyncMock(side_effect=[ModelReply(json.dumps(row)) for row in replies]))
        await maintenance._maintain_batch(client, phase="test", append_brief=False)
        rounds.append(
            {
                "new_evidence": ref,
                "model_replies": replies,
                "model_calls": client.complete.await_count,
                "maintenance_prompts": [call.kwargs["user_prompt"] for call in client.complete.await_args_list],
            }
        )

    await maintain("E-005", base | {"questions": [{"requirement_item": requirement, "question": question}]})
    view = SimpleNamespace(_current_claims=store.snapshot, goals=goals, evidence=tracker)
    check = store.snapshot().state.requirement_checks[0]
    assert check.checked_sequence == 1  # The older comparison keeps its own clock.
    assert dict(check.question_sequences)[question] == 5
    # Repeating the question must not reset its clock to this later batch.
    await store.restore(json.loads(json.dumps(store.serialize())))
    assert dict(store.snapshot().state.requirement_checks[0].question_sequences)[question] == 5
    checks_before = CompassSession.review_checks(view)
    evidence.append(
        EvidenceRecord(sequence=6, step=6, kind="test", outcome="ok", tool_name="shell", excerpt=old_output)
    )
    await maintain(
        "E-006",
        base
        | {
            "questions": [{"requirement_item": requirement, "question": question}],
            "question_resolutions": [
                {
                    "question": question,
                    "evidence_id": f"E-{resolution_sequence:03d}",
                    "evidence_quote": old_output,
                    "contract_quote": requirement,
                }
            ],
        },
    )
    checks_after = CompassSession.review_checks(view)
    assert all(row["model_calls"] == 2 for row in rounds)
    assert any(question in row for row in checks_before)
    assert any(question in row for row in checks_after) == (resolution_sequence <= 5)
    await store.restore(json.loads(json.dumps(store.serialize())))
    assert dict(store.snapshot().state.requirement_checks[0].question_sequences)[question] == 5
    assert any(question in row for row in CompassSession.review_checks(view)) == (resolution_sequence <= 5)


@pytest.mark.asyncio
async def test_partial_tool_reports_queued_and_delivers_one_new_version(tmp_path, monkeypatch):
    from chrys.service.llm.mock import MockResponse
    from compass.adapters.icode.interactive_model import SelectedModel
    from tests.integration.compass.support import ROOT_TASK, host_for, read
    from tests.integration.compass.test_partial_maintenance import PartialProbe
    from tests.integration.compass.test_tool_interface import brief, runtime_for, update
    from tests.integration.compass.test_unified_delivery import briefs

    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [update(), read(), brief(), MockResponse(text="done")]
    )
    probe = PartialProbe()

    async def complete(self, **kwargs):
        return await probe.complete(**kwargs)

    monkeypatch.setattr(SelectedModel, "complete", complete)
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        messages = client.call_history[3][0]
        outcomes = [
            json.loads(str(c.result))
            for m in messages
            for c in m.contents
            if c.type == "function_result" and str(c.result).startswith('{"outcome"')
        ]
        outcome = next(row for row in outcomes if "maintenance_error" in row)
        assert outcome["outcome"] == "updated"
        assert outcome["maintenance_error"] == "partial_delta"
        assert outcome["delivery"] == "before_next_model_request"
        prior = briefs(client.call_history[2][0])
        fresh = [text for text in briefs(messages) if text not in prior]
        assert len(fresh) == 1 and "New independent observation" in fresh[0]
        assert len(briefs(messages)) == len(prior) + 1
        state = runtime_for(host).gate.session.claims.snapshot().state
        assert any(not row.get("resolved_revision") for row in state.maintenance_rejections)
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_each_question_keeps_its_first_seen_sequence():
    from dataclasses import replace

    from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCheck, serialize_claims
    from compass.claims.store import ClaimDelta, ClaimStore
    from compass.session import CompassSession
    from tests.integration.compass.test_specific_review_questions import view

    req = "Preserve public behavior."
    old, new = "Does the default work?", "Does a partial override work?"
    claim = ClaimRecord("C-001", "Loader checked", "observation", "test", 1, evidence_refs=("E-003", "E-006"))
    check = RequirementCheck(
        "R1",
        claim.id,
        req,
        claim.statement,
        ((req, "", "not_stated"),),
        1,
        questions=((req, old),),
        question_sequences=((old, 1),),
    )
    store = ClaimStore()
    await store.restore(
        serialize_claims(
            ClaimSnapshot(
                ClaimState(active_ids=(claim.id,), processed_evidence_seq=3, requirement_checks=(check,)), (claim,)
            )
        )
    )
    for seq in [5, 6]:
        await store.commit(
            ClaimDelta(
                requirement_checks=(
                    replace(
                        check,
                        checked_sequence=seq,
                        questions=((req, old), (req, new)),
                        question_resolutions=(
                            (old, "E-003", "Default passed", req),
                            (new, "E-003", "Default passed", req),
                        ),
                    ),
                )
            ),
            phase="test",
            evidence_delta_ids=frozenset(),
            processed_evidence_seq=seq,
            processed_step=seq,
        )
        await store.restore(json.loads(json.dumps(store.serialize())))
        saved = store.snapshot().state.requirement_checks[0]
        assert saved.checked_sequence == 1
        assert dict(saved.question_sequences) == {old: 1, new: 5}
        lines = CompassSession.review_checks(view(store.snapshot(), req))
        assert not any(old in line for line in lines)
        assert any(new in line for line in lines)


def test_legacy_questions_use_saved_cursor_once_not_the_old_pair_clock():
    from compass.claims.models import (
        ClaimRecord,
        ClaimSnapshot,
        ClaimState,
        RequirementCheck,
        parse_claims,
        serialize_claims,
    )
    from compass.session import CompassSession
    from tests.integration.compass.test_specific_review_questions import view

    req, question = "Preserve public behavior.", "Does a partial override work?"
    claim = ClaimRecord("C-001", "Loader checked", "observation", "test", 1, evidence_refs=("E-003",))
    check = RequirementCheck(
        "R1",
        claim.id,
        req,
        claim.statement,
        ((req, "", "not_stated"),),
        1,
        questions=((req, question),),
        question_resolutions=((question, "E-003", "Passed", req),),
    )
    raw = serialize_claims(
        ClaimSnapshot(
            ClaimState(active_ids=(claim.id,), processed_evidence_seq=6, requirement_checks=(check,)), (claim,)
        )
    )
    del raw["state"]["requirement_checks"][0]["question_sequences"]
    restored = parse_claims(raw)
    assert dict(restored.state.requirement_checks[0].question_sequences) == {question: 6}
    assert any(question in line for line in CompassSession.review_checks(view(restored, req)))
    saved = json.loads(json.dumps(serialize_claims(restored)))
    saved["state"]["processed_evidence_seq"] = 9
    assert dict(parse_claims(saved).state.requirement_checks[0].question_sequences) == {question: 6}


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["", "partial_delta", "invalid_delta"])
@pytest.mark.parametrize("queue", ["pending", "delivered", "empty"])
async def test_delivery_status_uses_outbox_not_maintenance_health(monkeypatch, error, queue):
    from compass.adapters.icode.tools import extension

    gate = SimpleNamespace(
        pending_brief=lambda: {"sequence": 2} if queue == "pending" else None,
        latest_brief=lambda: {"sequence": 2} if queue != "empty" else None,
    )
    runtime = SimpleNamespace(
        gate=gate,
        update_brief=AsyncMock(
            return_value=json.dumps(
                {
                    "outcome": "updated",
                    "maintenance_error": error,
                }
            )
        ),
    )
    monkeypatch.setattr("compass.adapters.icode.tools.tool_session", lambda _: runtime)
    tool = next(t for t in extension.tools if t.name == "update_compass_brief")
    result = json.loads(await tool.func(None))
    assert result["maintenance_error"] == error
    assert (
        result["delivery"]
        == {
            "pending": "before_next_model_request",
            "delivered": "already_in_request",
            "empty": "not_queued",
        }[queue]
    )
