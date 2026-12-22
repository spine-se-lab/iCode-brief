# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""A verdict may cite a test by the title its source defines instead of the runner's full spelling."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import pytest
from brief_testing import ScriptedModel, claim, delta, open_gate, set_requirements, verdict
from plugins.brief.scripts.brief.implementation.session import _defined_title

_VITEST = " ✓ src/total.test.ts > totals > adds numbers 60ms\n ✓ src/total.test.ts > totals > keeps zero 2ms\n"
_PYTEST = "tests/test_total.py::TestTotal::test_sum[a::b] PASSED\ntests/test_total.py::test_empty PASSED\n"


@pytest.mark.parametrize(
    ("reported", "title"),
    [
        ("tests/test_total.py::TestTotal::test_sum[a::b]", "test_sum"),
        ("totals > adds numbers 60ms", "adds numbers"),
        ("TestSum/empty_input", "TestSum"),
        ("maps Foo::bar to baz", "maps Foo::bar to baz"),
        ("adds numbers", "adds numbers"),
    ],
)
def test_defined_title_drops_what_the_runner_adds(reported, title):
    assert _defined_title(reported) == title


@pytest.mark.parametrize(
    ("output", "cited", "status"),
    [
        (_VITEST, "adds numbers", "met"),
        (_VITEST, "totals > adds numbers", "met"),
        (_PYTEST, "test_sum", "met"),
        (_VITEST, "subtracts numbers", "partial"),
    ],
    ids=["title", "without-time", "pytest-function", "no-such-test"],
)
async def test_run_shared_by_requirements_settles_the_one_whose_test_is_cited(tmp_path, output, cited, status):
    model = ScriptedModel(
        [delta(claims=[claim("Totals pass.", ["E-001"], [])], coverage={"R1": ["<new:0>"], "R2": ["<new:0>"]})],
        [verdict("R1", "met", ["E-001"]) | {"test_names": [cited]}, verdict("R2", "partial", ["E-001"], check="x")],
    )
    gate, session = await open_gate(tmp_path.resolve(), model)
    await set_requirements(session, "Adds numbers.", "Keeps zero.")
    await session.evidence.record(
        kind="test",
        outcome="ok",
        tool_name="bash",
        tool_kind="shell",
        action_class="test",
        exit_code=0,
        step=1,
        target="npm test",
        summary="passed",
        excerpt=output,
        raw_result=output,
    )
    await gate.automatic_brief()
    await session.assess_requirements()

    assert session.claims.snapshot().state.requirement_status["R1"].status == status
