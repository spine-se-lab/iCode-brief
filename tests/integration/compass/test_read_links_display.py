"""Brief display changes must retain Evidence and navigable Claim links."""

from dataclasses import replace

import pytest
from textual.widgets import TabbedContent

from compass.adapters.icode.tui.brief_text import brief_text
from compass.adapters.icode.tui.presentation import brief_entries
from compass.adapters.icode.tui.status import CompassStatusDialog
from compass.briefing.evidence import render_previously_read
from compass.briefing.render import (
    _render_minimal_brief,
    render_active_brief_with_actions,
)
from compass.claims.models import RequirementCoverage
from compass.evidence.models import EvidenceRecord
from compass.task_contract.extraction import requirement_entries
from tests.integration.compass.test_popup_groups import PopupApp, sample


def fixture():
    state = sample()
    coverage = RequirementCoverage(("C-001", "C-002"), "repo")
    claims = replace(
        state.claim_snapshot,
        state=replace(
            state.claim_snapshot.state,
            active_ids=("C-001", "C-002"),
            requirement_coverage={"R1": coverage, "K1": coverage},
        ),
    )
    evidence = (
        EvidenceRecord(
            1,
            "observation",
            "ok",
            "read_file",
            tool_kind="filesystem.read",
            target="read_inventory_only.py",
            files=("read_inventory_only.py",),
            read_full=True,
            action_class="read",
        ),
    )
    return state, claims, evidence


@pytest.mark.parametrize("budget", [None, 15000, 1500, 500])
def test_no_read_inventory_in_brief_but_internal_read_record_is_available(budget):
    state, claims, evidence = fixture()
    before = evidence
    body, actions = render_active_brief_with_actions(
        claims,
        state.goal_state,
        evidence,
        brief_budget_chars=budget,
        max_already_read=100,
    )
    assert "Already read:" not in body and "read_inventory_only.py" not in body
    assert all(not action.startswith("already_read_") for action in actions)
    assert evidence == before
    assert "read_inventory_only.py" in "\n".join(render_previously_read(evidence))
    if budget:
        assert len(body) <= budget


def test_requirement_and_constraint_refs_follow_content_in_full_and_compact_views():
    state, claims, evidence = fixture()
    full, _ = render_active_brief_with_actions(claims, state.goal_state, evidence)
    compact = _render_minimal_brief(
        claims,
        state.goal_state,
        requirements=requirement_entries(state.goal_state),
        step=1,
        tensions=[],
        conflicts=[],
        budget=5000,
        include_contract_content=True,
    )
    for body in (full, compact):
        for identity, content in (
            ("R1", "First page starts at item 1"),
            ("K1", "Do not mutate input"),
        ):
            row = next(
                line for line in body.splitlines() if identity in line and content in line and "(C-001, C-002)" in line
            )
            assert row.endswith("(C-001, C-002)")
            assert row.index(content) < row.index("C-001")


def test_ui_references_are_suffixes_and_navigation_is_preserved():
    state, claims, evidence = fixture()
    groups, lookup = brief_entries(state.goal_state, claims, evidence)
    assert "already-read" not in groups
    assert lookup["R1"].summary == "First page starts at item 1 [C-001, C-002]"
    assert lookup["K1"].summary == "Do not mutate input [C-001, C-002]"
    assert lookup["R1"].meta == ""  # do not repeat the same IDs on a second line
    assert lookup["R1"].links == ("C-001", "C-002")
    assert "E-001" in lookup and "C-001" in lookup


def test_historical_display_hides_inventory_without_hiding_following_sections_or_rewriting_source():
    source = "Goal: Task\nAlready read:\n- hidden.py [read fully]\n\nFailure review: preserve failure\nEvidence recorded: E-001\nOPEN LOOPS — weak support:\nSuggest to deep look: R1."
    rendered = brief_text(source).plain
    assert "Already read" not in rendered and "hidden.py" not in rendered
    assert "preserve failure" in rendered and "E-001" in rendered
    assert "Suggest to deep look: R1." in rendered
    assert "hidden.py" in source


@pytest.mark.asyncio
async def test_read_tab_is_absent_and_remaining_tabs_still_navigate():
    dialog = CompassStatusDialog(sample())
    app = PopupApp(dialog)
    async with app.run_test(size=(80, 30)) as pilot:
        tabs = dialog.query_one(TabbedContent)
        assert not dialog.query("#zone-already-read")
        tabs.active = "zone-claims"
        await pilot.pause()
        assert dialog.query_one("#compass-claims-list").is_on_screen
        assert dialog.query_one("#compass-close").is_on_screen
