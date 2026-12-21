# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Which later records end the support a requirement's status stood on, and what restores it."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import pytest
from brief_testing import (
    ScriptedModel,
    claim,
    delta,
    open_gate,
    record_edit,
    record_run,
    review,
    set_requirements,
    verdict,
)

_MET = {"met": ["R1"], "partial": [], "unverified": [], "by_rule": []}
_LAPSED = {"met": [], "partial": [], "unverified": [], "by_rule": ["R1"]}
_TEST_ONLY = ("test_total.py",)
_WITH_SOURCE = ("total.py", "test_total.py")


def _row_id(value):
    if isinstance(value, str):
        return value
    if isinstance(value, tuple):
        return "test-scope" if value == _TEST_ONLY else "source-scope"
    return "met" if value == _MET else "lapsed"


async def _met_on_a_passing_run(root, scope, *, read_source=True):
    """R1 is met on one passing run of test_total.py; the Claim declares ``scope`` as what the run depends on."""
    model = ScriptedModel(
        [
            delta(
                claims=[claim("pytest test_total.py passed.", ["E-001", "E-002"], scope)], coverage={"R1": ["<new:0>"]}
            )
        ],
        [verdict("R1", "met", ["E-002"])],
    )
    gate, session = await open_gate(root, model)
    await set_requirements(session, "Return the total.")
    await session.evidence.record(
        kind="observation",
        outcome="ok",
        tool_name="read_file",
        tool_kind="filesystem.read",
        action_class="read",
        step=1,
        target="total.py" if read_source else "notes.txt",
        summary="read",
        files=("total.py" if read_source else "notes.txt",),
    )
    await record_run(session, step=2)
    await gate.automatic_brief()
    first = await review(gate)
    assert (first["requirement_statuses"], first["maintenance_error"]) == (_MET, "")
    return gate, session, model


def _scope(session):
    (record,) = session.claims.snapshot().claims
    return record.dependency_files


@pytest.mark.parametrize(
    ("scope", "edited", "expected"),
    [
        # The Claim names only its test file: any edit but one to another test file ends its support.
        (_TEST_ONLY, "test_total.py", _LAPSED),
        (_TEST_ONLY, "total.py", _LAPSED),
        (_TEST_ONLY, "helpers.py", _LAPSED),
        (_TEST_ONLY, "README.md", _LAPSED),
        (_TEST_ONLY, "test_other.py", _MET),
        # The Claim also names its source file: an edit to another source file is outside its scope.
        # The README lists this as a known limitation (changes to indirect dependencies), not as a goal.
        (_WITH_SOURCE, "test_total.py", _LAPSED),
        (_WITH_SOURCE, "total.py", _LAPSED),
        (_WITH_SOURCE, "helpers.py", _MET),
        (_WITH_SOURCE, "test_other.py", _MET),
        # Shared configuration and files that are no source code are in every scope.
        (_WITH_SOURCE, "conftest.py", _LAPSED),
        (_WITH_SOURCE, "README.md", _LAPSED),
    ],
    ids=_row_id,
)
async def test_edit_ends_the_support_of_a_claim_whose_scope_it_touches(tmp_path, scope, edited, expected):
    gate, session, _ = await _met_on_a_passing_run(tmp_path.resolve(), scope)
    assert _scope(session) == scope

    await record_edit(session, edited, step=3)
    await gate.update_brief()

    assert (await review(gate))["requirement_statuses"] == expected


async def test_scope_naming_a_file_no_cited_record_shows_is_not_kept(tmp_path):
    gate, session, _ = await _met_on_a_passing_run(tmp_path.resolve(), _WITH_SOURCE, read_source=False)
    # No cited record read or changed total.py, so the declared scope narrows nothing.
    assert _scope(session) == ()

    await record_edit(session, "helpers.py", step=3)
    await gate.update_brief()

    assert (await review(gate))["requirement_statuses"] == _LAPSED


async def test_failed_run_linked_to_the_claim_ends_a_met_status(tmp_path):
    gate, session, model = await _met_on_a_passing_run(tmp_path.resolve(), _TEST_ONLY)

    await record_run(session, step=3, passed=False)
    model.deltas.append(
        delta(
            augment=[{"id": "C-001", "evidence_refs": ["E-003"], "evidence_digest": "1 failed"}],
            coverage={"R1": ["C-001"]},
        )
    )
    await gate.update_brief()
    result = await review(gate)

    # The assessment still answers met on the earlier pass; the later linked failure overrules it.
    assert result["requirement_statuses"] == _LAPSED
    assert result["failure_evidence_ids"] == ["E-003"]
    (group,) = result["open_items"]["groups"]
    assert (group["items"], group["marker"]) == (["R1"], "!")
    assert (result["outcome"], result["maintenance_error"]) == ("review_ready", "")


async def test_review_lists_a_failed_run_no_claim_links(tmp_path):
    gate, session, _ = await _met_on_a_passing_run(tmp_path.resolve(), _TEST_ONLY)

    await record_run(session, step=3, passed=False)
    await gate.update_brief()

    assert (await review(gate))["failure_evidence_ids"] == ["E-003"]


async def test_passing_run_after_the_edit_restores_met(tmp_path):
    gate, session, model = await _met_on_a_passing_run(tmp_path.resolve(), _TEST_ONLY)
    await record_edit(session, "test_total.py", step=3)
    await gate.update_brief()
    assert (await review(gate))["requirement_statuses"] == _LAPSED
    coverage = session.claims.snapshot().state.requirement_coverage["R1"]
    assert (coverage.claim_ids, coverage.expired_ids) == ((), ("C-001",))

    await record_run(session, step=4)
    model.deltas.append(
        delta(
            claims=[claim("pytest test_total.py passed after the edit.", ["E-004"], _TEST_ONLY)],
            coverage={"R1": ["<new:0>"]},
        )
    )
    model.verdicts = [verdict("R1", "met", ["E-004"])]
    await gate.update_brief()

    assert (await review(gate))["requirement_statuses"] == _MET
    coverage = session.claims.snapshot().state.requirement_coverage["R1"]
    assert (coverage.claim_ids, coverage.expired_ids) == (("C-002",), ())


async def test_met_on_the_run_before_the_edit_is_not_accepted(tmp_path):
    gate, session, model = await _met_on_a_passing_run(tmp_path.resolve(), _TEST_ONLY)
    await record_edit(session, "test_total.py", step=3)
    await record_run(session, step=4)
    model.deltas.append(
        delta(
            claims=[claim("pytest test_total.py passed after the edit.", ["E-004"], _TEST_ONLY)],
            coverage={"R1": ["<new:0>"]},
        )
    )
    await gate.update_brief()

    # The assessment keeps citing E-002, the run made before the edit: the new Claim does not cite it.
    assert (await review(gate))["requirement_statuses"] == _LAPSED
