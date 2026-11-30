"""Public contract/claim scope regressions; no benchmark oracle or solution fixtures."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from compass.claims.maintenance import ClaimMaintenance
from compass.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    RequirementCheck,
    RequirementCoverage,
    parse_claims,
    serialize_claims,
)
from compass.claims.store import ClaimDelta, ClaimStore
from compass.ports import ModelReply
from compass.session import CompassSession
from compass.task_contract.extraction import requirement_entries
from compass.task_contract.models import GoalConclusion, GoalState

REQUIREMENT = "Every successful save writes a backup, including the first save."
STATEMENT = "The first-save check confirms that a backup exists."
CLAIM = ClaimRecord("C-001", STATEMENT, "stated", "test", 2, evidence_refs=("E-002",))


def goal(text=REQUIREMENT):
    return GoalState(description="Maintain backups", conclusions=(GoalConclusion(content=text, tag="criteria"),))


def view(snapshot, text=REQUIREMENT):
    return SimpleNamespace(_current_claims=lambda: snapshot, goals=SimpleNamespace(snapshot=lambda: goal(text)))


def row(cid="C-001", relation="not_stated", quote="Every successful save", claim_quote=""):
    return {
        "requirement_id": "R1",
        "claim_id": cid,
        "items": [{"requirement_item": quote, "claim_item": claim_quote, "relation": relation}],
        "verdict": "consistent",
        "incompatibility": "",
        "requirement_excerpt": quote,
        "claim_excerpt": STATEMENT,
    }


async def checked(rows, *, store=None):
    if store is None:
        store = ClaimStore()
        await store.restore(
            serialize_claims(
                ClaimSnapshot(
                    ClaimState(active_ids=(CLAIM.id,), requirement_coverage={"R1": RequirementCoverage((CLAIM.id,))}),
                    (CLAIM,),
                )
            )
        )
    model = SimpleNamespace(complete=AsyncMock(return_value=ModelReply(json.dumps({"checks": rows}))))
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=store,
        evidence_tracker=SimpleNamespace(snapshot=lambda: (), created_paths=frozenset),
        goal_tracker=SimpleNamespace(snapshot=goal),
        session_id="comparison",
    )
    await maintenance._check_requirements(
        model,
        [CLAIM.id],
        phase="test",
        evidence_delta=(),
        end_sequence=2,
        end_step=2,
        brief_renderer=lambda snapshot: "Brief",
        append_brief=False,
        repo_path="",
    )
    assert model.complete.await_count == 1
    return store


@pytest.mark.asyncio
async def test_unstated_condition_survives_commit_restore_and_enters_review_without_conflict():
    store = await checked([row()])
    snapshot = parse_claims(json.loads(json.dumps(store.serialize())))
    assert len(snapshot.state.requirement_checks) == 1
    assert snapshot.claims[0].statement == STATEMENT
    assert snapshot.claims[0].evidence_refs == ("E-002",)
    assert snapshot.conflict_notes == ()
    checks = CompassSession.review_checks(view(snapshot))
    assert len(checks) == 1
    assert 'Requirement: "Every successful save"' in checks[0]
    assert "Recorded observation: C-001" in checks[0]
    assert "Check: compare the same input/configuration" in checks[0]
    assert "E-002" in checks[0]
    assert checks[0].endswith("[E-002]")
    # An unrelated maintenance window must not discard the saved comparison.
    await store.commit(
        ClaimDelta(),
        phase="test",
        evidence_delta_ids=frozenset(),
        processed_evidence_seq=3,
        processed_step=3,
        requirement_ids=frozenset({"R1"}),
    )
    assert store.snapshot().state.requirement_checks == snapshot.state.requirement_checks


@pytest.mark.asyncio
async def test_bad_quote_or_unknown_pair_does_not_discard_valid_sibling():
    store = await checked([row(quote="All backups contain the new version"), row(cid="C-999"), row()])
    assert len(store.snapshot().state.requirement_checks) == 1
    # A later malformed row cannot clear a previously recorded comparison limit.
    await checked([row(quote="invented requirement")], store=store)
    assert CompassSession.review_checks(view(store.snapshot()))


@pytest.mark.asyncio
async def test_restatement_does_not_resolve_previous_limit():
    store = await checked([row()])
    await checked([row(relation="same", quote="first save", claim_quote="first-save")], store=store)
    assert len(store.snapshot().state.requirement_checks) == 1
    assert CompassSession.review_checks(view(store.snapshot()))


@pytest.mark.asyncio
async def test_legacy_paraphrase_uses_only_a_valid_original_excerpt():
    response = row(quote="Every save updates backups", claim_quote="A passing test suite")
    response["requirement_excerpt"] = "Every successful save writes a backup"
    store = await checked([response])
    check = CompassSession.review_checks(view(store.snapshot()))[0]
    assert "Every successful save writes a backup" in check
    assert "Every save updates backups" not in check
    assert "A passing test suite" not in check
    response["requirement_excerpt"] = "Unquoted invented requirement"
    invalid = await checked([response])
    assert not invalid.snapshot().state.requirement_checks


@pytest.mark.asyncio
async def test_ambiguous_reading_is_a_question_not_a_conflict():
    response = row(relation="same", quote="first save", claim_quote="first-save")
    response.update(verdict="reading_differs", requirement_excerpt="Every successful save")
    store = await checked([response])
    assert not store.snapshot().conflict_notes
    checks = CompassSession.review_checks(view(store.snapshot()))
    assert len(checks) == 1
    assert 'Requirement: "Every successful save"' in checks[0]
    assert STATEMENT in checks[0]


@pytest.mark.asyncio
async def test_real_conflict_quote_validation_is_unchanged():
    response = row(relation="different", claim_quote="first-save")
    response.update(verdict="inconsistent", incompatibility="Contradictory condition")
    store = await checked([response])
    assert store.snapshot().conflict_notes
    assert "R1 ↔ C-001" in CompassSession.review_checks(view(store.snapshot()))[0]
    bad = dict(response, items=[dict(response["items"][0], claim_item="fabricated claim")])
    invalid = await checked([bad])
    assert not invalid.snapshot().conflict_notes
    assert not invalid.snapshot().state.requirement_checks


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["stale", "inactive", "statement", "requirement"])
async def test_claim_changes_retain_historical_check_but_changed_requirement_expires_it(mutation):
    store = await checked([row()])
    snapshot = store.snapshot()
    text = REQUIREMENT
    if mutation == "stale":
        snapshot = replace(snapshot, claims=(replace(CLAIM, needs_refresh=True),))
    elif mutation == "inactive":
        snapshot = replace(snapshot, state=replace(snapshot.state, active_ids=()))
    elif mutation == "statement":
        snapshot = replace(snapshot, claims=(replace(CLAIM, statement="Different finding"),))
    else:
        text = "Only the first save needs a backup."
    checks = CompassSession.review_checks(view(snapshot, text))
    if mutation == "requirement":
        assert checks == ()
    else:
        assert len(checks) == 1 and "now changed/inactive" in checks[0]
        assert STATEMENT in checks[0]


@pytest.mark.asyncio
async def test_another_claim_restating_clause_cannot_suppress_pending_check():
    store = await checked([row()])
    other = replace(CLAIM, id="C-002", statement=REQUIREMENT)
    comparison = RequirementCheck(
        "R1", other.id, REQUIREMENT, other.statement, (("Every successful save", "Every successful save", "same"),)
    )
    snapshot = store.snapshot()
    snapshot = replace(
        snapshot,
        claims=(*snapshot.claims, other),
        state=replace(
            snapshot.state,
            active_ids=(CLAIM.id, other.id),
            requirement_checks=(*snapshot.state.requirement_checks, comparison),
        ),
    )
    assert CompassSession.review_checks(view(snapshot))
    stale = replace(snapshot, claims=(CLAIM, replace(other, needs_refresh=True)))
    assert CompassSession.review_checks(view(stale))


@pytest.mark.asyncio
async def test_priority_checks_are_deduplicated_and_bounded_and_contract_reset_clears_them():
    parts = ["Every successful save", "successful save", "writes a backup", "including", "the first save", "backup"]
    response = row()
    response["items"] = [{"requirement_item": p, "claim_item": "", "relation": "not_stated"} for p in parts + parts]
    store = await checked([response])
    checks = CompassSession.review_checks(view(store.snapshot()))
    assert len(checks) == 1  # One requirement no longer occupies all five slots.
    assert "4 further clauses" in checks[0]
    await store.commit(
        ClaimDelta(),
        phase="test",
        evidence_delta_ids=frozenset(),
        processed_evidence_seq=3,
        processed_step=3,
        replace_requirement_coverage=True,
    )
    assert not store.snapshot().state.requirement_checks


def test_legacy_and_malformed_saved_comparisons_are_safe():
    raw = serialize_claims(ClaimSnapshot(ClaimState(active_ids=(CLAIM.id,)), (CLAIM,)))
    del raw["state"]["requirement_checks"]
    assert parse_claims(raw).state.requirement_checks == ()
    for invalid in (None, 1, {}, [None, {}, {"items": "invalid"}]):
        raw["state"]["requirement_checks"] = invalid
        assert parse_claims(raw).state.requirement_checks == ()


@pytest.mark.asyncio
async def test_review_tool_prioritizes_saved_limits_without_an_extra_model_call(tmp_path):
    from tests.integration.compass.test_maintenance_refresh import initialized

    gate, model = await initialized(tmp_path)
    try:
        session = await gate.ready()
        store = await checked([row()])
        await session.claims.restore(store.serialize())
        # Use the public requirements returned by the real gate in this fixture.
        text = dict(requirement_entries(session.goals.snapshot()))["R1"]
        comparison = RequirementCheck("R1", CLAIM.id, text, STATEMENT, ((text, "", "not_stated"),))
        await session.claims.commit(
            ClaimDelta(requirement_checks=(comparison,)),
            phase="test",
            evidence_delta_ids=frozenset(),
            processed_evidence_seq=2,
            processed_step=2,
            requirement_ids=frozenset({"R1"}),
        )
        calls = len(model.maintenance), model.extractions
        result = await gate.review_brief()
        assert result["priority_checks"]
        assert "not established defects" in result["reminder"]
        assert "Inspect other linked Claims and original Evidence" in result["reminder"]
        assert list(result).index("priority_checks") < list(result).index("contract_review")
        assert (len(model.maintenance), model.extractions) == calls
        assert result["advisory_only"]
    finally:
        await gate.aclose()
