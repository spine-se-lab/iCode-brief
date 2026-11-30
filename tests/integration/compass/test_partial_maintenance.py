"""Minimized Aiomonitor/Participle operations; no task solutions or hidden tests."""

import json
from dataclasses import replace

import pytest

from compass.briefing.render import render_active_brief
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCoverage, serialize_claims
from compass.claims.store import ClaimCommitError, ClaimDeactivate, ClaimDelta, ClaimStore, NewClaim
from compass.evidence.models import EvidenceRecord
from compass.gate.controller import STATE
from compass.ports import ModelReply
from compass.task_contract.models import GoalState
from tests.integration.compass.support import ROOT_TASK, MaintenanceProbe, host_for, read
from tests.integration.compass.test_automatic_maintenance import observation
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import runtime_for
from tests.integration.compass.test_unified_delivery import briefs


def claim(identity, *, evidence="E-001"):
    return ClaimRecord(identity, "Earlier check result", "observation", "test", 1, evidence_refs=(evidence,))


def snapshot(*claims):
    return ClaimSnapshot(
        state=ClaimState(active_ids=tuple(c.id for c in claims), processed_evidence_seq=1), claims=claims
    )


async def commit(store, delta, *, sequence=2, **kwargs):
    return await store.commit(
        delta,
        phase="test",
        evidence_delta_ids=frozenset({f"E-{sequence:03d}"}),
        processed_evidence_seq=sequence,
        processed_step=sequence,
        isolate_invalid=True,
        **kwargs,
    )


def pending(store):
    return [row for row in store.snapshot().state.maintenance_rejections if not row.get("resolved_revision")]


def aiomonitor_delta(sequence=2):
    # Original failure: five additions, then an unsupported replacement.
    # Without a truth verdict, require an actual later recorded observation.
    return ClaimDelta(
        new_claims=tuple(
            NewClaim(f"Independent observed result {i}", "observation", (f"E-{sequence:03d}",)) for i in range(5)
        ),
        deactivate=(ClaimDeactivate("C-016", (f"E-{sequence:03d}",), "state_changed", "<new:0>"),),
    )


@pytest.mark.asyncio
async def test_aiomonitor_valid_updates_commit_bad_replacement_remains_reviewable():
    store = ClaimStore()
    await store.restore(serialize_claims(snapshot(claim("C-016"))))
    result = await commit(store, aiomonitor_delta())
    assert len(result.new_ids) == 5
    assert "C-016" in result.snapshot.state.active_ids
    assert store.get(result.new_ids[0]).grounding == "agent_only"
    assert result.snapshot.state.processed_evidence_seq == 2
    assert result.snapshot.state.last_maintenance_error == "partial_delta"
    assert "current observation replacement" in pending(store)[0]["reason"]
    restored = ClaimStore()
    await restored.restore(json.loads(json.dumps(store.serialize())))
    assert pending(restored) == pending(store)
    for budget in (None, 900, 150):
        brief = render_active_brief(restored.snapshot(), GoalState(), (), brief_budget_chars=budget)
        assert "Maintenance incomplete" not in brief
        if budget:
            assert len(brief) <= budget
    # Next window progresses even when the same bad operation is proposed.
    await commit(restored, aiomonitor_delta(3), sequence=3)
    assert restored.snapshot().state.processed_evidence_seq == 3
    assert len(restored.active_claims()) == 11
    assert len(pending(restored)) == 2  # distinct evidence/reasons are preserved in diagnostics
    # A replacement with a real later observation resolves the pending
    # operation, while retaining its original rejection and resolution revision.
    good = replace(
        aiomonitor_delta(4),
        new_claims=(NewClaim("Verified new result", "observation", ("E-004",)),),
    )
    restored.configure_grounding(
        evidence_lookup=lambda ref: (
            EvidenceRecord(4, "test", "ok", "pytest", action_class="test") if ref == "E-004" else None
        ),
        session_created_paths=frozenset,
    )
    await commit(restored, good, sequence=4)
    assert not pending(restored)
    assert restored.snapshot().state.last_maintenance_ok
    assert "C-016" not in restored.snapshot().state.active_ids
    assert restored.snapshot().state.maintenance_rejections[0]["resolved_revision"]


@pytest.mark.asyncio
async def test_participle_bad_coverage_row_does_not_discard_claim_updates():
    store = ClaimStore()
    before = snapshot(claim("C-008"), claim("C-009"), claim("C-022"), claim("C-023"))
    before = replace(before, state=replace(before.state, requirement_coverage={"K1": RequirementCoverage(("C-008",))}))
    await store.restore(serialize_claims(before))
    delta = ClaimDelta(
        new_claims=(NewClaim("Independent new observation", "observation", ("E-002",)),),
        deactivate=tuple(ClaimDeactivate(cid, ("E-002",), "agent_corrected") for cid in ("C-022", "C-023")),
        requirement_coverage=(("R1", ("<new:0>",)), ("K1", ("C-023", "C-008", "C-009"))),
    )
    required = frozenset({"R1", "K1"})
    result = await commit(store, delta, requirement_ids=required, required_assessment=required)
    assert "C-023" not in result.snapshot.state.active_ids
    assert result.snapshot.state.requirement_coverage["R1"].claim_ids == result.new_ids
    assert result.snapshot.state.requirement_coverage["K1"].claim_ids == ("C-008",)
    assert pending(store)[0]["operation"] == "requirement_coverage"
    await commit(
        store, ClaimDelta(requirement_coverage=(("K1", ("C-008", "C-009")),)), sequence=3, requirement_ids=required
    )
    assert not pending(store)


@pytest.mark.asyncio
async def test_rejected_new_claim_does_not_shift_placeholder_references():
    store = ClaimStore()
    result = await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim("Invalid", "observation", ("E-999",)), NewClaim("Valid", "observation", ("E-002",))),
            requirement_coverage=(("R1", ("<new:0>",)), ("R2", ("<new:1>",))),
        ),
        requirement_ids=frozenset({"R1", "R2"}),
    )
    assert len(result.new_ids) == 1
    assert "R1" not in result.snapshot.state.requirement_coverage
    assert result.snapshot.state.requirement_coverage["R2"].claim_ids == result.new_ids
    assert len(pending(store)) == 2


@pytest.mark.asyncio
async def test_cross_deactivations_cannot_leave_dangling_successors():
    store = ClaimStore()
    await store.restore(serialize_claims(snapshot(claim("C-001"), claim("C-002"))))
    await commit(
        store,
        ClaimDelta(
            deactivate=(
                ClaimDeactivate("C-001", ("E-002",), "agent_corrected", "C-002"),
                ClaimDeactivate("C-002", ("E-002",), "agent_corrected", "C-001"),
            )
        ),
    )
    assert store.snapshot().state.active_ids == ("C-001", "C-002")
    assert all(not c.superseded_by for c in store.active_claims())
    assert len(pending(store)) == 2


@pytest.mark.asyncio
async def test_persistence_error_rolls_back_partial_updates_and_cursor(monkeypatch):
    store = ClaimStore()
    await store.restore(serialize_claims(snapshot(claim("C-016"))))
    before = store.serialize()

    async def fail(**kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(store, "_persist_audit", fail)
    with pytest.raises(OSError):
        await commit(store, aiomonitor_delta())
    assert store.serialize() == before


@pytest.mark.asyncio
async def test_strict_trusted_caller_preserves_atomic_rejection():
    store = ClaimStore()
    await store.restore(serialize_claims(snapshot(claim("C-016"))))
    before = store.serialize()
    with pytest.raises(ClaimCommitError, match="current observation replacement"):
        await store.commit(
            aiomonitor_delta(),
            phase="test",
            evidence_delta_ids=frozenset({"E-002"}),
            processed_evidence_seq=2,
            processed_step=2,
        )
    assert store.serialize() == before


class PartialProbe(MaintenanceProbe):
    async def complete(self, **kwargs):
        reply = await super().complete(**kwargs)
        if kwargs["response_schema"]["title"] != "ClaimMaintenanceDelta":
            return reply
        data, _ = json.JSONDecoder().raw_decode(kwargs["user_prompt"].split("INPUT:\n", 1)[1])
        payload = json.loads(reply.text)
        if not data["evidence_delta"]:
            # A repair with no fresh observation must not manufacture a Claim.
            payload["requirement_coverage"] = [{"requirement_id": "R1", "covered_by": ["C-999"]}]
            return ModelReply(json.dumps(payload))
        payload["new_claims"] = [
            {
                "statement": "New independent observation",
                "kind": "observation",
                "evidence_refs": [data["evidence_delta"][-1]["id"]],
                "verdict": "unverified",
            }
        ]
        payload["requirement_coverage"] = [{"requirement_id": "R1", "covered_by": ["C-999"]}]
        return ModelReply(json.dumps(payload))


@pytest.mark.asyncio
async def test_partial_assessment_survives_restart_and_later_window(tmp_path):
    model = PartialProbe()
    gate = new_gate(tmp_path, model)
    gate.capture_user_input("1", ROOT_TASK)
    gate.observe(observation(tmp_path, test=True))
    result = await gate.update_brief()
    assert result["maintenance_error"] == "partial_delta"
    assert result["processed_evidence_seq"] == 1
    assert gate.state()[STATE]["requirements_pending"]
    assert "Maintenance incomplete" not in result["brief"]
    assert json.loads(await gate.inspect(["maintenance"]))["maintenance_rejections"]
    await gate.aclose()
    gate = new_gate(tmp_path, model)
    gate.observe(observation(tmp_path, test=True))
    result = await gate.update_brief()
    assert result["processed_evidence_seq"] == 2
    assert "pending_maintenance_operations" in model.prompts[-1]
    # Correcting assessment resolves the outstanding row, without erasing history.
    gate.model.complete = MaintenanceProbe().complete
    gate.observe(observation(tmp_path, test=True))
    result = await gate.update_brief()
    assert not result["maintenance_error"]
    assert not gate.state()[STATE]["requirements_pending"]
    await gate.aclose()


@pytest.mark.asyncio
async def test_partial_brief_reaches_actual_next_native_agent_request(tmp_path, monkeypatch):
    from chrys.service.llm.mock import MockResponse
    from compass.adapters.icode.interactive_model import SelectedModel

    host, client, _, _, _ = await host_for(
        tmp_path, monkeypatch, [read(), read(), read(), read(), MockResponse(text="done")]
    )
    model = PartialProbe()

    async def complete(self, **kwargs):
        return await model.complete(**kwargs)

    monkeypatch.setattr(SelectedModel, "complete", complete)
    try:
        await host.run_until_final(ROOT_TASK, timeout=10)
        delivered = briefs(client.call_history[4][0])
        assert all("Maintenance incomplete" not in brief for brief in delivered)
        assert delivered and all("C-999" not in brief for brief in delivered)
        assert "C-999" in await runtime_for(host).gate.inspect(["maintenance"])
        assert runtime_for(host).gate.session.claims.snapshot().state.processed_evidence_seq == 4
    finally:
        await host.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["augment", "conflicts"])
async def test_invalid_independent_update_does_not_discard_valid_addition(field):
    from compass.claims.store import ClaimAugment, ClaimConflict

    bad = ClaimAugment("C-999", ("E-002",)) if field == "augment" else ClaimConflict("<new:0>", "C-999", "invalid")
    store = ClaimStore()
    result = await commit(
        store, ClaimDelta(new_claims=(NewClaim("Valid observation", "observation", ("E-002",)),), **{field: (bad,)})
    )
    assert len(result.new_ids) == 1
    assert pending(store)[0]["operation"] == field
    assert pending(store)[0]["new_claim_bindings"] == {"<new:0>": result.new_ids[0]}
    assert not store.get(result.new_ids[0]).conflicts_with
