# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Shared doubles and builders for the Brief plugin tests."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import json

from plugins.brief.scripts.brief.adapters.session.config import load_brief_options
from plugins.brief.scripts.brief.adapters.session.storage import Artifacts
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


async def record_test_run(session, *, step=1):
    """One goal with requirement R1 and one passing run of its test file."""
    if not session.goals.snapshot().description:
        await session.goals.replace(GoalState("Fix total", (GoalConclusion("Return the total.", tag="criteria"),)))
    await session.evidence.record(
        kind="test",
        outcome="ok",
        tool_name="bash",
        tool_kind="shell",
        action_class="test",
        exit_code=0,
        step=step,
        target="pytest test_total.py",
        summary="1 passed",
        excerpt="1 passed",
        raw_result="1 passed",
        files=("test_total.py",),
    )
