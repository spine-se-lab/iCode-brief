"""Minimized public command/rejection shapes from SuperJSON; no hidden tests."""

import json
from dataclasses import replace

import pytest

from compass.briefing.failures import failed_check_reviews
from compass.briefing.render import render_active_brief_with_actions
from compass.claims.models import ClaimSnapshot, serialize_claims
from compass.claims.store import ClaimDeactivate, ClaimDelta, ClaimStore, NewClaim
from compass.evidence.actions import classify_shell
from compass.evidence.models import EvidenceRecord
from compass.gate.controller import STATE
from compass.ports import ModelReply
from compass.task_contract.models import GoalState
from tests.integration.compass.support import ROOT_TASK, MaintenanceProbe
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_partial_maintenance import (
    claim,
    commit,
    pending,
    snapshot,
)

NODE = "node --input-type=module <<'EOF'\nimport assert from 'node:assert/strict';\nassert.equal(1, 2);\nEOF"
BUILD = "npx tsc --noEmit && npm run build >/tmp/build-final.log 2>&1; status=$?; tail -40 /tmp/build-final.log; echo build_status=$status"


@pytest.mark.parametrize(
    "command",
    [
        "npx tsc --noEmit",
        "npm run build",
        BUILD,
        NODE,
        "node -e 'throw Error()'",
        "npm run build && " + NODE,
    ],
)
def test_check_commands_are_observations_not_original_tests(command):
    assert classify_shell(command) == "reproduce"


@pytest.mark.parametrize(
    "command",
    [
        "npx tsc --noEmit >src/result.ts",
        "npm run build >package.json",
        "npm run build && rm src/index.ts",
    ],
)
def test_real_source_writes_still_win(command):
    assert classify_shell(command) == "change"


@pytest.mark.parametrize(
    "command",
    [
        'echo "npx tsc --noEmit"',
        'grep "node --eval" README.md',
        "tsc --help",
        "node --version",
        'echo "npm run build" >output.log',
    ],
)
def test_mentions_and_help_do_not_become_checks(command):
    assert classify_shell(command) != "reproduce"


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["npx tsc --noEmit", BUILD, NODE])
async def test_new_check_can_replace_earlier_non_test_observation(command):
    records = {
        "E-001": EvidenceRecord(1, "observation", "ok", "old", action_class="read"),
        "E-002": EvidenceRecord(2, "observation", "ok", command, action_class=classify_shell(command)),
    }
    store = ClaimStore(evidence_lookup=records.get)
    await store.restore(serialize_claims(snapshot(claim("C-001"))))
    delta = ClaimDelta(
        new_claims=(NewClaim("Current check result", "observation", ("E-002",)),),
        deactivate=(ClaimDeactivate("C-001", ("E-002",), "state_changed", "<new:0>"),),
    )
    await commit(store, delta)
    assert not pending(store)
    assert "C-001" not in store.snapshot().state.active_ids
    assert all(c.grounding != "repo_test" for c in store.active_claims())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identity,refs",
    [
        ("C-013", ("E-002", "E-003")),
        ("C-014", ("E-002", "E-003")),
        ("C-015", ("E-002",)),
    ],
)
async def test_three_disjoint_reference_shapes_stay_rejected(identity, refs):
    records = {
        f"E-{i:03d}": EvidenceRecord(i, "observation", "ok", "check", action_class="reproduce") for i in range(1, 5)
    }
    store = ClaimStore(evidence_lookup=records.get)
    await store.restore(serialize_claims(snapshot(claim(identity))))
    await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim("Replacement", "observation", ("E-004",)),),
            deactivate=(ClaimDeactivate(identity, refs, "state_changed", "<new:0>"),),
        ),
        sequence=4,
        retrieved_evidence_ids=frozenset(records),
    )
    assert identity in store.snapshot().state.active_ids
    assert len(pending(store)) == 1
    reason = pending(store)[0]["reason"]
    assert "disjoint_evidence" in reason and "E-004" in reason and "E-002" in reason


def test_old_e102_classification_is_reviewable_without_rewriting_history():
    failure = EvidenceRecord(
        102,
        "error",
        "error",
        "node probe",
        tool_kind="shell",
        action_class="other",
        action_input=NODE,
        exit_code=1,
        excerpt="AssertionError: expected 2, actual 1",
    )
    later = EvidenceRecord(
        104,
        "observation",
        "ok",
        "node",
        tool_kind="shell",
        action_class="reproduce",
        action_input=NODE,
        exit_code=0,
    )
    review = failed_check_reviews(ClaimSnapshot(), (failure, later))
    assert [r["evidence_id"] for r in review] == ["E-102"]
    assert review[0]["original_output"] == failure.excerpt
    assert failure.action_class == "other"


@pytest.mark.parametrize("budget", [None, 15000, 900, 150])
def test_no_rejection_details_or_summary_in_any_brief_budget(budget):
    empty = ClaimSnapshot()
    dirty = replace(
        empty,
        state=replace(
            empty.state,
            maintenance_rejections=(
                {
                    "key": "deactivate:C-003",
                    "operation": "deactivate",
                    "payload": {"id": "C-003"},
                    "reason": "disjoint_evidence",
                },
            ),
        ),
    )
    assert render_active_brief_with_actions(
        dirty, GoalState(), (), brief_budget_chars=budget
    ) == render_active_brief_with_actions(empty, GoalState(), (), brief_budget_chars=budget)
    assert dirty.state.maintenance_rejections


class RepairProbe(MaintenanceProbe):
    def __init__(self, *, correct):
        super().__init__()
        self.correct = correct
        self.repairs = []

    async def complete(self, **kwargs):
        if kwargs["user_prompt"].startswith("Dedicated bounded recovery"):
            self.repairs.append(kwargs["user_prompt"])
            payload = {key: [] for key in kwargs["response_schema"]["required"]}
            if self.correct:
                payload["deactivate"] = [
                    {
                        "id": "C-001",
                        "evidence_refs": ["E-002"],
                        "reason_kind": "state_changed",
                        "superseded_by": "C-002",
                    }
                ]
            return ModelReply(json.dumps(payload))
        return await super().complete(**kwargs)


async def seeded_gate(tmp_path, probe):
    gate = new_gate(tmp_path, probe)
    gate.capture_user_input("1", ROOT_TASK)
    await gate.update_requirements()
    session = gate.session
    # Evidence records already processed, exactly the final-review no-new-delta case.
    await session.evidence.restore(
        [
            {
                "tool_name": "read",
                "sequence": 1,
                "kind": "observation",
                "outcome": "ok",
                "target": "before",
                "action_class": "read",
            },
            {
                "tool_name": "read",
                "sequence": 2,
                "kind": "observation",
                "outcome": "ok",
                "target": "after",
                "action_class": "read",
            },
        ]
    )
    await session.claims.restore(serialize_claims(snapshot(claim("C-001"))))
    await commit(
        session.claims,
        ClaimDelta(
            new_claims=(NewClaim("Later result", "observation", ("E-002",)),),
            deactivate=(ClaimDeactivate("C-001", ("E-002",), "state_changed", ""),),
        ),
    )
    gate.queue_brief(session)
    gate.save()
    return gate


@pytest.mark.asyncio
async def test_final_review_repairs_without_new_evidence_and_keeps_diagnostics(
    tmp_path,
):
    probe = RepairProbe(correct=True)
    gate = await seeded_gate(tmp_path, probe)
    try:
        await gate.review_brief()
        assert len(probe.repairs) == 1
        assert not pending(gate.session.claims)
        assert gate.session.claims.snapshot().state.maintenance_rejections[0]["resolved_revision"]
        assert "missing_successor" in probe.repairs[0]
        assert "Maintenance incomplete" not in gate.latest_brief()["body"]
        await gate.review_brief()
        assert len(probe.repairs) == 1
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_noop_recovery_is_bounded_across_restart_and_does_not_hide_rejections(
    tmp_path,
):
    probe = RepairProbe(correct=False)
    gate = await seeded_gate(tmp_path, probe)
    await gate.review_brief()
    await gate.aclose()
    restored = new_gate(tmp_path, probe)
    try:
        for _ in range(4):
            await restored.review_brief()
        assert len(probe.repairs) == 2
        assert pending(restored.session.claims)
        assert restored.state()[STATE]["maintenance_recovery_attempts"]["deactivate:C-001"] == 2
        details = await restored.inspect(["maintenance"])
        assert json.loads(details)["recovery_attempts"]["deactivate:C-001"] == 2
        assert json.loads(details)["recovery_limit_per_operation"] == 2
        assert "missing_successor" in details
        assert "missing_successor" not in restored.latest_brief()["body"]
    finally:
        await restored.aclose()


@pytest.mark.asyncio
async def test_old_delivery_cache_is_reprojected_without_erasing_rejection(tmp_path):
    gate = await seeded_gate(tmp_path, RepairProbe(correct=False))
    try:
        latest = gate.state()[STATE]["delivery"]["latest"]
        latest.update(
            claim_projection_version=10,
            body="Maintenance incomplete: old raw payload",
            text="Maintenance incomplete: old raw payload",
        )
        result = await gate.prepare_brief_for_request()
        assert result["claim_projection_version"] == 14
        assert "Maintenance incomplete" not in result["body"]
        assert "Maintenance incomplete" not in result["text"]
        assert pending(gate.session.claims)
        assert not gate.model.repairs
    finally:
        await gate.aclose()


@pytest.mark.asyncio
async def test_failed_recovery_keeps_valid_updates_and_spends_bounded_attempt(tmp_path):
    class FailingRepair(RepairProbe):
        async def complete(self, **kwargs):
            if kwargs["user_prompt"].startswith("Dedicated bounded recovery"):
                self.repairs.append(kwargs["user_prompt"])
                raise RuntimeError("synthetic recovery outage")
            return await super().complete(**kwargs)

    probe = FailingRepair(correct=False)
    gate = await seeded_gate(tmp_path, probe)
    try:
        before = gate.session.claims.snapshot().claims
        result = await gate.review_brief()
        assert result["outcome"] == "review_incomplete"
        assert gate.session.claims.snapshot().claims == before
        assert pending(gate.session.claims)
        assert gate.state()[STATE]["maintenance_recovery_attempts"]["deactivate:C-001"] == 1
        assert gate.latest_brief() is not None
    finally:
        await gate.aclose()
