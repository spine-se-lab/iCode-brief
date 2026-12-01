"""Reading guidance introduces associations without claiming completion."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from compass.adapters.icode.tui.brief_text import brief_text
from compass.briefing.budget import delivery_body
from compass.briefing.render import (
    BRIEF_READING_GUIDE,
    open_loop_reminder,
    render_active_brief_with_actions,
)
from compass.task_contract.extraction import requirement_entries
from tests.integration.compass.test_compact_open_loops import case


@pytest.mark.parametrize("budget", [None, 15000, 5000, 3000])
def test_guide_precedes_report_and_explains_bindings_and_inspection(budget):
    snapshot, goal = case()
    goal = replace(
        goal,
        conclusions=(
            replace(goal.conclusions[0], reference_derived=True),
            *goal.conclusions[1:],
        ),
    )
    body, _ = render_active_brief_with_actions(snapshot, goal, (), brief_budget_chars=budget)
    assert body.startswith(BRIEF_READING_GUIDE)
    assert body.count("How to read this Brief:") == 1
    assert "C = recorded finding" in body
    assert "these markers do not certify completion" in body
    assert 'inspect_compass_brief(["claims"])' in body
    assert body.index("How to read") < body.index("Goal:")
    assert body.endswith(open_loop_reminder(snapshot, requirement_entries(goal)))
    if budget:
        assert len(body) <= budget
    shown = brief_text(body)
    assert any(shown.plain[span.start : span.end] == "How to read this Brief:" for span in shown.spans)


@pytest.mark.parametrize("budget", [900, 1500])
def test_tiny_budget_omits_guide_explicitly_instead_of_displacing_records(budget):
    snapshot, goal = case()
    body, actions = render_active_brief_with_actions(snapshot, goal, (), brief_budget_chars=budget)
    assert "How to read this Brief" not in body
    assert "reading_guide_omitted_for_budget" in actions
    assert len(body) <= budget


def test_pending_maintenance_diagnostics_do_not_displace_guide():
    snapshot, goal = case()
    snapshot = replace(
        snapshot,
        state=replace(
            snapshot.state,
            maintenance_rejections=({"operation": "augment", "payload": {}, "reason": "unknown Claim"},),
        ),
    )
    body, _ = render_active_brief_with_actions(snapshot, goal, (), brief_budget_chars=15000)
    assert "Maintenance incomplete" not in body
    assert body.startswith(BRIEF_READING_GUIDE)
    assert body.count("How to read this Brief:") == 1
    assert body.index("How to read") < body.index("Goal:")


def test_host_expansion_of_guide_still_converges_within_budget():
    snapshot, goal = case()
    body, actions = render_active_brief_with_actions(
        snapshot,
        goal,
        (),
        brief_budget_chars=3000,
        detail_renderer=lambda text: text.replace("How to read this Brief:", "X" * 10000),
    )
    assert len(body) <= 3000
    assert "reading_guide_omitted_for_budget" in actions


def test_delivery_and_tool_name_adaptation_keep_guide_at_start():
    snapshot, goal = case()

    def render():
        return render_active_brief_with_actions(snapshot, goal, (), detail_entry="host_inspect")[0]

    session = SimpleNamespace(
        claims=SimpleNamespace(snapshot=lambda: snapshot),
        evidence=SimpleNamespace(snapshot=lambda: ()),
        brief_for_request=render,
    )
    body, _, _ = delivery_body(session, 15000)
    assert body.startswith("How to read this Brief:")
    assert 'host_inspect(["claims"])' in body
    assert "inspect_compass_brief" not in body
