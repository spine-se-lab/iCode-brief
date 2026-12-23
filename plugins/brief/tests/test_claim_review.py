# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Reviews compare the actual work with each requirement, independent of suggested links."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import json

import pytest
from brief_testing import ScriptedModel, claim, delta, open_gate, record_edit, set_requirements, verdict
from plugins.brief.scripts.brief.implementation.evidence.models import EvidenceRecord
from plugins.brief.scripts.brief.implementation.gate.controller import STATE
from plugins.brief.scripts.brief.implementation.ports import ModelReply
from plugins.brief.scripts.brief.implementation.review import REVIEW_PROMPT, review_changes


class RequestModel(ScriptedModel):
    async def complete(self, *, response_schema, **kwargs):
        if response_schema["title"] == "IssueRequirementExtraction":
            # Splitting a task into items can lose a condition supplied in a follow-up.
            return ModelReply(
                json.dumps(
                    {
                        "goal": "Display a total.",
                        "requirements": [{"id": "R1", "text": "Display a total.", "reference_derived": False}],
                        "constraints": [],
                        "signature_changes": [],
                    }
                )
            )
        return await super().complete(response_schema=response_schema, **kwargs)


async def test_review_preserves_user_scope_across_extraction_and_restore(tmp_path):
    root = tmp_path.resolve()
    model = RequestModel([delta(coverage={"R1": []})], [verdict("R1", "met", ["E-001"])])
    gate, session = await open_gate(root, model)
    request = "Display a total on all pages."
    correction = "Limit this to the summary page."
    gate.capture_user_input("u1", request)
    gate.capture_user_input("u2", correction)
    await gate.update_requirements()
    (root / "pages.py").write_text("if page == 'summary': display(total)", encoding="utf-8")
    await record_edit(session, "pages.py", step=1)
    gate.save()

    restored, _ = await open_gate(root, model)
    await restored.review_brief()

    prompt = json.loads(model.asked[-1])
    assert prompt["original_request"] == f"{request}\n\n--- User follow-up ---\n\n{correction}"
    assert prompt["items"][0]["requirement"] == "Display a total."
    assert "repository_context" not in prompt
    assert "original_request" in REVIEW_PROMPT


async def test_review_uses_current_code_and_unlinked_claim_without_a_test(tmp_path):
    model = ScriptedModel(
        [
            delta(
                claims=[claim("The empty branch returns zero.", ["E-001"], ["total.py"])],
                coverage={"R1": [], "R2": ["<new:0>"], "R3": []},
            )
        ],
        [
            verdict("R1", "met", ["C-001"]),
            verdict("R2", "partial", ["E-001"], check="Reject negative inputs.")
            | {"why": "The sum works but negative inputs are still accepted."},
            verdict("R3", "met", ["E-001"]),
        ],
    )
    gate, session = await open_gate(tmp_path.resolve(), model)
    await set_requirements(session, "Return zero for no values.", "Sum and reject negatives.", "Sum all values.")
    source = "def total(values): return sum(values)"
    (tmp_path / "total.py").write_text(source, encoding="utf-8")
    await record_edit(session, "total.py", step=1)
    await gate.automatic_brief()
    result = await gate.review_brief()
    prompt = json.loads(model.asked[-1])
    assert prompt["original_request"] == ""
    assert prompt["items"][0]["suggested_claims"] == []
    assert prompt["changes"]["E-001"]["total.py"] == source
    assert prompt["claims"]["C-001"]["statement"] == "The empty branch returns zero."
    assert "test" not in REVIEW_PROMPT.lower()
    assert "evidence" not in prompt
    assert result["requirement_statuses"]["met"] == ["R1", "R3"]
    assert result["requirement_statuses"]["partial"] == ["R2"]
    (group,) = result["open_items"]["groups"]
    assert group["why"] == "The sum works but negative inputs are still accepted."
    assert group["check"] == "Reject negative inputs."
    assert result["next_check"] == "R2: Reject negative inputs."
    assert result["next_check"] in result["priority_checks"]
    assert "next_action" not in result
    assert "inspect_brief" not in result["next_check"]
    assert (await gate.review_brief())["next_check"] == result["next_check"]
    assert len(model.asked) == 1
    assert session.claims.snapshot().state.requirement_status["R1"].claim_ids == ("C-001",)


async def test_current_file_supersedes_a_previous_change(tmp_path):
    model = ScriptedModel([delta(coverage={"R1": []})], [verdict("R1", "met", ["E-001"])])
    gate, session = await open_gate(tmp_path.resolve(), model)
    await set_requirements(session, "Return zero.")
    path = tmp_path / "total.py"
    path.write_text("total = 0", encoding="utf-8")
    await record_edit(session, "total.py", step=1)
    await gate.automatic_brief()
    assert (await gate.review_brief())["requirement_statuses"]["met"] == ["R1"]
    path.write_text("total = 1", encoding="utf-8")
    await record_edit(session, "total.py", step=2)
    model.verdicts = [verdict("R1", "unverified", ["E-002"], check="Return zero instead of one.")]
    result = await gate.review_brief()
    assert result["requirement_statuses"]["unverified"] == ["R1"]
    assert json.loads(model.asked[-1])["changes"] == {"E-002": {"total.py": "total = 1"}}


def test_hidden_script_writes_need_a_matching_observation(tmp_path):
    root = tmp_path.resolve()
    for name in ("changed.py", "unrelated.py", "mentioned.py"):
        (root / name).write_text(name, encoding="utf-8")
    changes = review_changes(
        str(root),
        (
            EvidenceRecord(1, "change", "ok", "bash", opaque_write=True, action_input="update changed.py mentioned.py"),
            EvidenceRecord(
                2,
                "observation",
                "ok",
                "bash",
                action_input="git status --short",
                excerpt=" M changed.py\n M unrelated.py\n",
            ),
        ),
    )
    assert changes == {"E-001": {"changed.py": "changed.py"}}


def test_review_omits_sensitive_and_out_of_scope_files(tmp_path):
    root = tmp_path.resolve() / "repo"
    root.mkdir()
    (root.parent / "outside").write_text("private", encoding="utf-8")
    (root / "link").symlink_to(root.parent / "outside")
    (root / ".env").write_text("secret", encoding="utf-8")
    (root / "data").write_bytes(b"x\x00y")
    row = EvidenceRecord(
        1, "change", "ok", "bash", files=("../outside", "link", ".env", "data"), deleted_files=("old.py",)
    )
    assert review_changes(str(root), (row,)) == {"E-001": {"old.py": "[deleted]"}}


@pytest.mark.parametrize("previous_version", [None, 2, 3])
async def test_existing_session_rechecks_legacy_verdict_once(tmp_path, previous_version):
    root = tmp_path.resolve()
    model = ScriptedModel([delta(coverage={"R1": []})], [verdict("R1", "unverified", [], check="Check the result.")])
    gate, session = await open_gate(root, model)
    await set_requirements(session, "Return zero.")
    (root / "total.py").write_text("total = 0", encoding="utf-8")
    await record_edit(session, "total.py", step=1)
    assert (await gate.review_brief())["requirement_statuses"]["unverified"] == ["R1"]
    if previous_version is None:
        gate.state()[STATE].pop("review_version")
        gate.state()[STATE].pop("last_open")
    else:
        gate.state()[STATE]["review_version"] = previous_version
    gate.save()

    model.verdicts = [verdict("R1", "met", ["E-001"])]
    reopened, _ = await open_gate(root, model)
    assert (await reopened.review_brief())["requirement_statuses"]["met"] == ["R1"]
    assert not (await reopened.review_brief())["open_items"]
    assert len(model.asked) == 2


async def test_unknown_or_empty_citations_cannot_establish_completion(tmp_path):
    model = ScriptedModel(
        [delta(coverage={"R1": [], "R2": []})], [verdict("R1", "met", ["C-999"]), verdict("R2", "met", [])]
    )
    gate, session = await open_gate(tmp_path.resolve(), model)
    await set_requirements(session, "Return zero.", "Reject invalid inputs.")
    await record_edit(session, "total.py", step=1)
    result = await gate.review_brief()
    assert result["requirement_statuses"]["by_rule"] == ["R1", "R2"]
    assert result["open_items"]
