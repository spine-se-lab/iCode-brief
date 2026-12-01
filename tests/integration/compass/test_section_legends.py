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
        "Goal",
        (
            GoalConclusion("Do the task", tag="criteria"),
            GoalConclusion("Preserve inputs", tag="constraint"),
        ),
    )
    return snapshot, goal


def test_full_brief_explains_each_section_before_its_rows_once():
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, ())
    assert body.count("Key:") == 1
    assert body.index("Requirements:") < body.index("Legend (also used below):") < body.index("  ! R1:")
    assert body.count("Legend (also used below):") == 1
    assert "  ! K1:" in body
    assert body.index("Claims (") < body.index("Key:") < body.index("- C-")
    assert "claimed:" not in body and "no-evidence:" not in body and "code-read:" not in body
    assert "[Goal & Claims" not in body
    formatted = brief_text(body)
    assert formatted.plain.count("Key:") == 1
    assert any(formatted.plain[span.start : span.end].strip() == "Key:" for span in formatted.spans)


def test_compact_sections_share_one_local_symbol_legend():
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
    assert "! R1:" in body and "! K1:" in body
    assert body.count("Legend (also used below):") == 1
    assert body.index("Requirements:") < body.index("Legend (also used below):") < body.index("! R1:")
    assert brief_text(body).plain.count("Legend (also used below):") == 1


@pytest.mark.parametrize("budget", [1, 150, 500, 900, 1500, 5000, 15000])
def test_section_keys_do_not_bypass_brief_budget(budget):
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, (), brief_budget_chars=budget)
    assert len(body) <= budget
    if "grounding=" in body and budget >= 3000:
        assert body.index("grounding describes") < body.index("grounding=")
    if "! R1:" in body:
        assert body.index("Legend (also used below):") < body.index("! R1:")


def test_constraint_only_brief_has_legend_and_claims_explain_only_displayed_sources():
    snapshot, _ = fixture()
    from dataclasses import replace

    snapshot = replace(snapshot, claims=snapshot.claims[:2])
    goal = GoalState("Goal", (GoalConclusion("Preserve inputs", tag="constraint"),))
    body = render_active_brief(snapshot, goal, ())
    assert body.index("Constraints:") < body.index("Legend (also used below):") < body.index("! K1:")
    claims = body[body.index("Claims (") :]
    assert "agent-only =" in claims and "code-read =" in claims
    assert "repo-test =" not in claims and "session-test =" not in claims
    assert "Claims index recorded observations and assessments." in claims
    assert "Parenthesized E-IDs link evidence." in claims
    assert "grounding" not in body[: body.index("Claims (")]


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
