"""Public Eicrud run regressions; synthetic outputs, no hidden test material."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.tools import make_extension
from compass.claims.maintenance import _evidence_payload
from compass.claims.store import ClaimDelta, ClaimStore, NewClaim
from compass.evidence.models import EvidenceRecord
from compass.evidence.observation import ToolObservation, record_observation
from compass.evidence.tracker import EvidenceTracker
from compass.gate.controller import STATE
from tests.integration.compass.support import host_for
from tests.integration.compass.test_adapter_information import (
    attached as attached,
)
from tests.integration.compass.test_adapter_information import (
    call_for,
    deliver,
    records,
    result_for,
)
from tests.integration.compass.test_tool_interface import results


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "ls -la test/core/ >/dev/null 2>&1; sync; ", "cd /app && "])
@pytest.mark.parametrize("edited", [False, True])
async def test_pipefail_pass_keeps_original_or_edited_test_provenance(prefix, edited):
    tracker = EvidenceTracker()
    path = "test/core/core.cursor.spec.ts"
    if edited:
        await tracker.record(kind="change", outcome="ok", tool_name="edit_file", files=(path,))
    command = prefix + f"npx jest --runInBand --forceExit {path} 2>&1 | tail -45"
    await record_observation(
        tracker,
        ToolObservation(
            tool_name="bash",
            tool_kind="shell",
            arguments={"command": command},
            exit_code=0,
            shell_pipefail=True,
            result="Tests: 18 passed, 18 total",
        ),
    )
    evidence = tracker.snapshot()[-1]
    assert evidence.kind == "test"
    assert evidence.action_class == ("new_test" if edited else "test")
    assert _evidence_payload(evidence)["test_exit_status_proven"]
    assert evidence.action_input == command


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "command,pipefail,code",
    [
        ("npx jest tests/a.spec.ts | tail -20", False, 0),
        ("npx jest tests/a.spec.ts | tail -20", True, 1),
        ("npx jest tests/a.spec.ts | head -20", True, 141),
        ("npx jest tests/a.spec.ts | tail -20", True, None),
        ("set +o pipefail && npx jest tests/a.spec.ts | tail -20", True, 0),
        ("npx jest tests/a.spec.ts ; tail -20 /tmp/log", True, 0),
        ("npx jest tests/a.spec.ts | tail -20 || true", True, 0),
        ("bash -c 'npx jest tests/a.spec.ts | tail -20'", True, 0),
        ("npx jest tests/a.spec.ts | tail -20; echo done", True, 0),
        ("npx jest tests/a.spec.ts ; npx jest tests/b.spec.ts | tail -20", True, 0),
    ],
)
async def test_ambiguous_pipeline_never_becomes_confirmed_pass(command, pipefail, code):
    tracker = EvidenceTracker()
    await record_observation(
        tracker,
        ToolObservation(
            tool_name="bash",
            tool_kind="shell",
            arguments={"command": command},
            exit_code=code,
            shell_pipefail=pipefail,
            result="18 passed",
        ),
    )
    evidence = tracker.snapshot()[-1]
    assert evidence.action_class not in {"test", "new_test"}
    assert not _evidence_payload(evidence)["test_exit_status_proven"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,expected", [("bash", True), ("zsh", True), ("sh", False), ("example", False)])
async def test_native_adapter_records_shell_capability_and_restores_pending(attached, name, expected):
    runtime, _ = attached
    call = replace(
        call_for(runtime, arguments={"command": "npx jest tests/a.spec.ts | tail -20"}),
        name=name,
    )
    await deliver(runtime, call, result_for(text="18 passed\n[exit_code: 0]"))
    assert records(runtime)[-1]["shell_pipefail"] is expected
    state = json.loads(json.dumps(runtime.gate.state()))
    pending = state[STATE]["pending"]
    assert ToolObservation(**pending[-1]).shell_pipefail is expected


async def change_freshness(tmp_path, path, *, opaque=False, command="", external_input=False):
    evidence = {
        "E-001": EvidenceRecord(
            1,
            "test",
            "ok",
            "bash",
            tool_kind="shell",
            action_class="test",
            exit_code=0,
            files=(path,) if external_input else ("tests/a.spec.ts",),
        ),
        "E-002": EvidenceRecord(
            2,
            "change",
            "ok",
            "bash",
            tool_kind="shell",
            files=(path,) if path else (),
            working_dir=str(tmp_path),
            opaque_write=opaque,
            action_input=command,
        ),
    }
    store = ClaimStore(evidence_lookup=evidence.get)
    created = await store.commit(
        ClaimDelta(new_claims=(NewClaim("54 tests passed", "observation", ("E-001",)),)),
        phase="icode",
        evidence_delta_ids=frozenset({"E-001"}),
        processed_evidence_seq=1,
        processed_step=1,
        repo_path=str(tmp_path),
    )
    await store.commit(
        ClaimDelta(),
        phase="icode",
        evidence_delta_ids=frozenset({"E-002"}),
        processed_evidence_seq=2,
        processed_step=2,
        repo_path=str(tmp_path),
    )
    return store.get(created.new_ids[0])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,command",
    [
        (
            "/tmp/svc_hits.txt",
            "grep -n nextCursor core/crud.service.ts > /tmp/svc_hits.txt",
        ),
        (
            "/tmp/iface_hits.txt",
            "grep -n cursor shared/interfaces.ts > /tmp/iface_hits.txt",
        ),
        ("/tmp/svc.diff", "git diff --cached > /tmp/svc.diff"),
        (
            "$GIT_INDEX_FILE",
            'export GIT_INDEX_FILE=/tmp/icode-cursor-index\nrm -f "$GIT_INDEX_FILE"\ngit read-tree HEAD',
        ),
    ],
)
async def test_auxiliary_writes_preserve_last_passing_test_claim(tmp_path, path, command):
    claim = await change_freshness(tmp_path, path, command=command)
    assert not claim.needs_refresh
    assert claim.evidence_refs == ("E-001",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,opaque,command,external_input",
    [
        ("core/crud.service.ts", False, "", False),
        ("test/core/core.cursor.spec.ts", False, "", False),
        ("package.json", False, "", False),
        ("", True, "python mutate.py", False),
        ("/tmp/out.txt", True, "python mutate.py > /tmp/out.txt", False),
        ("$UNKNOWN", False, "", False),
        (
            "$GIT_INDEX_FILE",
            False,
            "export GIT_INDEX_FILE=/tmp/index\nGIT_INDEX_FILE=core/code.ts",
            False,
        ),
        ("$GIT_INDEX_FILE", False, "export GIT_INDEX_FILE=$(get_path)", False),
        ("/tmp/fixture.json", False, "", True),
    ],
)
async def test_real_or_uncertain_changes_still_stale_tests(tmp_path, path, opaque, command, external_input):
    claim = await change_freshness(tmp_path, path, opaque=opaque, command=command, external_input=external_input)
    assert claim.needs_refresh
    assert claim.evidence_refs == ("E-001", "E-002")


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    "name,method,args",
    [
        ("update_compass_brief", "update_brief", {}),
        ("update_compass_requirements", "update_requirements", {}),
        ("inspect_compass_brief", "inspect", {"refs": []}),
    ],
)
async def test_full_eicrud_sized_payload_reaches_real_next_request(tmp_path, monkeypatch, stream, name, method, args):
    from compass.adapters.icode.tool_session import ToolCompass

    # Explicit unlimited mode retains the original lossless transport contract.
    monkeypatch.setenv("CHRYS_CONFIG_DIR", str(tmp_path))
    (tmp_path / "compass.json").write_text('{"brief_budget_chars": null}')

    # Larger than the observed 59KB result; check a middle sentinel as well as the tail.
    payload = json.dumps(
        {
            "brief": "Goal\n" + "完整 requirement and evidence\n" * 2400 + "MIDDLE_REQUIRED" + " claim\n" * 500,
            "failure_review": [{"evidence_id": "E-169", "original_output": "id missing"}],
            "completion_review": "FINAL_REVIEW_REQUIRED",
        },
        ensure_ascii=False,
    )

    original = getattr(ToolCompass, method)

    async def full_result(self, *args):
        if method != "inspect":
            # Exercise the real update and durable outbox. Only the rendered
            # snapshot is enlarged; the production staging/delivery path runs.
            await original(self, *args)
            monkeypatch.setattr(self.gate.session, "brief_for_request", lambda: payload)
            self.gate.queue_brief(self.gate.session)
            self.gate.save()
        return payload

    monkeypatch.setattr(ToolCompass, method, full_result)
    host, client, _, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [
            MockResponse(tool_calls=[(name, "full-brief", args)]),
            MockResponse(text="done"),
        ],
        stream=stream,
    )
    try:
        await host.run_until_final("Inspect the current task", timeout=10)
        if method == "inspect":
            assert payload in results(client)
        else:
            from tests.integration.compass.test_unified_delivery import briefs

            delivered = briefs(client.call_history[-1][0])
            assert len(delivered) == 1
            assert delivered[0].split("\n", 1)[1] == payload
            assert payload not in results(client)
        assert "MIDDLE_REQUIRED" in payload and "FINAL_REVIEW_REQUIRED" in payload
    finally:
        await host.shutdown()


def test_independent_tools_also_opt_out_of_default_result_ceiling():
    assert all(t.max_result_tokens == 0 for t in make_extension(SimpleNamespace()).tools)
