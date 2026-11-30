"""Minimal public-condition analogues of the five next10 failures; no hidden tests."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from compass.claims.maintenance import ClaimMaintenance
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


def view(snapshot, requirements):
    return SimpleNamespace(
        _current_claims=lambda: snapshot,
        goals=SimpleNamespace(
            snapshot=lambda: GoalState(
                description="Public contract",
                conclusions=tuple(GoalConclusion(content=r, tag="criteria") for r in requirements),
            )
        ),
    )


@pytest.mark.parametrize(
    ("requirement", "observation"),
    [
        ("Parse header continuations beginning with SP or TAB.", "The self-written test expects the original TAB."),
        ("stripFormattingInToc defaults to false.", "Display text removes image and link formatting."),
        ("Dependency checks accept plain state objects.", "The check exercises wrapped parser states."),
        ("Legacy alt+ctrl+a keeps its public key name.", "The self-written test expects ctrl+a."),
        ("Encode the operand stack for each frame.", "The check verifies typed locals, not operand stack entries."),
    ],
)
def test_failure_conditions_become_requirement_observation_and_check(requirement, observation):
    claim = ClaimRecord("C-001", observation, "stated", "test", 1, evidence_refs=("E-001",))
    check = RequirementCheck("R1", claim.id, requirement, observation, ((requirement, observation, "reading_differs"),))
    snapshot = ClaimSnapshot(ClaimState(active_ids=(claim.id,), requirement_checks=(check,)), (claim,))
    lines = CompassSession.review_checks(view(snapshot, [requirement]))
    assert len(lines) == 1
    assert requirement in lines[0] and observation in lines[0] and "E-001" in lines[0]
    assert "expected versus actual public result" in lines[0]
    assert "self-written or changed tests" in lines[0] and "original contract" in lines[0]
    assert "does not state" not in lines[0] and not snapshot.conflict_notes


def test_reading_difference_precedes_newer_generic_gaps_and_five_distinct_requirements_fit():
    requirements = [f"Condition {i} must hold." for i in range(8)]
    claims = tuple(ClaimRecord(f"C-{i + 1:03}", "Observed result", "stated", "test", i + 1) for i in range(8))
    checks = tuple(
        RequirementCheck(
            f"R{i + 1}",
            c.id,
            r,
            c.statement,
            ((r, c.statement if i == 0 else "", "reading_differs" if i == 0 else "not_stated"),),
        )
        for i, (r, c) in enumerate(zip(requirements, claims, strict=False))
    )
    snapshot = ClaimSnapshot(ClaimState(active_ids=tuple(c.id for c in claims), requirement_checks=checks), claims)
    lines = CompassSession.review_checks(view(snapshot, requirements))
    assert len(lines) == 5 and lines[0].startswith("R1:")
    assert len({line.split(":", 1)[0] for line in lines}) == 5


@pytest.mark.asyncio
async def test_pending_condition_survives_claim_retirement_commit_and_restart():
    requirement = "Alt input preserves its public name."
    claim = ClaimRecord("C-001", "Only metadata was checked.", "stated", "test", 1)
    check = RequirementCheck("R1", claim.id, requirement, claim.statement, ((requirement, "", "not_stated"),), 1)
    store = ClaimStore()
    # Simulate a restored ledger whose source Claim is already inactive/stale.
    await store.restore(
        serialize_claims(ClaimSnapshot(ClaimState(requirement_checks=(check,)), (replace(claim, needs_refresh=True),)))
    )
    await store.commit(
        ClaimDelta(),
        phase="test",
        evidence_delta_ids=frozenset(),
        processed_evidence_seq=5,
        processed_step=5,
        requirement_ids=frozenset({"R1"}),
    )
    restored = parse_claims(json.loads(json.dumps(store.serialize())))
    lines = CompassSession.review_checks(view(restored, [requirement]))
    assert len(lines) == 1 and "now changed/inactive" in lines[0]
    assert restored.state.requirement_checks == (check,)


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["valid", "fabricated", "wrong_contract", "old", "unrelated", "failed", "changed"])
async def test_resolution_needs_new_linked_source_quote_and_exact_pending_condition(variant):
    requirement = "Alt input preserves its public name. Plain input is unchanged."
    clause = "Alt input preserves its public name."
    old = ClaimRecord("C-001", "Only metadata checked.", "stated", "test", 1)
    new = ClaimRecord(
        "C-002", "Alt input checked against contract.", "observation", "test", 3, evidence_refs=("E-003",)
    )
    pending = RequirementCheck("R1", old.id, requirement, old.statement, ((clause, "", "not_stated"),), 2)
    store = ClaimStore()
    await store.restore(
        serialize_claims(ClaimSnapshot(ClaimState(active_ids=(new.id,), requirement_checks=(pending,)), (old, new)))
    )
    observation = "Alt input expected alt+a; actual alt+a."
    evidence = EvidenceRecord(sequence=3, step=3, kind="test", outcome="ok", tool_name="bash", excerpt=observation)
    resolution = {
        "requirement_item": clause,
        "evidence_id": "E-003",
        "evidence_quote": observation,
        "contract_quote": clause,
    }
    if variant == "fabricated":
        resolution["evidence_quote"] = "Invented successful check"
    if variant == "wrong_contract":
        resolution["contract_quote"] = "The implementation defines the expectation"
    if variant == "unrelated":
        resolution["requirement_item"] = "Plain input is unchanged."
    if variant == "failed":
        evidence = replace(evidence, outcome="error")
    if variant == "old":
        pending = replace(pending, checked_sequence=3)
        await store.restore(
            serialize_claims(
                replace(store.snapshot(), state=replace(store.snapshot().state, requirement_checks=(pending,)))
            )
        )
    row = {
        "requirement_id": "R1",
        "claim_id": new.id,
        "items": [{"requirement_item": clause, "claim_item": "Alt input", "relation": "same"}],
        "verdict": "consistent",
        "incompatibility": "",
        "requirement_excerpt": clause,
        "claim_excerpt": "Alt input",
        "resolutions": [resolution],
    }
    model = SimpleNamespace(complete=AsyncMock(return_value=ModelReply(json.dumps({"checks": [row]}))))
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=store,
        evidence_tracker=SimpleNamespace(snapshot=lambda: (evidence,), created_paths=frozenset),
        goal_tracker=view(store.snapshot(), [requirement]).goals,
        session_id="test",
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
    assert model.complete.await_count == 1  # No additional model call for review/recovery.
    snapshot = parse_claims(json.loads(json.dumps(store.serialize())))
    if variant == "changed":
        snapshot = replace(snapshot, claims=(old, replace(new, needs_refresh=True)))
    lines = CompassSession.review_checks(view(snapshot, [requirement]))
    assert bool(lines) == (variant != "valid")
    assert snapshot.state.requirement_checks[0] == pending  # Resolution never deletes the historical scope.


def test_legacy_pending_check_uses_restored_cursor_as_conservative_watermark():
    claim = ClaimRecord("C-001", "Observed result", "stated", "test", 1)
    check = RequirementCheck(
        "R1", claim.id, "Original condition", claim.statement, (("Original condition", "", "not_stated"),)
    )
    payload = serialize_claims(
        ClaimSnapshot(ClaimState(processed_evidence_seq=12, requirement_checks=(check,)), (claim,))
    )
    del payload["state"]["requirement_checks"][0]["checked_sequence"]
    restored = parse_claims(payload)
    assert restored.state.requirement_checks[0].checked_sequence == 12
    assert parse_claims(serialize_claims(restored)).state.requirement_checks == restored.state.requirement_checks
