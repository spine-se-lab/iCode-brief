"""Remove generated questions while retaining original failed checks."""

import pytest

from compass.adapters.icode.tui.brief_text import brief_text
from compass.briefing.render import render_active_brief
from compass.gate.controller import STATE
from compass.task_contract.models import GoalConclusion, GoalState
from tests.integration.compass.support import MaintenanceProbe
from tests.integration.compass.test_failed_scope_capture import merged_case
from tests.integration.compass.test_flat_gate import new_gate


@pytest.mark.parametrize("budget", [None, 15000, 6000, 1500, 500])
def test_brief_omits_generated_questions_but_retains_failure_scope_and_budget(budget):
    snapshot, goal, evidence = merged_case()
    body = render_active_brief(snapshot, goal, evidence, brief_budget_chars=budget)
    assert "Verification focus" not in body
    assert "Which public entry points" not in body
    assert "Which action checks" not in body
    if budget is None or budget >= 1500:
        assert "Failure review" not in body
        from compass.briefing.failures import failed_check_reviews

        assert failed_check_reviews(snapshot, evidence)[0]["evidence_id"] == "E-112"
        assert "deprecated=False" in str(failed_check_reviews(snapshot, evidence))
    if budget is not None:
        assert len(body) <= budget


def test_historical_ui_hides_question_section_without_rewriting_archive():
    original = (
        "Goal: Task\nVerification focus — questions, not findings:\n"
        "- R1: Requirement — Which public entry points remain unchecked?\n"
        "  wrapped question continuation\n\n"
        "Failure review: E-001 original failure\n"
        "OPEN LOOPS — weak support:\nSuggest to deep look: R1."
    )
    shown = brief_text(original).plain
    assert "Verification focus" not in shown and "wrapped question" not in shown
    assert "Which public" not in shown
    assert "E-001 original failure" in shown and "Suggest to deep look: R1." in shown
    assert "Verification focus" in original


@pytest.mark.asyncio
async def test_restored_old_projection_refreshes_once_without_model_call(tmp_path):
    probe = MaintenanceProbe()
    gate = new_gate(tmp_path, probe)
    session = await gate.ready()
    await session.goals.replace(GoalState("Goal", (GoalConclusion("Requirement", tag="criteria"),)))
    gate.save()
    gate.queue_brief(session)
    gate.save()
    state = gate.state()[STATE]
    latest = state["delivery"]["latest"]
    latest.update(
        claim_projection_version=9,
        body="Failure review (13 historical checks):\nOld failure summary",
    )
    latest["text"] = latest["body"]
    sequence = latest["sequence"]
    gate.store.save(state)
    await gate.aclose()
    restored = new_gate(tmp_path, probe)
    try:
        result = await restored.prepare_brief_for_request()
        assert result["sequence"] == sequence + 1
        assert result["claim_projection_version"] == 14
        assert "Failure review" not in result["text"] and "Requirement" in result["text"]
        assert await restored.prepare_brief_for_request() == result
        assert not probe.prompts
    finally:
        await restored.aclose()
