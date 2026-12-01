"""Concise presentation preserves inspectability and the underlying ledger."""

import pytest

from compass.briefing.render import render_active_brief
from tests.integration.compass.test_section_legends import fixture


@pytest.mark.parametrize("budget", [None, 15000, 5000])
def test_explanations_are_not_repeated_and_claim_evidence_stays_available(budget):
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, (), brief_budget_chars=budget)
    assert "literal contract tokens compared verbatim" not in body
    assert "until a test exercises it" not in body
    assert "Re-check each before finishing" not in body
    assert body.count('inspect_compass_brief(["claims"])') == 1
    assert body.count("grounding describes a Claim's recorded basis") == 1
    assert "Claims are recorded assertions, not guarantees" not in body
    assert 'inspect_compass_brief(["C-001"])' in body
    assert 'inspect_compass_brief(["E-001"])' in body
    assert body.index("grounding describes a Claim's recorded basis") < body.index("- C-")
    assert len(snapshot.claims) == 6
    if budget:
        assert len(body) <= budget


def test_conciseness_does_not_rewrite_or_drop_historical_statements():
    snapshot, goal = fixture()
    body = render_active_brief(snapshot, goal, ())
    for claim in snapshot.claims:
        assert claim.id in body
        assert claim.statement in body
