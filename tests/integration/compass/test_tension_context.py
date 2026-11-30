"""Tensions repeat stored source text even when a short conflict note exists."""

from dataclasses import replace

import pytest

from compass.adapters.icode.tui.presentation import brief_entries
from compass.briefing.render import render_active_brief, render_active_brief_with_actions, tension_lines
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState
from compass.task_contract.models import GoalConclusion, GoalState

LEFT = "Caller-specified False must override inherited True."
RIGHT = "The current route combines flags with or, so False inherits True."
NOTE = "Explicit False precedence conflicts."


def fixture():
    left = ClaimRecord("C-001", LEFT, "observation", "test", 1, conflicts_with=("C-002",))
    right = ClaimRecord("C-002", RIGHT, "observation", "test", 2, conflicts_with=("C-001",))
    snapshot = ClaimSnapshot(
        ClaimState(active_ids=(left.id, right.id)),
        (left, right),
        conflict_notes=((left.id, right.id, NOTE), ("R1", right.id, NOTE)),
    )
    goal = GoalState("Task", (GoalConclusion(LEFT, tag="criteria"),))
    return snapshot, goal


def test_note_does_not_replace_original_claim_and_contract_text_in_brief_or_ui():
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, ())
    assert f"C-001 recorded claim: {LEFT}" in body
    assert f"C-002 recorded claim: {RIGHT}" in body
    assert f"R1 recorded contract: {LEFT}" in body
    assert NOTE in body
    groups, _ = brief_entries(goal, snapshot, ())
    rendered = "\n".join(entry.body for entry in groups["tensions"])
    assert LEFT in rendered and RIGHT in rendered and NOTE in rendered


@pytest.mark.parametrize("budget", [None, 15000, 3000, 1000, 300])
def test_budget_keeps_whole_tension_text_or_reports_omission(budget):
    snapshot, goal = fixture()
    long_claims = tuple(replace(c, statement=c.statement + " UNIQUE_MIDDLE " * 40 + " END") for c in snapshot.claims)
    snapshot = replace(snapshot, claims=long_claims)
    body, actions = render_active_brief_with_actions(snapshot, goal, (), brief_budget_chars=budget)
    if budget:
        assert len(body) <= budget
    for claim in long_claims:
        marker = f"{claim.id} recorded claim: "
        if marker in body:
            assert marker + claim.statement in body
    if budget is None:
        assert all(f"{c.id} recorded claim: {c.statement}" in body for c in long_claims)
    if "C-001 ↔ C-002" not in body:
        assert any(a.startswith("tensions_suppressed_") and not a.endswith("_0") for a in actions)
        assert "omitted" in body or "inspect_compass_brief" in body


def test_no_note_still_shows_both_original_claims_once_per_pair():
    snapshot, _ = fixture()
    rows = tension_lines({c.id: c for c in snapshot.claims}, ())
    assert len(rows) == 1
    assert rows[0].count(LEFT) == rows[0].count(RIGHT) == 1


def test_resolved_history_does_not_attach_current_text_as_old_conflict_context():
    snapshot, _ = fixture()
    notes = (("R1", "C-002", "resolved: old scope corrected"),)
    rows = tension_lines({c.id: c for c in snapshot.claims}, notes, requirements=(("R1", "New scope"),))
    history = next(row for row in rows if row.startswith("- R1"))
    assert history == "- R1 ↔ C-002: resolved: old scope corrected"
    assert not any(
        row.startswith("- R1") for row in tension_lines({c.id: c for c in snapshot.claims}, notes, unresolved_only=True)
    )
