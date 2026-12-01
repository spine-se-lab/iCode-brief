"""All-Claim inspection is complete, read-only, and links to Evidence details."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from compass.adapters.icode.tui.brief_text import brief_text
from compass.briefing.render import render_active_brief
from compass.claims.inspection import ClaimInspector
from compass.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    serialize_claims,
)
from compass.evidence.models import EvidenceRecord, serialize_evidence
from compass.task_contract.models import GoalState
from tests.integration.compass.support import MaintenanceProbe
from tests.integration.compass.test_flat_gate import new_gate


def fixture():
    claims = tuple(
        ClaimRecord(
            f"C-{i:03}",
            f"Statement {i} " + "complete text " * 20,
            "observation",
            "test",
            i,
            evidence_refs=("E-001",),
        )
        for i in range(1, 61)
    )
    claims = (replace(claims[0], superseded_by="C-002"), *claims[1:])
    snapshot = ClaimSnapshot(ClaimState(active_ids=tuple(c.id for c in claims[1:41])), claims)
    evidence = (
        EvidenceRecord(
            1,
            "test",
            "error",
            "shell",
            target="pytest",
            excerpt="Original output\nexpected 7, got 0",
        ),
    )
    goal = GoalState("Goal", ())
    inspector = ClaimInspector(
        SimpleNamespace(
            snapshot=lambda: snapshot,
            get=lambda ref: next((c for c in claims if c.id == ref), None),
            claims_for_evidence=lambda _: tuple(c.id for c in claims),
        ),
        SimpleNamespace(snapshot=lambda: evidence),
        SimpleNamespace(snapshot=lambda: goal),
        None,
    )
    return inspector, snapshot, goal, evidence


@pytest.mark.asyncio
async def test_all_includes_every_full_claim_and_distinguishes_inactive_history():
    inspector, snapshot, _, _ = fixture()
    result = await inspector.inspect_claims(["claims"])
    assert "60 recorded; 40 active" in result
    for claim in snapshot.claims:
        assert claim.statement in result
        assert f"\n{claim.id}\n" in result
    assert result.count("Current Brief membership: active") == 40
    assert result.count("Current Brief membership: inactive (historical record)") == 20
    assert "Superseded by: C-002" in result
    assert result.count("- E-001:") == 60


@pytest.mark.asyncio
async def test_claim_and_evidence_queries_still_return_full_recorded_details():
    inspector, snapshot, _, evidence = fixture()
    result = await inspector.inspect_claims(["claims", "E-001", "C-060"])
    assert evidence[0].excerpt in result
    assert snapshot.claims[-1].statement in result and "Referenced by claims:" in result
    assert "not found" not in result


@pytest.mark.parametrize("budget", [None, 15000, 5000, 1000])
def test_brief_advertises_all_claims_before_any_shown_claims_within_budget(budget):
    _, snapshot, goal, evidence = fixture()
    body = render_active_brief(snapshot, goal, evidence, brief_budget_chars=budget)
    if budget:
        assert len(body) <= budget
    assert 'inspect_compass_brief(["claims"])' in body
    assert "60 total" in body
    if "- C-" in body:
        assert body.index('inspect_compass_brief(["claims"])') < body.index("- C-")
        assert 'inspect_compass_brief(["C-001"]) for a full Claim' in body
        assert 'inspect_compass_brief(["E-001"]) for evidence details' in body
        assert "E-001" in body
    assert brief_text(body).plain.count("Key:") == (body.count("Key:") or 1)


@pytest.mark.asyncio
async def test_empty_claim_query_is_explicit():
    inspector, _, _, _ = fixture()
    inspector._claims = SimpleNamespace(snapshot=lambda: ClaimSnapshot(ClaimState(), ()))
    assert "All Claims (0 recorded; 0 active" in await inspector.inspect_claims(["claims"])


@pytest.mark.asyncio
async def test_gate_all_claims_query_does_not_run_maintenance_or_change_state(tmp_path):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    try:
        session = await gate.ready()
        _, snapshot, goal, evidence = fixture()
        await session.goals.replace(goal)
        await session.evidence.restore(serialize_evidence(evidence))
        await session.claims.restore(serialize_claims(snapshot))
        before = session.claims.snapshot()
        result = await gate.inspect(["claims"])
        assert "60 recorded; 40 active" in result and before.claims[-1].statement in result
        assert session.claims.snapshot() == before
        assert session.evidence.snapshot() == evidence
        assert not probe.prompts
    finally:
        await gate.aclose()
