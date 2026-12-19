# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Offline integration checks for the Brief status switch."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import json

import pytest
from plugins.brief.scripts.brief.adapters.session.config import load_brief_options
from plugins.brief.scripts.brief.adapters.session.storage import Artifacts
from plugins.brief.scripts.brief.adapters.ui.commands import assessment_label
from plugins.brief.scripts.brief.implementation.gate.controller import BriefGate
from plugins.brief.scripts.brief.implementation.ports import ModelReply
from plugins.brief.scripts.brief.implementation.task_contract.models import GoalConclusion, GoalState


class RecordedModel:
    def __init__(self):
        self.calls = []

    async def complete(self, *, response_schema, **_):
        title = response_schema["title"]
        self.calls.append(title)
        if title == "ClaimMaintenanceDelta":
            first = self.calls.count(title) == 1
            claim = {
                "statement": "pytest test_total.py passed.",
                "kind": "observation",
                "dependency_files": ["test_total.py"],
                "evidence_refs": ["E-001"],
                "evidence_digest": "1 passed",
                "assumes_external_provision": False,
            }
            delta = {
                "new_claims": [claim] if first else [],
                "augment": [],
                "merge": [],
                "deactivate": [],
                "conflicts": [],
                "contradiction_scan": [],
                "coverage_retractions": [],
                "requirement_coverage": [{"requirement_id": "R1", "covered_by": ["<new:0>"] if first else []}],
            }
            return ModelReply(json.dumps(delta))
        if title == "RequirementCheck":
            return ModelReply('{"checks":[]}')
        assert title == "BriefRequirementAssessment"
        # Repeat the old citation even after an edit. The ledger must independently reject it.
        row = {
            "id": "R1",
            "about": "behaviour",
            "scope_gap": "",
            "gap_blocks": False,
            "status": "met",
            "why": "test_total passed",
            "check": "",
            "evidence_refs": ["E-001"],
        }
        return ModelReply(json.dumps({"assessments": [row]}))


async def open_gate(root, model):
    options = load_brief_options(root)
    options.pop("delivery_mode")
    gate = BriefGate(
        directory=root / "session", cwd=root, session_id="test", model=model, artifacts=Artifacts(), **options
    )
    gate.standalone = True
    gate.bind()
    return gate, await gate.ready()


@pytest.mark.parametrize("action", ["test", "new_test"])
@pytest.mark.parametrize("automatic", [False, True])
async def test_review_timing(tmp_path, action, automatic):
    root = tmp_path.resolve()
    if automatic:
        (root / "brief.json").write_text('{"auto_update_requirement_status":true}', encoding="utf-8")
    model = RecordedModel()
    gate, session = await open_gate(root, model)
    await session.goals.replace(GoalState("Fix total", (GoalConclusion("Return the total.", tag="criteria"),)))
    await session.evidence.record(
        kind="test",
        outcome="ok",
        tool_name="bash",
        tool_kind="shell",
        action_class=action,
        exit_code=0,
        step=1,
        target="pytest test_total.py",
        summary="1 passed",
        excerpt="1 passed",
        raw_result="1 passed",
        files=("test_total.py",),
    )
    await gate.automatic_brief()
    state = session.claims.snapshot().state
    assert state.processed_evidence_seq == 1
    assert state.requirement_coverage["R1"].claim_ids == ("C-001",)
    assert ("! R1:" in gate.latest_brief()["body"]) == (not automatic)
    await gate.inspect(["R1"])
    gate.confirm_inspection(["R1"])
    await gate.update_brief()
    await gate.finish_turn()
    # Automatic mode keeps the existing repository-test rule and assesses new tests.
    expected = automatic and action == "new_test"
    assert bool(session.claims.snapshot().state.requirement_status) == expected
    assert model.calls.count("BriefRequirementAssessment") == int(expected)
    result = await gate.review_brief()
    assert result["outcome"] == "review_ready"
    if automatic:
        return
    await gate.review_brief()
    before = session.claims.snapshot().state.requirement_status
    assert before["R1"].status == "met"
    assert model.calls.count("BriefRequirementAssessment") == 1
    await session.evidence.record(
        kind="change",
        outcome="ok",
        tool_name="edit",
        step=2,
        target="test_total.py",
        summary="changed",
        files=("test_total.py",),
    )
    assert session.current_claims().state.requirement_status == before
    await gate.update_brief()
    assert session.claims.snapshot().state.requirement_status == before
    gate, session = await open_gate(root, model)
    assert assessment_label(session.current_claims(), "R1") == "met"
    assert session.claims.snapshot().state.pending_status_checks == {"R1": True}
    await gate.finish_turn()
    assert session.claims.snapshot().state.requirement_status == before
    assert model.calls.count("BriefRequirementAssessment") == 1
    await gate.review_brief()
    assert assessment_label(session.current_claims(), "R1") == "expired"
    assert model.calls.count("BriefRequirementAssessment") == 2


@pytest.mark.parametrize("value", [None, "false", 0, 1])
def test_flag_requires_boolean(tmp_path, value):
    config = {"auto_update_requirement_status": value}
    (tmp_path / "brief.json").write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="auto_update_requirement_status"):
        load_brief_options(tmp_path)
