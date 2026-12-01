"""Public-condition analogues from the 0038 audit; no hidden-test expectations."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from compass.claims.maintenance import _REQUIREMENT_CHECK_RULES, _SYSTEM_RULES, ClaimMaintenance
from compass.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    RequirementCheck,
    parse_claims,
    serialize_claims,
)
from compass.claims.store import ClaimDelta, ClaimStore
from compass.evidence.models import EvidenceRecord
from compass.ports import ModelReply
from compass.session import CompassSession
from compass.task_contract.models import GoalConclusion, GoalState


def view(snapshot, requirement, evidence=()):
    return SimpleNamespace(
        _current_claims=lambda: snapshot,
        goals=SimpleNamespace(
            snapshot=lambda: GoalState(
                description="Public task", conclusions=(GoalConclusion(content=requirement, tag="criteria"),)
            )
        ),
        evidence=SimpleNamespace(snapshot=lambda: evidence),
    )


@pytest.mark.parametrize(
    "question",
    [
        "For a partial configuration override, which fields inherit through the public loader?",
        "Does the public response representation follow the documented timing contract?",
        "Does propagation hold when the requested assignment and boolean operations are combined?",
        "Which public result is produced for an ordinary handler value, rather than a stream?",
        "What exact output is produced when filtering leaves no entries?",
        "Does the interactive read complete when rerun with the original test initialization?",
    ],
)
def test_concrete_question_survives_restart_and_precedes_generic_passes(question):
    req = "Preserve the public behavior."
    old = ClaimRecord("C-001", "This condition has not been exercised.", "stated", "test", 1)
    new = ClaimRecord("C-002", "The general suite passed.", "observation", "test", 2)
    check = RequirementCheck(
        "R1", old.id, req, old.statement, ((req, "", "not_stated"),), 1, questions=((req, question),)
    )
    generic = RequirementCheck("R1", new.id, req, new.statement, ((req, "", "not_stated"),), 2)
    snapshot = ClaimSnapshot(ClaimState(active_ids=(new.id,), requirement_checks=(check, generic)), (old, new))
    restored = parse_claims(json.loads(json.dumps(serialize_claims(snapshot))))
    lines = CompassSession.review_checks(view(restored, req))
    assert question in lines[0] and "unverified" in lines[0]
    assert restored.state.requirement_checks[0] == replace(check, question_sequences=((question, 1),))
    assert (
        CompassSession.review_requirements(view(restored, req))["comparison_history"][0]["questions"] == check.questions
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant",
    [
        "valid",
        "broad_clause",
        "different_question",
        "fabricated_quote",
        "wrong_contract",
        "unlinked",
        "failed",
        "old",
        "stale",
    ],
)
async def test_only_source_quoted_exact_question_resolution_can_close_pending_check(variant):
    req = "Configuration inherits unspecified values."
    question = "Does the public loader inherit unspecified fields when one local field is set?"
    old = ClaimRecord("C-001", "Only the default helper was checked.", "stated", "test", 1)
    new = ClaimRecord("C-002", "Public loader checked.", "observation", "test", 3, evidence_refs=("E-003",))
    pending = RequirementCheck(
        "R1",
        old.id,
        req,
        old.statement,
        ((req, "", "not_stated"),),
        3 if variant == "old" else 1,
        questions=((req, question),),
    )
    store = ClaimStore()
    await store.restore(
        serialize_claims(ClaimSnapshot(ClaimState(active_ids=(new.id,), requirement_checks=(pending,)), (old, new)))
    )
    output = "Public loader with local x=7 and inherited y=8: expected x=7,y=8; actual x=7,y=8."
    evidence = EvidenceRecord(
        sequence=3,
        step=3,
        kind="test",
        outcome="error" if variant == "failed" else "ok",
        tool_name="shell",
        excerpt=output,
    )
    resolution = {"question": question, "evidence_id": "E-003", "evidence_quote": output, "contract_quote": req}
    if variant == "different_question":
        resolution["question"] = "Does the helper produce defaults with an empty configuration?"
    if variant == "fabricated_quote":
        resolution["evidence_quote"] = "Result never observed"
    if variant == "wrong_contract":
        resolution["contract_quote"] = "Implementation defines correctness"
    if variant == "unlinked":
        resolution["evidence_id"] = "E-004"
    row = {
        "requirement_id": "R1",
        "claim_id": new.id,
        "items": [{"requirement_item": req, "claim_item": "", "relation": "not_stated"}],
        "verdict": "consistent",
        "incompatibility": "",
        "requirement_excerpt": req,
        "claim_excerpt": "",
        "question_resolutions": [] if variant == "broad_clause" else [resolution],
        "resolutions": [
            {"requirement_item": req, "evidence_id": "E-003", "evidence_quote": output, "contract_quote": req}
        ],
    }
    model = SimpleNamespace(complete=AsyncMock(return_value=ModelReply(json.dumps({"checks": [row]}))))
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=store,
        evidence_tracker=SimpleNamespace(snapshot=lambda: (evidence,), created_paths=frozenset),
        goal_tracker=view(store.snapshot(), req).goals,
        session_id="question-regression",
    )
    with patch("compass.claims.maintenance._requirement_check_pairs", return_value=(("R1", new.id),)):
        await maintenance._check_requirements(
            model,
            [new.id],
            phase="test",
            evidence_delta=(evidence,),
            end_sequence=4,
            end_step=4,
            brief_renderer=lambda _: "Brief",
            append_brief=False,
            repo_path="",
        )
    assert model.complete.await_count == 1
    payload = str(model.complete.call_args)
    assert question in payload
    snapshot = parse_claims(json.loads(json.dumps(store.serialize())))
    if variant == "stale":
        snapshot = replace(snapshot, claims=(old, replace(new, needs_refresh=True)))
    lines = CompassSession.review_checks(view(snapshot, req))
    assert any(question in line for line in lines) == (variant != "valid")
    assert snapshot.state.requirement_checks[0] == replace(
        pending, question_sequences=((question, pending.checked_sequence),)
    )


@pytest.mark.asyncio
async def test_new_question_is_validated_persisted_and_not_lost_on_later_merge():
    req = "Preserve public behavior."
    claim = ClaimRecord("C-001", "The empty result has not been checked.", "stated", "test", 1)
    check = RequirementCheck(
        "R1",
        claim.id,
        req,
        claim.statement,
        ((req, "", "not_stated"),),
        1,
        questions=((req, "What is the exact empty result?"),),
    )
    store = ClaimStore()
    await store.restore(
        serialize_claims(ClaimSnapshot(ClaimState(active_ids=(claim.id,), requirement_checks=(check,)), (claim,)))
    )
    await store.commit(
        ClaimDelta(requirement_checks=(replace(check, questions=()),)),
        phase="test",
        evidence_delta_ids=frozenset(),
        processed_evidence_seq=2,
        processed_step=2,
    )
    assert store.snapshot().state.requirement_checks[0].questions == check.questions
    assert "explicitly untested condition" in _SYSTEM_RULES
    assert "Do not invent hidden-test expectations" in _REQUIREMENT_CHECK_RULES


@pytest.mark.parametrize("kind", ["test", "error", "opaque_edit_and_vitest"])
def test_failed_test_tension_is_historical_and_does_not_displace_concrete_question(kind):
    req = "Preserve public behavior."
    old = ClaimRecord("C-001", "A previous test failed.", "observation", "test", 1, evidence_refs=("E-001",))
    new = ClaimRecord("C-002", "An unverified interpretation remains.", "stated", "test", 2)
    check = RequirementCheck(
        "R1",
        new.id,
        req,
        new.statement,
        ((req, new.statement, "reading_differs"),),
        2,
        questions=((req, "Which result follows from the public contract?"),),
    )
    snapshot = ClaimSnapshot(
        ClaimState(active_ids=(old.id, new.id), requirement_checks=(check,)),
        (old, new),
        conflict_notes=(("R1", old.id, "Observed mismatch"),),
    )
    evidence = EvidenceRecord(
        sequence=1,
        step=1,
        kind="error" if kind == "opaque_edit_and_vitest" else kind,
        outcome="error",
        tool_name="shell",
        tool_kind="shell",
        action_input="pytest -q",
        excerpt="1 failed",
    )
    if kind == "opaque_edit_and_vitest":
        evidence = replace(
            evidence,
            kind="error",
            action_class="change",
            action_input="cat > sample.ts <<'EOF'\ncode\nEOF\npnpm vitest run",
            excerpt=" Test Files  1 failed (1)\n      Tests  2 failed | 1 passed (3)",
        )
    lines = CompassSession.review_checks(view(snapshot, req, (evidence,)))
    assert "Which result" in lines[0]
    assert "Historical failed observation (current conflict unverified)" in lines[-1]
    assert "E-001" in lines[-1] and old.statement in lines[-1]
    assert snapshot.state.active_ids == (old.id, new.id)  # No unsafe retirement/erasure.


def test_opaque_vitest_failure_detection_does_not_promote_echo_or_partial_summary():
    from compass.evidence.actions import opaque_command_reports_test_failure

    report = " Test Files  1 failed (1)\n      Tests  2 failed | 1 passed (3)"
    assert not opaque_command_reports_test_failure("echo sample", report)
    assert not opaque_command_reports_test_failure("cat <<EOF\ninput\nEOF", "Tests 2 failed")
