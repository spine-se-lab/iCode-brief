"""Read labels before their entries, in the Brief and the read-only UI."""

import pytest
from textual.widgets import Static, TabbedContent

from compass.adapters.icode.tui.brief_text import brief_text
from compass.adapters.icode.tui.status import CompassStatusDialog
from compass.briefing.render import _render_minimal_brief, render_active_brief
from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.test_popup_groups import PopupApp, sample


def fixture():
    records = tuple(
        ClaimRecord(f"C-{i:03}", f"Observation {i}", "stated", "test", i, grounding=grounding)
        for i, grounding in enumerate(("agent_only", "repo", "issue", "self_check", "new_test", "repo_test"), 1)
    )
    snapshot = ClaimSnapshot(ClaimState(active_ids=tuple(c.id for c in records)), records)
    goal = GoalState(
        "Goal", (GoalConclusion("Do the task", tag="criteria"), GoalConclusion("Preserve inputs", tag="constraint"))
    )
    return snapshot, goal


def test_full_brief_explains_each_section_before_its_rows_once():
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, ())
    assert body.count("Key:") == 1
    assert body.index("Key:") < body.index("Requirements:") < body.index("  R1 no linked claims:")
    assert "  K1 no linked claims:" in body
    assert "! R1" not in body and "? R1" not in body
    assert "[Goal & Claims" not in body
    formatted = brief_text(body)
    assert formatted.plain.count("Key:") == 1
    assert any(formatted.plain[span.start : span.end].strip() == "Key:" for span in formatted.spans)


def test_compact_sections_use_labels_without_symbols_or_repeated_keys():
    snapshot, goal = fixture()
    body = _render_minimal_brief(
        snapshot,
        goal,
        requirements=(("R1", "Task"), ("K1", "Constraint")),
        step=2,
        tensions=[],
        conflicts=[],
        budget=5000,
        include_contract_content=True,
    )
    assert "R1/no linked claims" in body and "K1/no linked claims" in body
    assert "R1!" not in body and "K1?" not in body
    assert "Key:" not in body  # The enclosing renderer owns the single global guide.


@pytest.mark.parametrize("budget", [1, 150, 500, 900, 1500, 5000, 15000])
def test_section_keys_do_not_bypass_brief_budget(budget):
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, (), brief_budget_chars=budget)
    assert len(body) <= budget
    if "grounding=" in body and budget >= 3000:
        assert body.index("grounding = evidence source") < body.index("grounding=")
    if "R1!" in body:
        assert body.index("Key:") < body.index("R1!")


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 30), (140, 44)])
async def test_tab_key_is_above_list_and_does_not_change_counts_or_selection(size):
    dialog = CompassStatusDialog(sample())
    app = PopupApp(dialog)
    async with app.run_test(size=size) as pilot:
        for key in ("requirements", "constraints", "claims"):
            dialog.query_one(TabbedContent).active = f"zone-{key}"
            await pilot.pause()
            legend = dialog.query_one(f"#compass-{key}-legend", Static)
            listing = dialog.query_one(f"#compass-{key}-list")
            assert legend.is_on_screen and listing.is_on_screen
            assert legend.region.bottom <= listing.region.y
            assert listing.option_count == len(dialog.groups[key])
            assert listing.region.height >= 1
            assert dialog.query_one("#compass-close").is_on_screen
        assert "repo-test = repository-original test" in str(legend.render())
        entry = dialog.lookup["C-001"]
        assert entry.body.index("Key:") < entry.body.index("Claim\n")
        assert any(entry.body[start:end] == "Key:" for start, end in entry.emphasis)
