"""Removing Claim truth labels must preserve evidence, history and freshness guards."""

import json
from dataclasses import fields, replace

import pytest

from compass.adapters.icode.tui.presentation import brief_entries
from compass.briefing.render import render_active_brief
from compass.claims.coverage import is_weak_coverage
from compass.claims.maintenance import (
    _MAINTENANCE_RESPONSE_SCHEMA,
    parse_maintenance_response,
)
from compass.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    RequirementCoverage,
    parse_claims,
    serialize_claims,
)
from compass.claims.store import (
    ClaimAugment,
    ClaimDelta,
    ClaimStore,
    NewClaim,
    RequirementContradiction,
)
from compass.evidence.models import EvidenceRecord, serialize_evidence
from compass.task_contract.models import GoalState
from tests.integration.compass.test_partial_maintenance import commit


def test_claim_schema_and_operations_no_longer_have_truth_labels():
    for cls in (ClaimRecord, NewClaim, ClaimAugment):
        assert "verdict" not in {f.name for f in fields(cls)}
    for key in ("new_claims", "augment"):
        schema = _MAINTENANCE_RESPONSE_SCHEMA["properties"][key]["items"]
        assert "verdict" not in schema["properties"]
        assert "verdict" not in schema["required"]
        assert "needs_refresh" not in schema["properties"]  # host-owned, not a renamed model verdict
    assert "verdict" in {f.name for f in fields(RequirementContradiction)}
    assert _MAINTENANCE_RESPONSE_SCHEMA["properties"]["contradiction_scan"]["items"]["properties"]["verdict"][
        "enum"
    ] == ["conflict", "compatible"]


@pytest.mark.parametrize(
    "legacy",
    ["supported", "unverified", "contradicted", "stale", "unknown", ["malformed"]],
)
def test_legacy_claim_load_preserves_content_refs_and_conservative_review(legacy):
    old = ClaimRecord(
        "C-001",
        "Original test result",
        "observation",
        "test",
        1,
        grounding="repo_test",
        evidence_refs=("E-001",),
        conflicts_with=("C-002",),
    )
    raw = serialize_claims(ClaimSnapshot(ClaimState(active_ids=(old.id,)), (old,)))
    raw["claims"][0]["verdict"] = legacy
    raw["latest_brief"] = "Historical verdict=supported"
    loaded = parse_claims(raw)
    record = loaded.claims[0]
    assert not hasattr(record, "verdict")
    assert record.statement == old.statement
    assert record.evidence_refs == old.evidence_refs
    assert record.conflicts_with == old.conflicts_with
    assert record.needs_refresh == (legacy != "supported")
    payload = serialize_claims(loaded)
    assert "verdict" not in payload["claims"][0]
    assert parse_claims(json.loads(json.dumps(payload))).claims == loaded.claims
    assert raw["claims"][0]["verdict"] == legacy  # decoder does not rewrite original audit input


def test_legacy_model_output_ignores_obsolete_label_and_cannot_clear_refresh():
    result = parse_maintenance_response(
        json.dumps(
            {
                "new_claims": [
                    {
                        "statement": "An observation",
                        "kind": "observation",
                        "evidence_refs": ["E-002"],
                        "verdict": "supported",
                        "needs_refresh": False,
                    }
                ],
                "augment": [{"id": "C-001", "verdict": "supported", "needs_refresh": False}],
                "merge": [],
                "conflicts": [],
                "contradiction_scan": [],
                "deactivate": [],
            }
        )
    )
    assert len(result.new_claims) == len(result.augment) == 1
    assert not hasattr(result.new_claims[0], "verdict")
    assert not hasattr(result.augment[0], "needs_refresh")


def test_brief_and_ui_no_longer_display_claim_verdict():
    claim = ClaimRecord("C-001", "One check passed", "observation", "test", 1, evidence_refs=("E-001",))
    snapshot = ClaimSnapshot(ClaimState(active_ids=(claim.id,)), (claim,))
    for budget in (None, 15000, 900):
        body = render_active_brief(snapshot, GoalState(), (), brief_budget_chars=budget)
        assert "verdict=" not in body
        assert claim.statement in body
    _, lookup = brief_entries(GoalState(), snapshot, ())
    assert "Verdict" not in str(lookup[claim.id].body)
    assert "supported" not in lookup[claim.id].meta


@pytest.mark.parametrize("mutation", ["refresh", "conflict", "assumption", "superseded", "missing_refs"])
def test_test_provenance_alone_does_not_hide_other_review_signals(mutation):
    claim = ClaimRecord(
        "C-001",
        "One check passed",
        "observation",
        "test",
        1,
        grounding="repo_test",
        evidence_refs=("E-001",),
    )
    coverage = RequirementCoverage((claim.id,), "repo_test")
    assert not is_weak_coverage(coverage, {claim.id: claim})
    updates = {
        "refresh": {"needs_refresh": True},
        "conflict": {"conflicts_with": ("C-002",)},
        "assumption": {"assumes_external_provision": True},
        "superseded": {"superseded_by": "C-002"},
        "missing_refs": {"evidence_refs": ()},
    }
    assert is_weak_coverage(coverage, {claim.id: replace(claim, **updates[mutation])})


@pytest.mark.asyncio
async def test_edit_invalidates_claim_and_metadata_or_same_evidence_cannot_refresh_it():
    evidence = {
        "E-001": EvidenceRecord(1, "test", "ok", "pytest", action_class="test", files=("a.py",)),
        "E-002": EvidenceRecord(2, "change", "ok", "edit_file", files=("a.py",)),
        "E-003": EvidenceRecord(3, "observation", "ok", "read", action_class="read", files=("a.py",)),
        "E-004": EvidenceRecord(4, "test", "ok", "pytest", action_class="test", files=("a.py",)),
    }
    store = ClaimStore(evidence_lookup=evidence.get)
    result = await commit(
        store,
        ClaimDelta(new_claims=(NewClaim("One test passed", "observation", ("E-001",)),)),
        sequence=1,
    )
    cid = result.new_ids[0]
    assert not store.get(cid).needs_refresh
    preview = store.snapshot_for_review(frozenset({"E-002"}))
    assert preview.claims[0].needs_refresh and not store.get(cid).needs_refresh
    await commit(store, ClaimDelta(), sequence=2)
    assert store.get(cid).needs_refresh
    await commit(
        store,
        ClaimDelta(augment=(ClaimAugment(cid, ("E-001",), "Reworded digest"),)),
        sequence=2,
    )
    assert store.get(cid).needs_refresh
    await commit(store, ClaimDelta(augment=(ClaimAugment(cid, ("E-003",)),)), sequence=3)
    assert store.get(cid).needs_refresh  # reading a file does not rerun its tests
    await commit(store, ClaimDelta(augment=(ClaimAugment(cid, ("E-004",)),)), sequence=4)
    assert not store.get(cid).needs_refresh
    assert "E-001" in store.get(cid).evidence_refs  # original observation retained


@pytest.mark.asyncio
async def test_new_claim_cannot_recycle_pre_edit_result_in_same_window():
    evidence = {
        "E-001": EvidenceRecord(1, "test", "ok", "pytest", action_class="test", files=("a.py",)),
        "E-002": EvidenceRecord(2, "change", "ok", "edit_file", files=("a.py",)),
    }
    store = ClaimStore(evidence_lookup=evidence.get)
    result = await store.commit(
        ClaimDelta(new_claims=(NewClaim("One test passed", "observation", ("E-001",)),)),
        phase="test",
        evidence_delta_ids=frozenset(evidence),
        processed_evidence_seq=2,
        processed_step=2,
    )
    assert result.snapshot.claims[0].needs_refresh
    assert "E-002" in result.snapshot.claims[0].evidence_refs


@pytest.mark.asyncio
async def test_legacy_outbox_reprojects_once_without_model_or_rewriting_history(
    tmp_path,
):
    from copy import deepcopy

    from compass.gate.controller import STATE
    from compass.state import STATE_KEY
    from compass.task_contract.models import GoalConclusion
    from tests.integration.compass.support import MaintenanceProbe
    from tests.integration.compass.test_flat_gate import new_gate

    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    session = await gate.ready()
    await session.goals.replace(GoalState("A goal", (GoalConclusion("A requirement", tag="criteria"),)))
    claim = ClaimRecord("C-001", "An observation", "observation", "test", 1, evidence_refs=("E-001",))
    await session.evidence.restore(
        serialize_evidence((EvidenceRecord(1, "observation", "ok", "read", files=("a.py",)),))
    )
    await session.claims.restore(serialize_claims(ClaimSnapshot(ClaimState(active_ids=(claim.id,)), (claim,))))
    gate.save()
    gate.queue_brief(session)
    gate.save()
    state = gate.state()[STATE]
    old_claim = state["core"][STATE_KEY]["claims"]["claims"][0]
    old_claim.pop("needs_refresh")
    old_claim["verdict"] = "supported"
    old_delivery = state["delivery"]["latest"]
    old_delivery.pop("claim_projection_version")
    old_delivery["body"] = "[grounding=repo · verdict=supported] An observation"
    old_delivery["text"] = old_delivery["body"]
    original = deepcopy(old_delivery)
    # Persist a genuine pre-migration checkpoint rather than letting save()
    # reserialize it with the current dataclass.
    gate.store.save(state)
    await gate.aclose()
    restored = new_gate(tmp_path, probe)
    try:
        latest = await restored.prepare_brief_for_request()
        assert latest["claim_projection_version"] == 14
        assert latest["sequence"] == original["sequence"] + 1
        assert "verdict=" not in latest["text"] and "An observation" in latest["text"]
        assert not probe.prompts
        assert await restored.prepare_brief_for_request() == latest
        assert original["body"] == "[grounding=repo · verdict=supported] An observation"
        assert "verdict" not in restored.state()[STATE]["core"][STATE_KEY]["claims"]["claims"][0]
    finally:
        await restored.aclose()


@pytest.mark.asyncio
async def test_change_claim_is_not_invalidated_by_its_own_edit_but_is_by_later_edit():
    evidence = {f"E-{i:03d}": EvidenceRecord(i, "change", "ok", "edit_file", files=("a.py",)) for i in (1, 2)}
    store = ClaimStore(evidence_lookup=evidence.get)
    result = await commit(
        store,
        ClaimDelta(new_claims=(NewClaim("Changed default to 3", "observation", ("E-001",)),)),
        sequence=1,
    )
    cid = result.new_ids[0]
    assert not store.get(cid).needs_refresh
    await commit(store, ClaimDelta(), sequence=2)
    assert store.get(cid).needs_refresh


@pytest.mark.asyncio
async def test_opaque_write_does_not_invalidate_a_conversation_only_decision():
    evidence = {"E-002": EvidenceRecord(2, "change", "ok", "shell", opaque_write=True)}
    store = ClaimStore(evidence_lookup=evidence.get)
    decision = ClaimRecord("C-001", "Use the public API", "stated", "test", 1)
    await store.restore(serialize_claims(ClaimSnapshot(ClaimState(active_ids=(decision.id,)), (decision,))))
    await commit(store, ClaimDelta(), sequence=2)
    assert not store.get(decision.id).needs_refresh
