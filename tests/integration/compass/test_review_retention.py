# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Ordinary maintenance preserves explicit verdicts only for unchanged support."""

from __future__ import annotations

from dataclasses import replace

import pytest
from icode_compass_bundle.extensions.compass.implementation.claims.store import ClaimAugment, ClaimDelta, NewClaim
from icode_compass_bundle.extensions.compass.implementation.evidence.models import EvidenceRecord

from .test_requirement_review import Reviewer, make_session


@pytest.mark.parametrize("change", ["unrelated", "same_evidence", "augment", "link", "edit", "contract"])
@pytest.mark.asyncio
async def test_commit_preserves_only_unaffected_review(tmp_path, monkeypatch, change):
    model = Reviewer()
    session = await make_session(model, tmp_path / "ledger")
    await session.review_requirement_statuses()
    before = session.claims.snapshot().state.requirement_coverage
    evidence = EvidenceRecord(
        sequence=2,
        kind="change" if change == "edit" else "test",
        outcome="ok",
        tool_name="write_file" if change == "edit" else "shell",
        action_class="change" if change == "edit" else "new_test",
        files=("cache.py",),
        excerpt="cache.py changed" if change == "edit" else "3 passed",
    )
    lookup = session.claims._evidence_lookup
    monkeypatch.setattr(session.claims, "_evidence_lookup", lambda ref: evidence if ref == "E-002" else lookup(ref))
    delta = {
        "unrelated": ClaimDelta(new_claims=(NewClaim("An unrelated check passed.", "observation", ("E-002",)),)),
        "same_evidence": ClaimDelta(augment=(ClaimAugment("C-001", ("E-001",)),)),
        "augment": ClaimDelta(augment=(ClaimAugment("C-001", ("E-002",)),)),
        "link": ClaimDelta(requirement_coverage=(("R1", ("C-002",)),)),
        "edit": ClaimDelta(),
        "contract": ClaimDelta(requirement_coverage=tuple((key, row.claim_ids) for key, row in before.items())),
    }[change]
    await session.claims.commit(
        delta,
        phase="test",
        evidence_delta_ids=frozenset({"E-001"} if change == "same_evidence" else {"E-002"}),
        processed_evidence_seq=2,
        processed_step=2,
        requirement_ids=frozenset(before),
        replace_requirement_coverage=change == "contract",
    )
    after = session.claims.snapshot().state.requirement_coverage
    if change in {"unrelated", "same_evidence"}:
        assert after == before
    else:
        assert after["R1"].reason == ""
        assert after["R1"].level not in {"", "!", "?"}
        if change not in {"edit", "contract"}:
            assert after["R2"] == before["R2"]
        if change == "edit":
            assert after["R1"].expired_ids == ("C-001",)
            assert after["R2"].reason == ""
        if change != "contract":
            assert after["K1"] == before["K1"]
    assert len(model.calls) == 4


@pytest.mark.asyncio
async def test_supporting_claim_change_invalidates_review_without_changing_direct_links():
    session = await make_session(Reviewer())
    snapshot = session.claims.snapshot()
    session.claims._install(
        replace(
            snapshot,
            claims=tuple(
                replace(claim, supporting_claim_ids=("C-001",)) if claim.id == "C-002" else claim
                for claim in snapshot.claims
            ),
        )
    )
    await session.review_requirement_statuses()
    before = session.claims.snapshot().state.requirement_coverage
    await session.claims.commit(
        ClaimDelta(augment=(ClaimAugment("C-001", evidence_digest="The check has a narrower scope."),)),
        phase="test",
        evidence_delta_ids=frozenset(),
        processed_evidence_seq=1,
        processed_step=1,
        requirement_ids=frozenset(before),
    )
    after = session.claims.snapshot().state.requirement_coverage
    assert after["R2"].claim_ids == before["R2"].claim_ids
    assert after["R2"].reason == ""
    assert after["R1"].reason == ""
    assert after["K1"] == before["K1"]
