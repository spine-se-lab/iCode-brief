"""Public/minimized Vulture regressions; no hidden tests or reference solution."""

import json
from dataclasses import replace

import pytest

from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCoverage, serialize_claims
from compass.claims.store import ClaimDeactivate, ClaimDelta, ClaimStore, NewClaim
from compass.evidence.actions import is_test_command, opaque_command_reports_test_failure
from compass.evidence.models import EvidenceRecord
from compass.session import CompassSession
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.support import MaintenanceProbe
from tests.integration.compass.test_failure_review import ReplacingModel, failed_observation
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_partial_maintenance import commit, pending

COMMAND = (
    "cat > tests/test_paths.py <<'PY'\n# test fixture\nPY\npython -m pytest -q tests/test_paths.py 2>&1 | tail -40"
)
ABORT = (
    "INTERNALERROR> Traceback (most recent call last):\n"
    'INTERNALERROR>   File "/env/lib/python3.12/site-packages/_pytest/main.py", line 285, in wrap_session\n'
    "INTERNALERROR> NotImplementedError: cannot instantiate 'WindowsPath' on your system\n"
    "2 passed in 0.15s\n[exit_code: 3]"
)


@pytest.mark.parametrize(
    "output, expected",
    [
        (ABORT, True),
        ("\x1b[31m" + ABORT + "\x1b[0m", True),
        ("INTERNALERROR> example in a source file", False),
        ("Traceback (most recent call last):\nRuntimeError: patch failed", False),
        (ABORT.replace("_pytest/", "my_script/"), False),
        ("2 passed in 0.15s", False),
    ],
)
def test_pytest_abort_report_is_not_a_success_or_arbitrary_error(output, expected):
    assert opaque_command_reports_test_failure(COMMAND, output) is expected
    assert not is_test_command(COMMAND)


@pytest.mark.parametrize(
    "command", ["cat test.log; exit 3", "grep INTERNALERROR test.log", 'printf "pytest crashed"; exit 3']
)
def test_reading_abort_text_does_not_become_new_execution(command):
    assert not opaque_command_reports_test_failure(command, ABORT)


@pytest.mark.asyncio
async def test_abort_enters_brief_and_survives_restore_and_later_green_run(tmp_path):
    gate = new_gate(tmp_path, ReplacingModel())
    gate.capture_user_input("1", "Preserve supported paths.")
    gate.observe(replace(failed_observation(tmp_path), arguments={"command": COMMAND}, result=ABORT, exit_code=3))
    result = await gate.update_brief()
    assert result["failure_review"][0]["original_output"] == ABORT
    assert "E-001" in gate.latest_brief()["body"]
    await gate.aclose()
    restored = new_gate(tmp_path, ReplacingModel())
    restored.observe(replace(failed_observation(tmp_path), result="2 passed", exit_code=0))
    try:
        review = await restored.review_brief()
        assert review["failure_evidence_ids"] == ["E-001"]
        assert ABORT in await restored.inspect(["failure_review"]) or "WindowsPath" in await restored.inspect(
            ["failure_review"]
        )
        assert "Failure review" not in restored.latest_brief()["body"]
        assert "INTERNALERROR" in await restored.inspect(["failure_review"])
    finally:
        await restored.aclose()


@pytest.mark.asyncio
async def test_corrected_references_resolve_same_new_claim_including_legacy_key():
    store = ClaimStore()
    bad = NewClaim(
        "Suite passed after an expectation edit; defaults remain unverified.", "observation", ("E-002", "E-999")
    )
    await commit(store, ClaimDelta(new_claims=(bad,)))
    saved = store.serialize()
    # Previous releases keyed the whole payload, including the invalid reference.
    saved["state"]["maintenance_rejections"][0]["key"] = "new_claims:" + json.dumps(
        saved["state"]["maintenance_rejections"][0]["payload"], sort_keys=True
    )
    restored = ClaimStore()
    await restored.restore(saved)
    fixed = replace(bad, evidence_refs=("E-003",), evidence_digest="Actual later recorded result")
    await commit(restored, ClaimDelta(new_claims=(fixed,)), sequence=3)
    assert not pending(restored)
    audit = restored.snapshot().state.maintenance_rejections[0]
    assert audit["payload"]["evidence_refs"] == ["E-002", "E-999"]
    assert audit["resolution"] == "validated_corrected_operation"
    assert audit["resolved_revision"] == 2


@pytest.mark.asyncio
async def test_different_assertion_or_invalid_repair_cannot_clear_rejection():
    store = ClaimStore()
    bad = NewClaim("Original assertion", "observation", ("E-999",))
    await commit(store, ClaimDelta(new_claims=(bad,)))
    await commit(
        store, ClaimDelta(new_claims=(NewClaim("Different assertion", "observation", ("E-003",)),)), sequence=3
    )
    assert len(pending(store)) == 1
    await commit(store, ClaimDelta(new_claims=(replace(bad, evidence_refs=("E-004",)), bad)), sequence=4)
    assert pending(store)  # One accepted proposal cannot hide a still-rejected sibling.


@pytest.mark.asyncio
async def test_old_baseline_evidence_cannot_retire_claim_even_with_current_successor():
    store = ClaimStore()
    old = ClaimRecord("C-003", "Pre-change baseline passed.", "observation", "test", 1, evidence_refs=("E-001",))
    await store.restore(serialize_claims(ClaimSnapshot(ClaimState(active_ids=("C-003",)), (old,))))
    store.configure_grounding(
        evidence_lookup=lambda ref: EvidenceRecord(int(ref[2:]), "test", "ok", "pytest", action_class="test"),
        session_created_paths=frozenset,
    )
    await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim("Later candidate passed.", "observation", ("E-002",)),),
            deactivate=(ClaimDeactivate("C-003", ("E-001",), "state_changed", "<new:0>"),),
        ),
        retrieved_evidence_ids=frozenset({"E-001"}),
    )
    assert "C-003" in store.snapshot().state.active_ids
    assert "disjoint_evidence" in pending(store)[0]["reason"]


def test_review_pairs_full_every_save_requirement_with_scoped_claims():
    # Original public wording; deliberately do NOT encode a hidden oracle for
    # whether a backup means the previous or the current version.
    requirement = (
        "On every successful save, both a backup and metadata hash must be written, even on the very first save."
    )
    claim = ClaimRecord(
        "C-009", "A first-save test checks that the backup exists.", "observation", "test", 9, evidence_refs=("E-009",)
    )
    snapshot = ClaimSnapshot(
        ClaimState(
            active_ids=("C-009",), requirement_coverage={"R1": RequirementCoverage(("C-009",), "original_test")}
        ),
        (claim,),
    )

    class Session:
        def _current_claims(self):
            return snapshot

        class goals:
            @staticmethod
            def snapshot():
                return GoalState(conclusions=(GoalConclusion(content=requirement, tag="criteria"),))

    view = CompassSession.review_requirements(Session())
    assert view["requirements"] == [{"id": "R1", "requirement": requirement, "claim_ids": ["C-009"]}]
    assert view["claims"][0]["statement"] == claim.statement
    assert view["claims"][0]["evidence_refs"] == ["E-009"]
    assert "later operations on changed inputs" in view["guidance"]
    assert "not only existence" in view["guidance"]
    assert "multiple readings" in view["guidance"]


@pytest.mark.asyncio
async def test_tool_review_returns_contract_comparison_without_another_model_call(tmp_path):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    gate.capture_user_input("1", "Every save writes a backup, including the first save.")
    await gate.update_requirements()
    calls = len(probe.prompts)
    try:
        result = await gate.review_brief()
        assert result["contract_review"]["requirements"]
        assert len(probe.prompts) == calls
        assert result["advisory_only"]
    finally:
        await gate.aclose()
