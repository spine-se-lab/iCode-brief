# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""The Brief with statuses updated on review only: no status in the text, each status in the review result."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import re

import pytest
from brief_testing import RecordedModel, open_gate, record_test_run
from plugins.brief.scripts.brief.adapters.hooks.delivery import context_text
from plugins.brief.scripts.brief.implementation.briefing.render import ASSESSED_NOTE, STATUS_ON_REVIEW_NOTE
from plugins.brief.scripts.brief.implementation.gate.controller import STATE
from plugins.brief.scripts.brief.implementation.model_calls.policy import ModelCallError

_MARKED = re.compile(r"(?m)^\s*[!?]\s*[RK]\d+:")
_ALL_MET = "All assessed items are met."
_REVIEW_KEYS = {
    "outcome",
    "advisory_only",
    "revision",
    "brief_sequence",
    "priority_checks",
    "review_items",
    "closing_maintenance",
    "open_items",
    "assessment",
    "review_guidance",
    "reminder",
}


class DownModel:
    async def complete(self, **_request):
        raise ModelCallError("provider_error")


async def _gate(root, *, automatic=False, model=None):
    if automatic:
        (root / "brief.json").write_text('{"auto_update_requirement_status":true}', encoding="utf-8")
    return await open_gate(root, model or RecordedModel())


async def _review(gate):
    await gate.inspect(["R1"])
    gate.confirm_inspection(["R1"])
    return await gate.review_brief()


async def _edit_test_file(gate, session):
    await session.evidence.record(
        kind="change",
        outcome="ok",
        tool_name="edit",
        step=2,
        target="test_total.py",
        summary="changed",
        files=("test_total.py",),
    )
    await gate.update_brief()


def _assert_shows_no_status(body):
    assert not _MARKED.search(body)
    assert "Legend" not in body
    assert ASSESSED_NOTE not in body
    assert _ALL_MET not in body
    assert STATUS_ON_REVIEW_NOTE in body


async def test_brief_shows_no_status_between_reviews(tmp_path):
    gate, session = await _gate(tmp_path.resolve())
    await record_test_run(session)
    await gate.automatic_brief()
    first = gate.latest_brief()
    _assert_shows_no_status(first["body"])
    assert "  R1: Return the total. (C-001)" in first["body"]

    result = await _review(gate)
    assert result["requirement_statuses"]["met"] == ["R1"]
    reviewed = gate.latest_brief()
    # The verdict changes nothing the Brief shows. It is a new version all the same: what a shortened
    # text keeps follows the verdict, and the next change notice compares against it.
    assert reviewed["body"] == first["body"]
    assert reviewed["sequence"] == first["sequence"] + 1
    assert gate.state()[STATE]["delivery"]["shown_status"]["R1"]["state"] == "met"

    await _edit_test_file(gate, session)
    edited = gate.latest_brief()["body"]
    _assert_shows_no_status(edited)
    # The Claim link follows the ledger at once; the line says nothing about the status either way.
    assert "  R1: Return the total.\n" in edited

    await gate.review_brief()
    again = gate.latest_brief()["body"]
    _assert_shows_no_status(again)
    assert "Changed since the last Brief: R1 were met (on E-001)" in again
    assert "Previous support expired for R1." in again


async def test_brief_shows_no_status_before_maintenance_has_run(tmp_path):
    gate, session = await _gate(tmp_path.resolve(), model=DownModel())
    await record_test_run(session)
    await gate.automatic_brief()
    assert not session.current_claims().state.requirement_coverage
    _assert_shows_no_status(session.brief_for_request())


async def test_automatic_mode_still_marks_requirements(tmp_path):
    gate, session = await _gate(tmp_path.resolve(), automatic=True)
    await record_test_run(session)
    await gate.automatic_brief()
    body = gate.latest_brief()["body"]
    assert "Legend (also used below): ! = no strong evidence recorded; ? = limited support." in body
    assert STATUS_ON_REVIEW_NOTE not in body
    assert "attention_ids" not in gate.latest_brief()

    await _edit_test_file(gate, session)
    assert "  ! R1: Return the total." in gate.latest_brief()["body"]
    assert "attention_ids" not in gate.latest_brief()


@pytest.mark.parametrize("automatic", [False, True])
async def test_review_lists_the_status_of_each_requirement(tmp_path, automatic):
    gate, session = await _gate(tmp_path.resolve(), automatic=automatic)
    await record_test_run(session)
    await gate.automatic_brief()

    met = await _review(gate)
    assert met.keys() >= _REVIEW_KEYS
    # A passing repository test needs no assessment in automatic mode: its rule-based level stands.
    standing = "by_rule" if automatic else "met"
    assert met["requirement_statuses"] == {"met": [], "partial": [], "unverified": [], "by_rule": []} | {
        standing: ["R1"]
    }
    assert not met["open_items"]

    await _edit_test_file(gate, session)
    lapsed = await gate.review_brief()
    if lapsed["outcome"] == "needs_inspect":
        lapsed = await _review(gate)
    assert lapsed["requirement_statuses"] == {"met": [], "partial": [], "unverified": [], "by_rule": ["R1"]}
    assert [group["items"] for group in lapsed["open_items"]["groups"]] == [["R1"]]
    for result in (met, lapsed):
        counts = {status: len(ids) for status, ids in result["requirement_statuses"].items()}
        assert counts == result["assessment"]


async def test_requirements_to_keep_follow_the_last_review_until_their_basis_changes(tmp_path):
    gate, session = await _gate(tmp_path.resolve())
    await record_test_run(session)
    await gate.automatic_brief()
    # Not reviewed yet.
    assert gate.latest_brief()["attention_ids"] == ["R1"]

    await _review(gate)
    # The review found it met: the verdict stands over the rule-based level.
    assert gate.latest_brief()["attention_ids"] == []

    await _edit_test_file(gate, session)
    # Its supporting Claim lapsed after that review: back until the next review.
    assert session.claims.snapshot().state.pending_status_checks == {"R1": True}
    assert gate.latest_brief()["attention_ids"] == ["R1"]


def _long_brief(rows, **extra):
    lines = ["Goal: Fix total", "", "Requirements:", *rows]
    return {"sequence": 1, "text": "\n".join(lines)} | extra


def test_shortened_brief_keeps_the_named_requirements():
    rows = [f"  R{number}: {'requirement text ' * 36}" for number in range(1, 41)]
    plain = context_text(_long_brief(rows))
    assert "Brief shortened." in plain
    assert "  R39:" not in plain

    kept = context_text(_long_brief(rows, attention_ids=["R39", "R4"]))
    assert "  R39:" in kept
    assert "  R4:" in kept
    # R4 names one requirement, not every ID that starts with it.
    assert "  R40:" not in kept


def test_shortened_brief_still_keeps_marked_lines():
    rows = [f"  R{number}: {'requirement text ' * 36}" for number in range(1, 39)]
    rows += [f"  ! R39: {'requirement text ' * 36}", f"  R40: {'requirement text ' * 36}"]
    kept = context_text(_long_brief(rows))
    assert "  ! R39:" in kept
    assert "  R40:" not in kept
