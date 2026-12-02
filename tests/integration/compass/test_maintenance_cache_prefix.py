"""Keep changing window data out of the cache prefix without trusting model citations."""

import json
import os
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chrys.service.profiles.models.schema import ModelProfile
from compass.adapters.icode import interactive_model
from compass.adapters.icode.interactive_model import SelectedModel
from compass.claims.maintenance import _MAINTENANCE_RESPONSE_SCHEMA, ClaimMaintenance, parse_maintenance_response
from compass.claims.models import RequirementCoverage, serialize_claims
from compass.claims.store import ClaimStore
from compass.evidence.models import EvidenceRecord
from compass.ports import ModelReply
from tests.integration.compass.test_partial_maintenance import claim, commit, pending, snapshot
from tests.integration.compass.test_requirement_comparison_limits import goal


@pytest.mark.asyncio
async def test_actual_model_messages_keep_system_and_contract_prefix_across_windows(monkeypatch):
    requests = []

    async def response(client, messages, *, stream, options):
        requests.append(messages)
        return SimpleNamespace(
            text=json.dumps({key: [] for key in _MAINTENANCE_RESPONSE_SCHEMA["required"]}),
            finish_reason="stop",
            usage_details={},
        )

    monkeypatch.setattr(interactive_model, "get_final_response", response)
    model = SelectedModel(ModelProfile(id="test", name="Test", provider="mock", model_id="mock"))
    model.client = object()
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=ClaimStore(),
        evidence_tracker=SimpleNamespace(snapshot=lambda: (), created_paths=frozenset),
        goal_tracker=SimpleNamespace(snapshot=goal),
        session_id="cache-test",
    )
    original = snapshot(claim("C-001"))
    for index in range(3):
        current = replace(
            original,
            state=replace(original.state, maintenance_rejections=({"key": f"reject-{index}"},)),
        )
        await maintenance._call_model(
            model,
            snapshot=current,
            phase=f"phase-{index}",
            evidence_delta=(EvidenceRecord(index + 2, "observation", "ok", f"check-{index}"),),
            retrieved_evidence=(EvidenceRecord(1, "observation", "ok", "previous check"),),
            agent_statements=((index, f"statement-{index}"),),
            phase_output=f"summary-{index}",
            fold_only=bool(index),
            fold_scope="test" if index == 2 else "",
            stage_end=bool(index),
            required_assessment=frozenset({"R1"}) if index else frozenset(),
            recover_pending=(f"reject-{index}",) if index else (),
        )
    assert len({messages[0].text for messages in requests}) == 1
    inputs = [json.loads(messages[1].text.removeprefix("INPUT:\n")) for messages in requests]
    assert all(data["goal"] == inputs[0]["goal"] for data in inputs)
    assert inputs[1]["allowed_evidence_refs"] == ["E-003", "E-001"]
    assert inputs[1]["required_assessment"] == ["R1"]
    assert inputs[1]["recover_pending"] == ["reject-1"]
    assert inputs[1]["pending_maintenance_operations"] == [{"key": "reject-1"}]
    assert "FOLD ONLY" in inputs[1]["maintenance_instructions"]
    assert "PHASE FOLD" in inputs[2]["maintenance_instructions"]
    assert "Assess each current R/K exactly once" in inputs[1]["maintenance_instructions"]
    assert "Dedicated bounded recovery" in inputs[1]["maintenance_instructions"]
    assert "Review all goal requirements" in inputs[1]["maintenance_instructions"]
    prefix = os.path.commonprefix([request[1].text for request in requests[:2]])  # noqa: RUF071 — prompts, not paths
    assert prefix.endswith('"phase": "phase-')
    assert '"current_claims"' in prefix and '"current_requirement_coverage"' in prefix
    schema = json.loads(requests[0][0].text.split("matching this schema:\n")[1])
    assert schema == _MAINTENANCE_RESPONSE_SCHEMA


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["new_claims", "augment", "deactivate"])
@pytest.mark.parametrize("ref", ["E-001", "E-999"])
async def test_old_unsupplied_and_unknown_refs_stay_rejected_with_static_schema(operation, ref):
    # E-001 exists in history but is NOT supplied to this call. E-999 never existed.
    records = {f"E-{i:03d}": EvidenceRecord(i, "observation", "ok", "read", action_class="read") for i in (1, 2)}
    store = ClaimStore(evidence_lookup=records.get)
    await store.restore(serialize_claims(snapshot(claim("C-001"))))
    payload = {key: [] for key in _MAINTENANCE_RESPONSE_SCHEMA["required"]}
    good = {"statement": "Current behavior observed", "kind": "observation", "evidence_refs": ["E-002"]}
    payload["new_claims"] = [good]
    if operation == "new_claims":
        payload[operation].append({**good, "statement": "Invalid citation", "evidence_refs": [ref]})
    elif operation == "augment":
        payload[operation] = [{"id": "C-001", "evidence_refs": [ref], "evidence_digest": "invalid"}]
    else:
        payload[operation] = [
            {"id": "C-001", "evidence_refs": [ref], "reason_kind": "state_changed", "superseded_by": "<new:0>"}
        ]
    result = await commit(store, parse_maintenance_response(json.dumps(payload)))
    assert len(result.new_ids) == 1
    assert "C-001" in result.snapshot.state.active_ids
    assert store.get("C-001").evidence_refs == ("E-001",)
    assert len(pending(store)) == 1
    assert "outside this maintenance window" in pending(store)[0]["reason"]


@pytest.mark.asyncio
async def test_retrieved_citation_is_allowed_and_missing_assessment_still_flagged():
    store = ClaimStore()
    payload = {key: [] for key in _MAINTENANCE_RESPONSE_SCHEMA["required"]}
    payload["new_claims"] = [{"statement": "Retrieved observation", "kind": "observation", "evidence_refs": ["E-001"]}]
    result = await commit(
        store,
        parse_maintenance_response(json.dumps(payload)),
        retrieved_evidence_ids=frozenset({"E-001"}),
        requirement_ids=frozenset({"R1"}),
        required_assessment=frozenset({"R1"}),
    )
    assert len(result.new_ids) == 1
    assert store.get(result.new_ids[0]).evidence_refs == ("E-001",)
    assert len(pending(store)) == 1
    assert "missing current requirement assessment" in pending(store)[0]["reason"]
    assert not result.snapshot.state.last_maintenance_ok


@pytest.mark.asyncio
async def test_comparison_schema_stays_fixed_when_pair_count_changes():
    model = SimpleNamespace(complete=AsyncMock(return_value=ModelReply('{"checks": []}')))
    for count in (1, 2):
        store = ClaimStore()
        claims = tuple(replace(claim(f"C-{i:03d}"), kind="stated") for i in range(1, count + 1))
        state = snapshot(*claims)
        state = replace(
            state,
            state=replace(state.state, requirement_coverage={"R1": RequirementCoverage(tuple(c.id for c in claims))}),
        )
        await store.restore(serialize_claims(state))
        maintenance = ClaimMaintenance(
            event_bus=SimpleNamespace(publish=AsyncMock()),
            store=store,
            evidence_tracker=SimpleNamespace(snapshot=lambda: (), created_paths=frozenset),
            goal_tracker=SimpleNamespace(snapshot=goal),
            session_id="cache-comparison",
        )
        await maintenance._check_requirements(
            model,
            [c.id for c in claims],
            phase="test",
            evidence_delta=(),
            end_sequence=2,
            end_step=2,
            brief_renderer=lambda _: "Brief",
            append_brief=False,
            repo_path="",
        )
    calls = [call.kwargs for call in model.complete.await_args_list]
    assert len(calls) == 2
    assert calls[0]["system_prompt"] == calls[1]["system_prompt"]
    assert calls[0]["response_schema"] == calls[1]["response_schema"]
    assert [json.loads(call["user_prompt"].removeprefix("INPUT:\n"))["max_checks"] for call in calls] == [1, 2]
