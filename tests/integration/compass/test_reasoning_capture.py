"""Readable R5 reasoning reaches maintenance as statements, never as tool Evidence."""

import json

import pytest

from chrys.extensions import ToolError
from chrys.foundation.models.session_surface import SessionSurface
from chrys.kernel import Content, Message
from chrys.service.llm.mock import MockResponse
from compass.adapters.icode.information import _statement
from compass.conversation.statements import StatementBuffer
from tests.integration.compass.support import ROOT_TASK, host_for, read, update
from tests.integration.compass.test_adapter_information import attached as attached
from tests.integration.compass.test_adapter_information import origin_for, records
from tests.integration.compass.test_tool_interface import runtime_for


@pytest.mark.parametrize(
    "text,protected,expected",
    [
        ("assumption", None, "answer\n[reasoning]\nassumption"),
        (None, '"assumption"', "answer\n[reasoning]\nassumption"),
        (None, '[{"text":"first"},{"text":" second"},{"data":"opaque"}]', "answer\n[reasoning]\nfirst second"),
        ("assumption", '"duplicate"', "answer\n[reasoning]\nassumption"),
        (None, "opaque-encrypted-payload", "answer"),
        (None, '{"encrypted_content":"opaque"}', "answer"),
        (None, "null", "answer"),
        ("  ", None, "answer"),
    ],
)
def test_r5_readable_field_and_opaque_boundaries(text, protected, expected):
    message = Message(
        "assistant", [Content.from_text("answer"), Content.from_text_reasoning(text=text, protected_data=protected)]
    )
    assert _statement(message) == expected


def test_r5_mirrored_fields_are_not_duplicated():
    message = Message(
        "assistant",
        [
            Content.from_text_reasoning(protected_data="opaque"),
            Content.from_text_reasoning(text="assumption"),
            Content.from_text_reasoning(protected_data='"assumption"'),
        ],
    )
    assert _statement(message) == "[reasoning]\nassumption"


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [SessionSurface.TUI, SessionSurface.CLI])
@pytest.mark.parametrize("stream", [False, True])
async def test_reasoning_reaches_actual_maintenance_on_both_surfaces(tmp_path, monkeypatch, surface, stream):
    first = read()
    first.reasoning_text = "I assume empty input is safe; this needs a check."
    host, _, probe, _, _ = await host_for(
        tmp_path,
        monkeypatch,
        [update(), first, MockResponse(text="finished", reasoning_text="The result may still miss an edge case.")],
        surface=surface,
        stream=stream,
    )
    try:
        assert (await host.run_until_final(ROOT_TASK, timeout=10)).text == "finished"
        runtime = runtime_for(host)
        inputs = [json.JSONDecoder().raw_decode(p.split("INPUT:\n", 1)[1])[0] for p in probe.prompts if "INPUT:\n" in p]
        statements = [s["text"] for data in inputs for s in data.get("agent_statements", [])]
        assert any("[reasoning]\n" + first.reasoning_text in s for s in statements)
        assert any(s == "finished\n[reasoning]\nThe result may still miss an edge case." for s in statements)
        evidence = runtime.gate.session.evidence.snapshot()
        assert len(evidence) == 1  # only the real read, never the reasoning
        assert "edge case" not in evidence[0].excerpt
        assert not runtime.gate.session.claims.snapshot().claims  # collection alone creates no supported Claim
        assert any("[reasoning]" in r.get("text", "") for r in records(runtime) if r["source"] == "assistant_reply")
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_reasoning_only_deduplicates_and_survives_budgeted_checkpoint(attached):
    runtime, _ = attached
    thought = "first\n" + "a" * 45000 + "\nlast"
    message = Message("assistant", [Content.from_text_reasoning(text=thought)], message_id="reasoning-only")
    origin = origin_for(runtime)
    before = len(runtime.gate.session.evidence.snapshot())
    await runtime.information.assistant_messages([message], origin)
    await runtime.information.assistant_messages([message], origin)
    rows = [r for r in records(runtime) if r.get("message_id") == "reasoning-only"]
    assert len(rows) == 1 and rows[0]["text"] == "[reasoning]\n" + thought
    restored = StatementBuffer(runtime.gate.session.statements.serialize())
    chunks = []
    while batch := restored.batch():
        chunks.extend(s["text"] for s in batch if s["message_id"].endswith(":reasoning-only"))
        restored.acknowledge(batch)
    assert "".join(chunks) == "[reasoning]\n" + thought
    assert len(runtime.gate.session.evidence.snapshot()) == before
    await runtime.information.assistant_messages([Message("user", message.contents)], origin)
    with pytest.raises(ToolError, match="current main session"):
        await runtime.information.assistant_messages([message], origin_for(runtime, kind="sub_agent"))
    assert len([r for r in records(runtime) if r.get("message_id") == "reasoning-only"]) == 1
