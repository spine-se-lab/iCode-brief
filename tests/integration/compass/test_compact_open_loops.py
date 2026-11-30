"""Open loops is a bounded ID-only footer; full evidence and failures survive."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from compass.briefing.budget import delivery_body
from compass.briefing.render import (
    attention_lines,
    open_loop_reminder,
    render_active_brief,
    render_active_brief_with_actions,
)
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCoverage
from compass.evidence.models import EvidenceRecord
from compass.task_contract.extraction import requirement_entries
from compass.task_contract.models import GoalConclusion, GoalState


def case():
    claim = ClaimRecord(
        "C-004",
        "A long claim that should not be repeated in the footer",
        "observation",
        "test",
        1,
        grounding="repo",
        evidence_refs=("E-001",),
    )
    goal = GoalState(
        "Goal",
        (
            *(GoalConclusion(f"Long requirement description {i}", tag="criteria") for i in range(5)),
            GoalConclusion("Long constraint description", tag="constraint"),
        ),
    )
    snapshot = ClaimSnapshot(
        ClaimState(
            active_ids=(claim.id,),
            processed_step=48,
            processed_evidence_seq=1,
            requirement_coverage={"R1": RequirementCoverage((claim.id,), "repo")},
            weak_requirement_since={"R1": 0, "K1": 1, "R2": 10, "R3": 10, "R4": 10, "R5": 10},
        ),
        (claim,),
    )
    return snapshot, goal


def test_footer_groups_at_most_five_real_ids_without_descriptions():
    snapshot, goal = case()
    before = snapshot
    footer = open_loop_reminder(snapshot, requirement_entries(goal))
    assert footer == (
        "OPEN LOOPS — weak support:\nSuggest to deep look:\n"
        "- [R1, R2, R3, R4] have weak evidence for more than 10 steps.\n"
        "- [C-004] Related claims for the weak-support items above.\n"
        "You can consider to enhance their evidence."
    )
    assert "description" not in footer and "has stayed weak" not in footer and "48" not in footer
    single = open_loop_reminder(snapshot, (("R1", "Task"),))
    assert "[R1] has weak evidence" in single and "[C-004] Related claims" in single
    assert snapshot == before
    # Detailed read-only UI remains available; this request only reduces the Brief footer.
    assert "Long requirement description 0" in "\n".join(attention_lines(snapshot, requirement_entries(goal)))


@pytest.mark.parametrize("budget", [None, 15000, 5000, 900, 150, 1])
def test_footer_is_last_after_other_sections_and_respects_budget(budget):
    snapshot, goal = case()
    body, actions = render_active_brief_with_actions(snapshot, goal, (), brief_budget_chars=budget)
    if budget is not None:
        assert len(body) <= budget
    if budget is None or budget >= 900:
        assert body.endswith(open_loop_reminder(snapshot, requirement_entries(goal)))
        assert body.count("OPEN LOOPS") == 1
        assert "has stayed weak" not in body
    else:
        assert "OPEN LOOPS" not in body
        assert "open_loops_omitted_for_budget" in actions


def test_no_footer_without_age_evidence_or_for_current_test_support():
    snapshot, goal = case()
    recent = replace(snapshot, state=replace(snapshot.state, processed_step=10, weak_requirement_since={}))
    assert not open_loop_reminder(recent, requirement_entries(goal))
    strong = replace(snapshot.claims[0], grounding="repo_test")
    tested = replace(
        snapshot,
        claims=(strong,),
        state=replace(snapshot.state, requirement_coverage={"R1": RequirementCoverage((strong.id,), "repo_test")}),
    )
    assert not open_loop_reminder(tested, (("R1", "Task"),))


def test_missing_inactive_or_activity_claims_are_not_in_footer():
    snapshot, goal = case()
    activity = replace(snapshot.claims[0], kind="activity")
    snapshot = replace(
        snapshot,
        claims=(activity,),
        state=replace(snapshot.state, requirement_coverage={"R1": RequirementCoverage(("C-999", activity.id), "repo")}),
    )
    footer = open_loop_reminder(snapshot, requirement_entries(goal))
    assert "[R1, R2, R3, R4, R5]" in footer and "K1" not in footer
    assert "C-004" not in footer and "C-999" not in footer


@pytest.mark.parametrize("budget", [None, 15000, 1800])
def test_actual_delivery_puts_historical_failure_before_open_loops(budget):
    snapshot, goal = case()
    evidence = (
        EvidenceRecord(
            1,
            "test",
            "error",
            "pytest",
            target="pytest tests/test_a.py",
            exit_code=1,
            excerpt="FAILED tests/test_a.py::test_original - expected 7, got 0",
        ),
    )
    session = SimpleNamespace(
        claims=SimpleNamespace(snapshot=lambda: snapshot),
        goals=SimpleNamespace(snapshot=lambda: goal),
        evidence=SimpleNamespace(snapshot=lambda: evidence),
        _current_claims=lambda: snapshot,
        _repo_path=lambda: "",
        brief_for_request=lambda: render_active_brief(snapshot, goal, evidence),
    )
    body, _, _ = delivery_body(session, budget)
    assert body.endswith(open_loop_reminder(snapshot, requirement_entries(goal)))
    assert "Failure review" not in body
    if budget is not None:
        assert len(body) <= budget
    else:
        from compass.briefing.failures import failed_check_reviews

        assert failed_check_reviews(snapshot, evidence)[0]["original_output"] == evidence[0].excerpt
        assert body.count("Failure review (") == 0


def test_host_formatter_cannot_make_constant_footer_exceed_budget_forever():
    snapshot, goal = case()
    body, actions = render_active_brief_with_actions(
        snapshot,
        goal,
        (),
        brief_budget_chars=900,
        detail_renderer=lambda value: value.replace("Suggest to deep look:", "x" * 1000),
    )
    assert len(body) <= 900
    assert "open_loops_omitted_for_budget" in actions


@pytest.mark.parametrize("age,shown", [(9, False), (10, False), (11, True)])
def test_open_loop_threshold_is_strictly_more_than_ten_steps(age, shown):
    snapshot, _ = case()
    snapshot = replace(
        snapshot, state=replace(snapshot.state, processed_step=100, weak_requirement_since={"R1": 100 - age})
    )
    assert bool(open_loop_reminder(snapshot, (("R1", "Task"),))) is shown
    # The independent detailed sidebar keeps its existing threshold.
    assert not attention_lines(snapshot, (("R1", "Task"),))


def test_recent_related_claim_does_not_inherit_requirement_age():
    snapshot, _ = case()
    snapshot = replace(snapshot, claims=(replace(snapshot.claims[0], created_step=48),))
    footer = open_loop_reminder(snapshot, (("R1", "Task"),))
    row = next(line for line in footer.splitlines() if "C-004" in line)
    assert "Related claims" in row and "10 steps" not in row


def test_constraints_and_their_exclusive_claims_do_not_consume_open_loop_slots():
    snapshot, _ = case()
    snapshot = replace(
        snapshot, state=replace(snapshot.state, requirement_coverage={"K1": RequirementCoverage(("C-004",), "none")})
    )
    assert open_loop_reminder(snapshot, (("K1", "Do not change inputs"),)) == ""
    footer = open_loop_reminder(snapshot, (("K1", "Do not change inputs"), ("R2", "Required behavior")))
    assert "[R2]" in footer
    assert "K1" not in footer and "C-004" not in footer
    assert "K1" in "\n".join(attention_lines(snapshot, (("K1", "Do not change inputs"),)))
