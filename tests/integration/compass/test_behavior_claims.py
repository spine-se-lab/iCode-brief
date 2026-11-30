"""A behavior conclusion can evolve without dropping original failed cases."""

from dataclasses import replace

import pytest

from compass.briefing.failures import failed_check_reviews
from compass.claims.maintenance import _validate_requirement_assessment
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCoverage, serialize_claims
from compass.claims.store import ClaimAugment, ClaimDelta, ClaimMerge, ClaimStore, NewClaim
from compass.evidence.models import EvidenceRecord


async def commit(store, delta, step=4):
    return await store.commit(
        delta,
        phase="test",
        evidence_delta_ids=frozenset(f"E-{i:03}" for i in range(1, step + 1)),
        processed_evidence_seq=step,
        processed_step=step,
        requirement_ids=frozenset({"R1"}),
        append_brief=False,
        isolate_invalid=True,
    )


@pytest.mark.asyncio
async def test_repeated_summary_keeps_original_failure_augmented_evidence_and_coverage():
    evidence = (
        EvidenceRecord(
            1,
            "test",
            "error",
            "shell",
            target="pytest test_comments.py",
            exit_code=1,
            excerpt="Original nested-inline comment expected header comment, got missing comment",
        ),
        EvidenceRecord(2, "test", "ok", "shell", target="pytest test_plain.py", exit_code=0, excerpt="1 passed"),
        EvidenceRecord(3, "test", "ok", "shell", target="pytest test_plain.py", exit_code=0, excerpt="1 passed"),
        EvidenceRecord(
            4,
            "test",
            "ok",
            "shell",
            target="pytest test_changed_comments.py",
            exit_code=0,
            excerpt="Changed test input passed; original input was not rerun",
        ),
    )
    store = ClaimStore(evidence_lookup={f"E-{e.sequence:03}": e for e in evidence}.get)
    await commit(
        store,
        ClaimDelta(
            new_claims=(
                NewClaim(
                    "Nested inline-table comment is missing for the original failing input.", "observation", ("E-001",)
                ),
                NewClaim(
                    "Plain table conversion preserves content in the checked plain-table example.",
                    "observation",
                    ("E-002",),
                ),
            ),
            requirement_coverage=(("R1", ("<new:0>", "<new:1>")),),
        ),
    )
    first = await commit(
        store,
        ClaimDelta(
            merge=(
                ClaimMerge(
                    "Table conversion: plain case passes; original nested comment case fails.", ("C-001", "C-002")
                ),
            )
        ),
    )
    summary = first.new_ids[0]
    await commit(store, ClaimDelta(augment=(ClaimAugment(summary, ("E-003",)),)))
    before = store.snapshot()
    delta = ClaimDelta(
        new_claims=(
            NewClaim(
                "The changed nested-comment input passes, but the original input was not rerun.",
                "observation",
                ("E-004",),
            ),
        ),
        merge=(
            ClaimMerge(
                "Table conversion passes checked cases; original nested-comment failure remains unverified after a test-input change.",
                (summary, "<new:0>"),
            ),
        ),
        requirement_coverage=(("R1", (summary, "<new:0>")),),
    )
    _validate_requirement_assessment(delta, frozenset({"R1"}), before)
    result = await commit(store, delta)
    assert result.snapshot.state.last_maintenance_error == ""
    assert len(result.snapshot.state.active_ids) == 1
    current = store.get(result.snapshot.state.active_ids[0])
    assert set(current.supporting_claim_ids) == {"C-001", "C-002", "C-004"}
    assert set(current.evidence_refs) == {"E-001", "E-002", "E-003", "E-004"}
    assert result.snapshot.state.requirement_coverage["R1"].claim_ids == (current.id,)
    assert store.get(summary).evidence_refs == ("E-001", "E-002", "E-003")
    assert store.get("C-001").statement == before.claims[0].statement
    restored = ClaimStore()
    await restored.restore(serialize_claims(result.snapshot))
    reviews = failed_check_reviews(restored.snapshot(), evidence)
    assert len(reviews) == 1 and reviews[0]["evidence_id"] == "E-001"
    assert reviews[0]["original_output"] == evidence[0].excerpt
    assert current.id in reviews[0]["claim_ids"]
    assert len(restored.snapshot().claims) == 5  # All earlier statements remain available.


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["unknown", "cycle", "conflict", "rejected_new", "stated"])
async def test_invalid_consolidation_is_isolated_and_does_not_erase_sources(invalid):
    records = (
        ClaimRecord(
            "C-001",
            "Original behavior remains unchecked despite the later passing test.",
            "observation",
            "test",
            1,
            evidence_refs=("E-001",),
        ),
        ClaimRecord(
            "C-002",
            "Later check uses a different input and cannot resolve the original case.",
            "observation",
            "test",
            2,
            evidence_refs=("E-002",),
        ),
    )
    if invalid == "stated":
        records = (replace(records[0], kind="stated"), records[1])
    if invalid == "cycle":
        records = (replace(records[0], supporting_claim_ids=("C-001",)), records[1])
    if invalid == "conflict":
        records = (replace(records[0], conflicts_with=("C-002",)), records[1])
    store = ClaimStore()
    await store.restore(serialize_claims(ClaimSnapshot(ClaimState(active_ids=("C-001", "C-002")), records)))
    refs = (
        ("C-001", "C-999")
        if invalid == "unknown"
        else ("C-001", "<new:1>")
        if invalid == "rejected_new"
        else ("C-001", "C-002")
    )
    new = (NewClaim("Independent useful finding.", "observation", ("E-003",)),)
    if invalid == "rejected_new":
        new += (NewClaim("Invalid evidence reference.", "observation", ("E-999",)),)
    result = await commit(store, ClaimDelta(new_claims=new, merge=(ClaimMerge("Short summary.", refs),)))
    assert result.rejected_merges == 1
    assert {"C-001", "C-002", "C-003"} <= set(result.snapshot.state.active_ids)
    assert store.get("C-001").statement == records[0].statement
    assert any(r["operation"] == "merge" for r in result.snapshot.state.maintenance_rejections)


@pytest.mark.asyncio
async def test_current_conflict_and_new_coverage_transfer_to_combined_conclusion():
    store = ClaimStore()
    records = (
        ClaimRecord(
            "C-001",
            "One-off cases preserve content but do not establish every input.",
            "observation",
            "test",
            1,
            evidence_refs=("E-001",),
            conflicts_with=("C-002",),
        ),
        ClaimRecord(
            "C-002",
            "The agent asserts that all inputs work without exceptions.",
            "stated",
            "test",
            1,
            conflicts_with=("C-001",),
        ),
    )
    await store.restore(
        serialize_claims(
            ClaimSnapshot(
                ClaimState(active_ids=("C-001", "C-002"), requirement_coverage={"R1": RequirementCoverage(("C-001",))}),
                records,
                conflict_notes=(("C-001", "C-002", "Scope disagreement"),),
            )
        )
    )
    result = await commit(
        store,
        ClaimDelta(
            new_claims=(
                NewClaim(
                    "Additional checked cases pass; arbitrary inputs remain unchecked.", "observation", ("E-004",)
                ),
            ),
            merge=(
                ClaimMerge("Checked conversion cases pass; arbitrary inputs remain unchecked.", ("C-001", "<new:0>")),
            ),
            requirement_coverage=(("R1", ("<new:0>",)),),
        ),
    )
    combined = result.new_ids[-1]
    assert store.get("C-002").conflicts_with == (combined,)
    assert store.get(combined).conflicts_with == ("C-002",)
    assert result.snapshot.state.requirement_coverage["R1"].claim_ids == (combined,)
    assert not result.rejected_merges


def test_failed_reproduction_survives_absent_claims_and_requirement_links():
    evidence = tuple(
        EvidenceRecord(
            sequence,
            "error",
            "error",
            "bash",
            tool_kind="shell",
            action_class="reproduce",
            exit_code=1,
            target=command,
            excerpt=output,
        )
        for sequence, command, output in (
            (
                46,
                "python -m py_compile package/convert.py && python -c 'import package.convert'",
                "ImportError: cannot import name ConversionError",
            ),
            (59, "python - <<'PY'\nwalk(convert(document))\nPY", "AttributeError: dict object has no attribute body"),
        )
    )
    reviews = failed_check_reviews(ClaimSnapshot(), evidence)
    assert [r["evidence_id"] for r in reviews] == ["E-046", "E-059"]
    assert [r["original_output"] for r in reviews] == [e.excerpt for e in evidence]
    assert all(not r["claim_ids"] for r in reviews)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_merge", [False, True])
async def test_unproductive_fold_keeps_complete_claims_instead_of_truncated_concatenation(invalid_merge):
    import json

    from compass.ports import MissingArtifactStore, ModelReply
    from compass.session import CompassSession

    class Events:
        async def publish(self, event):
            pass

    class Model:
        async def complete(self, **kwargs):
            payload = {key: [] for key in kwargs["response_schema"]["required"]}
            if invalid_merge:
                payload["merge"] = [{"statement": "An invalid summary", "supporting_claim_ids": ["C-001", "C-999"]}]
            return ModelReply(text=json.dumps(payload))

    model = Model()
    session = CompassSession(artifacts=MissingArtifactStore(), events=Events(), model=model)
    records = tuple(
        ClaimRecord(
            f"C-{i:03}",
            "Distinct scoped finding " + str(i) + " with its essential limitation. " * 12,
            "observation",
            "test",
            i,
            grounding="repo",
            evidence_refs=(f"E-{i:03}",),
        )
        for i in (1, 2)
    )
    await session.claims.restore(serialize_claims(ClaimSnapshot(ClaimState(active_ids=("C-001", "C-002")), records)))
    session._runner._max_active_claims = 1
    before = session.claims.snapshot()
    await session._runner._fold_if_possible(
        model,
        "test",
        (),
        2,
        2,
        lambda snap: "brief",
        fold_scope="",
        retrieved_evidence=(),
        append_brief=False,
        repo_path="",
    )
    after = session.claims.snapshot()
    assert after.claims == before.claims
    assert after.state.active_ids == before.state.active_ids
