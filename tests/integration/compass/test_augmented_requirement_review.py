"""Exercise the real maintenance/selection path for augmented existing Claims."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from compass.claims.maintenance import ClaimMaintenance
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCheck, serialize_claims
from compass.claims.store import ClaimStore
from compass.evidence.models import EvidenceRecord
from compass.ports import ModelReply
from compass.session import CompassSession
from compass.task_contract.models import GoalConclusion, GoalState


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant", ["valid", "failed", "unresolved", "bad_quote", "repeat", "digest_only", "rejected", "pre_edit"]
)
async def test_augment_rechecks_only_committed_new_evidence_and_preserves_history(variant):
    requirement = "Support empty and nonempty lists."
    question = "What result does an empty list produce?"
    # Deliberately no lexical overlap or coverage link: the existing comparison
    # is the relevant binding, not keywords in the Claim's shorthand.
    claim = ClaimRecord(
        "C-001",
        "Nonempty path checked.",
        "observation",
        "test",
        0 if variant == "pre_edit" else 2,
        evidence_refs=("E-002",),
    )
    pending = RequirementCheck(
        "R1",
        claim.id,
        requirement,
        claim.statement,
        ((requirement, "", "not_stated"),),
        2,
        questions=((requirement, question),),
    )
    store = ClaimStore()
    await store.restore(
        serialize_claims(
            ClaimSnapshot(
                ClaimState(
                    active_ids=(claim.id,), processed_evidence_seq=2, processed_step=2, requirement_checks=(pending,)
                ),
                (claim,),
            )
        )
    )
    output = "Empty list: expected []; actual []; passed."
    evidence = (
        EvidenceRecord(sequence=1, step=1, kind="change", outcome="ok", tool_name="shell"),
        EvidenceRecord(
            sequence=2,
            step=2,
            kind="test",
            outcome="ok",
            tool_name="shell",
            excerpt="Support empty and nonempty lists: nonempty passed.",
        ),
        EvidenceRecord(
            sequence=3,
            step=3,
            kind="test",
            outcome="error" if variant == "failed" else "ok",
            tool_name="shell",
            excerpt=output,
        ),
    )
    refs = (
        []
        if variant == "digest_only"
        else ["E-002" if variant == "repeat" else "E-999" if variant == "rejected" else "E-003"]
    )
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
    delta["augment"] = [{"id": claim.id, "evidence_refs": refs, "evidence_digest": "Updated summary"}]
    resolution = {
        "evidence_id": "E-003",
        "evidence_quote": "Invented output" if variant == "bad_quote" else output,
        "contract_quote": requirement,
    }
    row = {
        "requirement_id": "R1",
        "claim_id": claim.id,
        "items": [{"requirement_item": requirement, "claim_item": "", "relation": "not_stated"}],
        "verdict": "consistent",
        "incompatibility": "",
        "requirement_excerpt": requirement,
        "claim_excerpt": "",
        "resolutions": [] if variant == "unresolved" else [dict(resolution, requirement_item=requirement)],
        "question_resolutions": [] if variant == "unresolved" else [dict(resolution, question=question)],
    }
    client = SimpleNamespace(
        complete=AsyncMock(side_effect=[ModelReply(json.dumps(delta)), ModelReply(json.dumps({"checks": [row]}))])
    )
    goals = SimpleNamespace(
        snapshot=lambda: GoalState(
            description="Check public list behavior", conclusions=(GoalConclusion(content=requirement, tag="criteria"),)
        )
    )
    tracker = SimpleNamespace(
        snapshot=lambda: evidence,
        created_paths=frozenset,
        recorded_output=AsyncMock(side_effect=lambda item: item.excerpt),
    )
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=store,
        evidence_tracker=tracker,
        goal_tracker=goals,
        session_id="augment-regression",
    )
    # No monkeypatch of _maintain_batch, _check_requirements or candidate selection.
    result = await maintenance._maintain_batch(client, phase="test", append_brief=False)
    assert result is not None
    changed = variant not in {"repeat", "digest_only", "rejected"}
    assert client.complete.await_count == (2 if changed else 1)
    assert ("E-003" in store.get(claim.id).evidence_refs) == changed
    if changed:
        payload = str(client.complete.call_args)
        assert question in payload and output in payload and "E-003" in payload
    restored = ClaimStore()
    await restored.restore(json.loads(json.dumps(store.serialize())))
    view = SimpleNamespace(_current_claims=restored.snapshot, goals=goals, evidence=tracker)
    lines = CompassSession.review_checks(view)
    assert any(question in line for line in lines) == (variant not in {"valid", "pre_edit"})
    check = restored.snapshot().state.requirement_checks[0]
    assert check.questions == pending.questions and check.items == pending.items
    assert check.checked_sequence == pending.checked_sequence
    # No new evidence/agent statement: repeated maintenance must not call again.
    assert await maintenance._maintain_batch(client, phase="test", append_brief=False) is None
    assert client.complete.await_count == (2 if changed else 1)
