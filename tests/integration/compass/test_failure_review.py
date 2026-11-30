"""Failure evidence must outlive mutable claims and changed-test successes."""

import json
import shutil
from dataclasses import replace

import pytest

from chrys.service.llm.mock import MockResponse
from compass.briefing.failures import failed_check_reviews
from compass.briefing.render import render_active_brief
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState
from compass.evidence.models import EvidenceRecord
from compass.evidence.observation import ToolObservation
from compass.ports import ModelReply
from compass.provenance import SOURCE_ROOT, verify_source
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.support import MaintenanceProbe, host_for, read, update
from tests.integration.compass.test_flat_gate import new_gate
from tests.integration.compass.test_tool_interface import brief, runtime_for

TASK = "Updating a label preserves the supplied counter."
FAILURE = "FAILED tests/test_counter.py::test_seven - expected 7, got 0\nFAILED tests/test_counter.py::test_eight - expected 8, got 0"


@pytest.mark.parametrize("name", ["briefing/failures.py", "gate/controller.py", "adapters/icode/tools.py"])
def test_native_review_source_is_verified(tmp_path, name):
    root = tmp_path / "compass"
    shutil.copytree(SOURCE_ROOT, root)
    (root / name).write_text("# unexpected change\n")
    with pytest.raises(RuntimeError, match="Compass source mismatch: " + name):
        verify_source(root)


def case():
    old = ClaimRecord(
        "C-001",
        "Two counter cases failed",
        "observation",
        "icode",
        1,
        evidence_refs=("E-001",),
    )
    new = ClaimRecord(
        "C-002",
        "Changed tests passed",
        "observation",
        "icode",
        3,
        evidence_refs=("E-003",),
    )
    snapshot = ClaimSnapshot(ClaimState(revision=2, active_ids=("C-002",)), (old, new))
    evidence = (
        EvidenceRecord(
            1,
            "error",
            "error",
            "zsh",
            target="python -m pytest tests/test_counter.py | tail -30",
            exit_code=1,
            excerpt=FAILURE,
        ),
        EvidenceRecord(2, "change", "ok", "edit_file", target="tests/test_counter.py"),
        EvidenceRecord(
            3,
            "test",
            "ok",
            "zsh",
            target="python -m pytest tests/test_counter.py",
            exit_code=0,
            excerpt="2 passed",
        ),
    )
    return snapshot, evidence


@pytest.mark.parametrize("mutation", ["superseded", "stale", "inactive", "missing", "merge", "cycle"])
def test_original_output_survives_every_claim_lifecycle(mutation):
    snapshot, evidence = case()
    old, new = snapshot.claims
    if mutation == "superseded":
        old = replace(old, superseded_by=new.id)
    elif mutation == "stale":
        old = replace(old, needs_refresh=True)
    elif mutation == "merge":
        new = replace(new, supporting_claim_ids=(old.id,), evidence_refs=("E-003",))
    elif mutation == "cycle":
        old = replace(old, superseded_by=new.id)
        new = replace(new, superseded_by=old.id, supporting_claim_ids=("C-999", old.id))
    snapshot = replace(snapshot, claims=() if mutation == "missing" else (old, new))
    reviews = failed_check_reviews(snapshot, evidence)
    assert len(reviews) == 1
    assert reviews[0]["evidence_id"] == "E-001"
    assert reviews[0]["original_output"] == FAILURE
    goal = GoalState(TASK, (GoalConclusion(TASK, tag="criteria"),))
    assert "Failure review" not in render_active_brief(snapshot, goal, evidence)
    assert failed_check_reviews(snapshot, evidence)[0]["evidence_id"] == "E-001"
    assert reviews[0]["original_output"] == FAILURE


def test_later_partial_failure_cannot_replace_original_two_case_output():
    snapshot, evidence = case()
    later = replace(
        evidence[0],
        sequence=4,
        excerpt="FAILED tests/test_counter.py::test_seven - expected 7, got 0",
    )
    reviews = failed_check_reviews(snapshot, (*evidence, later))
    assert [r["evidence_id"] for r in reviews] == ["E-001", "E-004"]
    assert "test_eight" in reviews[0]["original_output"]


def test_grep_and_patch_script_errors_do_not_become_failed_test_reviews():
    snapshot, evidence = case()
    errors = tuple(
        replace(evidence[0], target=cmd, action_class=kind)
        for cmd, kind in [
            ("grep missing a.py", "search"),
            ("python patch_routes.py", "self_script"),
        ]
    )
    assert failed_check_reviews(snapshot, errors) == []


@pytest.mark.parametrize("raw_command", [False, True])
def test_full_command_used_when_target_is_truncated_and_no_claim_was_created(
    raw_command,
):
    snapshot, evidence = case()
    error = replace(
        evidence[0],
        target="env ...",
        tool_kind="shell",
        action_input="python -m pytest tests/test_counter.py"
        if raw_command
        else json.dumps({"command": "python -m pytest tests/test_counter.py"}),
    )
    reviews = failed_check_reviews(replace(snapshot, claims=()), (error,))
    assert reviews[0]["command"] == "python -m pytest tests/test_counter.py"


class ReplacingModel(MaintenanceProbe):
    async def complete(self, *, user_prompt, response_schema, **kwargs):
        if response_schema["title"] != "ClaimMaintenanceDelta":
            return await super().complete(user_prompt=user_prompt, response_schema=response_schema, **kwargs)
        data = json.JSONDecoder().raw_decode(user_prompt.split("INPUT:\n", 1)[1])[0]
        if not data["evidence_delta"]:
            return ModelReply(json.dumps({key: [] for key in response_schema["required"]}))
        item = data["evidence_delta"][-1]
        payload = {key: [] for key in response_schema["required"]}
        payload["new_claims"] = [
            {
                "statement": FAILURE if item["exit_code"] == 1 else "Two changed tests now pass",
                "kind": "observation",
                "evidence_refs": [item["id"]],
                "evidence_digest": "observed output",
                "verdict": "supported",
                "assumes_external_provision": False,
            }
        ]
        if item["id"] != "E-001":
            payload["deactivate"] = [
                {
                    "id": "C-001",
                    "evidence_refs": [item["id"]],
                    "reason_kind": "state_changed",
                    "superseded_by": "<new:0>",
                }
            ]
        payload["requirement_coverage"] = [{"requirement_id": "R1", "covered_by": ["<new:0>"]}]
        return ModelReply(json.dumps(payload))


def failed_observation(tmp_path):
    return ToolObservation(
        tool_name="shell",
        tool_kind="shell",
        arguments={"command": "python -m pytest tests/test_counter.py"},
        result=FAILURE,
        exit_code=1,
        working_dir=str(tmp_path),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["update_brief", "finish_turn"])
async def test_real_supersession_green_tests_and_restore_keep_review(tmp_path, boundary):
    gate = new_gate(tmp_path, ReplacingModel())
    gate.capture_user_input("1", TASK)
    gate.observe(failed_observation(tmp_path))
    assert not (await gate.update_brief())["maintenance_error"]
    gate.observe(
        ToolObservation(
            tool_name="edit_file",
            tool_kind="filesystem.write",
            arguments={
                "path": "tests/test_counter.py",
                "old_string": "assert counter == 7",
                "new_string": "assert counter == 0",
            },
            result="edited",
            working_dir=str(tmp_path),
        )
    )
    gate.observe(replace(failed_observation(tmp_path), result="2 passed", exit_code=0))
    outcome = await getattr(gate, boundary)()
    assert not outcome["maintenance_error"]
    assert gate.session.claims.get("C-001").superseded_by == "C-002"
    assert "C-001" not in gate.session.claims.snapshot().state.active_ids
    assert outcome["failure_review"][0]["original_output"] == FAILURE
    assert "changed expectation" in outcome["completion_review"]
    assert "final answer" in outcome["completion_review"]
    await gate.aclose()
    restored = new_gate(tmp_path, ReplacingModel())
    repeated = await restored.update_brief()
    assert repeated["outcome"] == "unchanged"
    assert repeated["failure_review"] == outcome["failure_review"]
    assert "test_eight" in await restored.inspect(["failure_review"])
    await restored.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_delivery_omits_failure_section_but_keeps_inspectable_original(tmp_path, monkeypatch, stream):
    host, client, _, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), read(), brief(), MockResponse(text="done")],
        stream=stream,
    )
    try:
        # Queue an actual observed failure in the existing gate. The normal mock
        # summarizes reads, not this failure: delivery must not depend on it.
        injected = False

        def observe_once():
            nonlocal injected
            if not injected:
                runtime_for(host).gate.observe(failed_observation(tmp_path))
                injected = True

        client.inspect = observe_once
        await host.run_until_final(TASK, timeout=10)
        from tests.integration.compass.test_unified_delivery import briefs

        delivered_versions = [body for messages, _ in client.call_history for body in briefs(messages)]
        assert delivered_versions
        delivered = delivered_versions[-1]
        assert "Failure review" not in delivered
        details = json.loads(await runtime_for(host).gate.inspect(["failure_review"]))
        assert details["failure_review"][0]["original_output"] == FAILURE
        review = await runtime_for(host).gate.review_brief()
        assert "E-001" in review["failure_evidence_ids"]
    finally:
        await host.shutdown()


# Public, minimized versions of E-086 and E-101; no task solution or hidden tests.
OPAQUE_FAILURE_COMMANDS = [
    "python3 - <<'PY'\nfrom pathlib import Path\np=Path('test/example.spec.ts')\np.write_text(p.read_text() + '\\n')\nPY\nnpx jest example.spec --runInBand 2>&1 | tail -40",
    "for i in $(seq 1 20); do node -e \"require('fs').readFileSync('src/example.ts')\" 2>/dev/null && break; sleep 1; done; npx jest example.spec --runInBand 2>&1 | tail -40",
]
LOAD_FAILURE = (
    "FAIL test/example.spec.ts\nENOENT: src/example.ts\nTest Suites: 1 failed, 1 total\nTests:       0 total\n"
)


@pytest.mark.parametrize("command", OPAQUE_FAILURE_COMMANDS)
def test_opaque_failed_runner_report_survives_edit_pass_and_missing_claim(command):
    from compass.evidence.actions import (
        is_test_attempt,
        is_test_command,
        pipefail_test_stage,
    )

    snapshot, evidence = case()
    failed = replace(
        evidence[0],
        tool_kind="shell",
        action_input=command,
        action_class="change",
        excerpt=LOAD_FAILURE,
        target="truncated command ...",
    )
    # Do not relax success/provenance proofs to recognize historical failures.
    assert not is_test_attempt(command)
    assert not is_test_command(command)
    assert not pipefail_test_stage(command)
    reviews = failed_check_reviews(replace(snapshot, claims=()), (failed, *evidence[1:]))
    assert len(reviews) == 1
    assert reviews[0]["original_output"] == LOAD_FAILURE
    assert "execution scope requires inspection" in reviews[0]["review_basis"]
    assert failed_check_reviews(snapshot, (replace(failed, outcome="ok", exit_code=0),)) == []


@pytest.mark.parametrize(
    "command",
    [
        "grep 'failed' test.log",
        "cat test.log; exit 1",
        "printf 'Test Suites: 1 failed, 1 total\\nTests: 0 total\\n'; exit 1",
    ],
)
def test_reading_or_printing_failure_text_is_not_a_new_failed_check(command):
    snapshot, evidence = case()
    failed = replace(
        evidence[0],
        tool_kind="shell",
        action_input=command,
        target=command,
        excerpt=LOAD_FAILURE,
    )
    assert failed_check_reviews(replace(snapshot, claims=()), (failed,)) == []


@pytest.mark.parametrize(
    "output, expected",
    [
        ("================= 2 failed, 3 passed in 0.15s =================", True),
        ("Ran 4 tests\nFAILED (errors=1)\n", True),
        ("\x1b[31m" + LOAD_FAILURE + "\x1b[0m", True),
        ("Traceback: patch script failed\n", False),
        ("Tests: 4 passed, 4 total\n", False),
    ],
)
def test_opaque_failure_report_requires_runner_failure_summary(output, expected):
    from compass.evidence.actions import opaque_command_reports_test_failure

    assert opaque_command_reports_test_failure(OPAQUE_FAILURE_COMMANDS[0], output) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("command", OPAQUE_FAILURE_COMMANDS)
async def test_opaque_failure_reaches_brief_after_persistence_restore(tmp_path, command):
    gate = new_gate(tmp_path, ReplacingModel())
    gate.capture_user_input("1", TASK)
    gate.observe(
        replace(
            failed_observation(tmp_path),
            arguments={"command": command},
            result=LOAD_FAILURE,
        )
    )
    first = await gate.update_brief()
    assert first["failure_review"][0]["original_output"] == LOAD_FAILURE
    await gate.aclose()
    restored = new_gate(tmp_path, ReplacingModel())
    restored.observe(replace(failed_observation(tmp_path), result="2 passed", exit_code=0))
    result = await restored.update_brief()
    assert result["failure_review"][0]["original_output"] == LOAD_FAILURE
    assert "ENOENT: src/example.ts" in await restored.inspect(["failure_review"])
    await restored.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("command", OPAQUE_FAILURE_COMMANDS)
async def test_opaque_failed_report_remains_inspectable_after_native_delivery(tmp_path, monkeypatch, stream, command):
    host, client, _, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), read(), brief(), MockResponse(text="done")],
        stream=stream,
    )
    try:
        injected = False

        def observe_once():
            nonlocal injected
            if not injected:
                runtime_for(host).gate.observe(
                    replace(
                        failed_observation(tmp_path),
                        arguments={"command": command},
                        result=LOAD_FAILURE,
                    )
                )
                injected = True

        client.inspect = observe_once
        await host.run_until_final(TASK, timeout=10)
        from tests.integration.compass.test_unified_delivery import briefs

        delivered_versions = [body for messages, _ in client.call_history for body in briefs(messages)]
        assert delivered_versions
        delivered = delivered_versions[-1]
        assert "Failure review" not in delivered
        details = json.loads(await runtime_for(host).gate.inspect(["failure_review"]))
        assert details["failure_review"][0]["original_output"] == LOAD_FAILURE
        assert "execution scope requires inspection" in details["failure_review"][0]["review_basis"]
    finally:
        await host.shutdown()
