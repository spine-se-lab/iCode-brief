"""Bandit public trajectory regressions; no official tests or solution fixture."""

from dataclasses import replace

import pytest

from compass.briefing.failures import failed_check_reviews
from compass.briefing.render import render_active_brief
from compass.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    RequirementCoverage,
    serialize_claims,
)
from compass.claims.store import ClaimDelta, ClaimStore, NewClaim
from compass.evidence.actions import classify_shell, inspect_action
from compass.evidence.models import EvidenceRecord
from compass.task_contract.models import GoalConclusion, GoalState


@pytest.mark.parametrize(
    "command",
    [
        "bandit -f json example.py",
        "python3 -m bandit -f json example.py",
        "python3 -m bandit example.py | python3 -c 'import sys; print(sys.stdin.read())'",
        "python3 - <<'PY'\nprint('check')\nPY",
    ],
)
def test_scans_and_inline_checks_are_execution_attempts(command):
    assert classify_shell(command) == "reproduce"


@pytest.mark.parametrize(
    "command",
    [
        "echo 'python3 -c check'",
        "grep 'python3 -c check' README.md",
        "bandit --help",
        "python3 --version",
    ],
)
def test_mentions_and_help_do_not_become_execution_checks(command):
    assert classify_shell(command) != "reproduce"


async def commit(store, delta, step, refs, **kwargs):
    return await store.commit(
        delta,
        phase="icode",
        evidence_delta_ids=frozenset(refs),
        processed_evidence_seq=step,
        processed_step=step,
        repo_path="/repo",
        requirement_ids=frozenset({"K1"}),
        **kwargs,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exit_code,output",
    [
        (1, "only expected lines: True; local Markup not flagged: True"),
        (1, "only expected lines: False"),
        (2, "execution failed"),
        (0, "check completed"),
    ],
)
async def test_check_provenance_is_not_a_success_verdict(exit_code, output):
    e = EvidenceRecord(
        1,
        "error" if exit_code else "observation",
        "error" if exit_code else "ok",
        "bash",
        tool_kind="shell",
        action_class="reproduce",
        exit_code=exit_code,
        action_input="python3 -m bandit example.py",
        excerpt=output,
    )
    store = ClaimStore(evidence_lookup={"E-001": e}.get)
    await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim(output, "observation", ("E-001",)),),
            requirement_coverage=(("K1", ("<new:0>",)),),
        ),
        1,
        {"E-001"},
    )
    assert store.get("C-001").grounding == "self_check"
    assert store.snapshot().state.requirement_coverage["K1"].level == "self_check"
    reviews = failed_check_reviews(store.snapshot(), (e,))
    assert len(reviews) == bool(exit_code)
    if exit_code:
        assert reviews[0]["original_output"] == output
    assert e.exit_code == exit_code and e.excerpt == output


def missing_read():
    return EvidenceRecord(
        1,
        "error",
        "error",
        "bash",
        tool_kind="shell",
        action_class="read",
        action_input="ls doc/plugins/ | grep b62; cat doc/plugins/b624_xss.rst",
        exit_code=1,
        working_dir="/repo",
        excerpt="No such file or directory",
    )


def doc_created():
    return EvidenceRecord(
        2,
        "change",
        "ok",
        "write_file",
        tool_kind="filesystem.write",
        files=("/repo/doc/plugins/b624_xss.rst",),
        working_dir="/repo",
    )


def test_failed_read_captures_dependency_without_claiming_a_full_read():
    e = missing_read()
    facts = inspect_action("bash", "shell", {"command": e.action_input}, e.excerpt, succeeded=False)
    assert "doc/plugins/b624_xss.rst" in facts.files
    assert not facts.read_full and facts.read_range is None
    assert not facts.creation_candidates


@pytest.mark.asyncio
async def test_missing_file_claim_stales_after_creation_without_erasing_history():
    read, write = missing_read(), doc_created()
    store = ClaimStore(evidence_lookup={"E-001": read, "E-002": write}.get)
    await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim("Plugin documentation is absent.", "observation", ("E-001",)),),
            requirement_coverage=(("K1", ("<new:0>",)),),
        ),
        1,
        {"E-001"},
    )
    await commit(store, ClaimDelta(), 2, {"E-002"})
    assert store.get("C-001").needs_refresh
    assert store.get("C-001").statement == "Plugin documentation is absent."
    assert store.get("C-001").evidence_refs == ("E-001", "E-002")
    goal = GoalState("Document plugins", (GoalConclusion("Document the plugin", tag="constraint"),))
    body = render_active_brief(store.snapshot(), goal, (read, write))
    assert "Plugin documentation is absent." not in body


@pytest.mark.asyncio
async def test_unrelated_write_does_not_invalidate_missing_file_observation():
    read = missing_read()
    write = replace(doc_created(), files=("/repo/other.rst",))
    store = ClaimStore(evidence_lookup={"E-001": read, "E-002": write}.get)
    await commit(
        store,
        ClaimDelta(new_claims=(NewClaim("Plugin documentation is absent.", "observation", ("E-001",)),)),
        1,
        {"E-001"},
    )
    await commit(store, ClaimDelta(), 2, {"E-002"})
    assert not store.get("C-001").needs_refresh


@pytest.mark.asyncio
async def test_pending_mutation_downgrades_coverage_without_consuming_evidence():
    read = EvidenceRecord(1, "observation", "ok", "read_file", files=("/repo/doc/plugins/b624_xss.rst",))
    store = ClaimStore(evidence_lookup={"E-001": read, "E-002": doc_created()}.get)
    await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim("Document has the old title.", "observation", ("E-001",)),),
            requirement_coverage=(("K1", ("<new:0>",)),),
        ),
        1,
        {"E-001"},
    )
    assert store.snapshot().state.requirement_coverage["K1"].level == "repo"
    projected = store.snapshot_for_review(frozenset({"E-002"}), repo_path="/repo")
    assert projected.claims[0].needs_refresh
    assert projected.state.requirement_coverage["K1"].level == "none"
    assert projected.state.requirement_coverage["K1"].claim_ids == ("C-001",)
    assert not store.get("C-001").needs_refresh and projected.state.processed_evidence_seq == 1
    await commit(store, ClaimDelta(), 2, {"E-002"})
    assert store.snapshot().state.requirement_coverage["K1"].level == "none"


@pytest.mark.asyncio
async def test_old_snapshot_reconciles_sources_and_staleness_idempotently():
    evidence = {
        "E-001": missing_read(),
        "E-002": doc_created(),
        "E-003": EvidenceRecord(
            3,
            "error",
            "error",
            "bash",
            tool_kind="shell",
            action_class="reproduce",
            exit_code=1,
            excerpt="only expected lines: True",
        ),
    }
    old = ClaimSnapshot(
        ClaimState(
            active_ids=("C-001", "C-002"),
            processed_evidence_seq=3,
            requirement_coverage={"K1": RequirementCoverage(("C-002",), "none")},
        ),
        (
            ClaimRecord(
                "C-001",
                "Plugin documentation is absent.",
                "observation",
                "icode",
                1,
                evidence_refs=("E-001",),
            ),
            ClaimRecord(
                "C-002",
                "Only checked sink lines were reported.",
                "observation",
                "icode",
                3,
                evidence_refs=("E-003",),
            ),
        ),
        latest_brief="Historical Brief, retained verbatim",
    )
    original = serialize_claims(old)
    store = ClaimStore(evidence_lookup=evidence.get)
    result = await store.restore(original, repo_path="/repo")
    assert store.get("C-001").needs_refresh
    assert store.get("C-002").grounding == "self_check"
    assert result.state.requirement_coverage["K1"].level == "self_check"
    assert result.latest_brief == old.latest_brief and result.state.revision == old.state.revision
    assert original == serialize_claims(old)
    again = await store.restore(store.serialize(), repo_path="/repo")
    assert again == result
    assert failed_check_reviews(result, tuple(evidence.values())) == failed_check_reviews(old, tuple(evidence.values()))


@pytest.mark.asyncio
@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize(
    "pipefail,exit_code,tail,expected",
    [
        (True, 0, "| tail -5", True),
        (False, 0, "| tail -5", False),
        (True, 1, "| tail -5", False),
        (True, 0, "| tail -5 || true", False),
    ],
)
async def test_test_provenance_survives_collection_commit_and_restore(edited, pipefail, exit_code, tail, expected):
    from compass.evidence.observation import ToolObservation, record_observation
    from compass.evidence.tracker import EvidenceTracker

    tracker = EvidenceTracker()
    if edited:
        await tracker.record(
            kind="change",
            outcome="ok",
            tool_name="write_file",
            files=("tests/test_scan.py",),
        )
    await record_observation(
        tracker,
        ToolObservation(
            tool_name="bash",
            tool_kind="shell",
            arguments={"command": f"python3 -m pytest tests/test_scan.py {tail}"},
            result="5 passed",
            exit_code=exit_code,
            shell_pipefail=pipefail,
        ),
    )
    evidence = tracker.snapshot()[-1]
    ref = f"E-{evidence.sequence:03}"
    store = ClaimStore(evidence_lookup={ref: evidence}.get)
    await commit(
        store,
        ClaimDelta(
            new_claims=(NewClaim("The checked examples pass.", "observation", (ref,)),),
            requirement_coverage=(("K1", ("<new:0>",)),),
        ),
        evidence.sequence,
        {ref},
    )
    level = "new_test" if edited else "repo_test"
    assert store.get("C-001").grounding == (level if expected else "agent_only")
    assert store.snapshot().state.requirement_coverage["K1"].level == (level if expected else "none")
    if expected:
        legacy = store.serialize()
        legacy["claims"][0]["grounding"] = "agent_only"
        legacy["state"]["requirement_coverage"]["K1"]["level"] = "none"
        await store.restore(legacy)
        assert store.get("C-001").grounding == level
        assert store.snapshot().state.requirement_coverage["K1"].level == level
