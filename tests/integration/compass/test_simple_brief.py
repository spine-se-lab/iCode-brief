"""Brief selection and formatting never prune the evidence or Claim ledger."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from compass.briefing.budget import delivery_body
from compass.briefing.failures import failed_check_reviews
from compass.briefing.render import render_active_brief
from compass.claims.models import (
    ClaimRecord,
    ClaimSnapshot,
    ClaimState,
    RequirementCoverage,
)
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.test_failure_review import case


@pytest.mark.parametrize("budget", [None, 15000, 5000, 1500])
def test_at_most_ten_current_relevant_recent_claims_without_deleting_history(budget):
    claims = tuple(
        ClaimRecord(
            f"C-{i:03}",
            f"Behavior finding {i}",
            "observation",
            "icode",
            i,
            evidence_refs=(f"E-{i:03}",),
        )
        for i in range(1, 31)
    )
    # A newer tool event and an obsolete observation must not displace current findings.
    claims += (
        replace(claims[-1], id="C-031", kind="activity"),
        replace(claims[-1], id="C-032", needs_refresh=True),
    )
    coverage = RequirementCoverage(tuple(c.id for c in claims[:20]), level="repo")
    snapshot = ClaimSnapshot(
        ClaimState(
            active_ids=tuple(c.id for c in claims),
            requirement_coverage={"R1": coverage},
        ),
        claims,
    )
    goal = GoalState("Task", (GoalConclusion("Required behavior", tag="criteria"),))
    body = render_active_brief(snapshot, goal, (), brief_budget_chars=budget)
    rows = [line for line in body.splitlines() if line.startswith("- C-")]
    assert len(rows) <= 10
    if budget is None or budget >= 5000:
        assert len(rows) == 10
        assert rows[0].startswith("- C-020 ") and rows[-1].startswith("- C-011 ")
    assert all(not row.startswith(("- C-031 ", "- C-032 ")) for row in rows)
    assert len(snapshot.claims) == 32 and snapshot.claims == claims
    if budget is not None:
        assert len(body) <= budget


def test_delivery_keeps_full_requirements_and_history_without_failure_section():
    snapshot, evidence = case()
    text = "Preserve the exact original behavior and all boundary cases. " * 20
    goal = GoalState("Task", (GoalConclusion(text, tag="criteria"),))
    session = SimpleNamespace(
        claims=SimpleNamespace(snapshot=lambda: snapshot),
        goals=SimpleNamespace(snapshot=lambda: goal),
        evidence=SimpleNamespace(snapshot=lambda: evidence),
        _current_claims=lambda: snapshot,
        _repo_path=lambda: "",
        brief_for_request=lambda: render_active_brief(snapshot, goal, evidence),
    )
    before = failed_check_reviews(snapshot, evidence)
    body, original, actions = delivery_body(session, 15000, requirement_excerpt_chars=16, claim_excerpt_chars=16)
    assert text in body and len(body) == original < 15000 and not actions
    assert body.count("Key:") == 1
    assert "Failure review" not in body
    assert "a green run alone is insufficient" not in body
    assert "expected 7, got 0" not in body  # Raw failure output is in inspection, not duplicated in every Brief.
    assert failed_check_reviews(snapshot, evidence) == before
    assert "expected 7, got 0" in before[0]["original_output"]
    assert "expected 8, got 0" in before[0]["original_output"]


@pytest.mark.parametrize(
    "level,refs,marker",
    [
        ("none", (), "! "),
        ("none", ("C-021",), "! "),
        ("repo", ("C-021",), "? "),
        ("stated", ("C-021",), "! "),
        ("self_check", ("C-021",), "! "),
        ("new_test", ("C-021",), "? "),
        ("repo_test", ("C-021",), ""),
    ],
)
def test_requirement_symbols_replace_labels_in_full_and_compact_briefs(level, refs, marker):
    from compass.briefing.render import _render_minimal_brief

    claim = ClaimRecord("C-021", "SSE implementation described", "observation", "test", 1)
    coverage = RequirementCoverage(refs, level)
    snapshot = ClaimSnapshot(
        ClaimState(
            active_ids=(claim.id,),
            requirement_coverage={
                "R1": coverage,
                "K1": coverage,
            },
        ),
        (claim,),
    )
    goal = GoalState(
        "Task",
        (
            GoalConclusion("Validate response status", tag="criteria"),
            GoalConclusion("Keep compatibility", tag="constraint"),
        ),
    )
    before = snapshot
    full = render_active_brief(snapshot, goal, (), brief_budget_chars=None)
    compact = _render_minimal_brief(
        snapshot,
        goal,
        requirements=(("R1", "Validate response status"), ("K1", "Keep compatibility")),
        step=1,
        tensions=[],
        conflicts=[],
        budget=5000,
        include_contract_content=True,
    )
    for identity in ("R1", "K1"):
        assert f"{marker}{identity}:" in full
        assert f"{marker}{identity}:" in compact
    assert "no-evidence" not in full + compact
    if refs:
        assert "(C-021)" in full and "(C-021)" in compact
    assert snapshot == before
