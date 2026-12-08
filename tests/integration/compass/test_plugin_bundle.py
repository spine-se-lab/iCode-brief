# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""The installed Compass plugin package as iCode loads it: registration, one session, the TUI command, credentials.

Compass's own behaviour is tested in its development repository; these tests cover the
plugin package and its wiring into this host. Every Compass object comes from
icode_compass_bundle, the package built from plugins/compass.
"""

import importlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from chrys.foundation.models.session_surface import SessionSurface
from chrys.foundation.tool_kinds import set_tool_kind
from chrys.foundation.util.env_templates import resolve_env_templates
from chrys.kernel import tool
from chrys.orchestration.engine.run.bindings import TurnBindings
from chrys.orchestration.session_host import ChrysSessionHost
from chrys.service.command_credentials import refresh, substitute
from chrys.service.extensions import EXTENSION_DATA_DIR_NAME
from chrys.service.llm.mock import MockChatClient, MockResponse
from chrys.service.state.store import JsonFileStateStore
from tests.app.tui.screens.test_prompt_shortcuts import _ready, _type
from tests.orchestration._session_host_helpers import (
    _make_agent_registry,
    _make_profile,
    _make_settings_and_models,
    _patch_runtime,
)
from tests.support.tui_app_harness import SessionGenerationEngine, make_chrys_app
from tests.support.waiting import ENGINE_TURN_TIMEOUT, wait_for

ENTRY = "icode_compass_bundle.extensions.compass"
SOURCE = Path(__file__).resolve().parents[3] / "plugins/compass"
TASK = "Return an empty list for empty input."


def part(module: str):
    """A module of the plugin component: adapters.* (second layer) or implementation.* (core)."""
    return importlib.import_module(f"{ENTRY}.{module}")


def installed_root() -> Path:
    return Path(importlib.import_module(ENTRY).__file__).resolve().parents[2]


def files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def test_installed_package_is_the_plugin_source():
    # A stale venv copy silently runs old plugin code; re-sync the environment when this fails.
    assert files(installed_root()) == files(SOURCE)


def test_registration_follows_the_extension_point_files():
    entry = importlib.import_module(ENTRY)
    root = installed_root()
    manifest = yaml.safe_load((root / "icode.plugin.yaml").read_text(encoding="utf-8"))
    table = manifest["x-compass-integration"]["extension_points"]
    points = {name: yaml.safe_load((root / path).read_text(encoding="utf-8")) for name, path in table.items()}
    exports = manifest["components"]["extension/compass"]["exports"]["tools"]
    tools = points["tools"]["tools"]
    assert [t.name for t in entry.extension.tools] == list(tools) == exports
    assert [(t.requires_approval, t.max_result_tokens) for t in entry.extension.tools] == [
        (spec["requires_approval"], spec["max_result_tokens"]) for spec in tools.values()
    ]
    assert [c.name for c in entry.extension.contexts] == list(points["contexts"]["contexts"])
    assert [(h.func.__module__, h.name, h.timeout) for h in entry.extension.after_tool_hooks] == [
        (f"{ENTRY}.{spec['call'].split(':')[0]}", spec["call"].rsplit(":", 1)[1], float(spec.get("timeout", 10)))
        for spec in points["hooks"]["after_tool"]
    ]
    assert set(entry.prepare.keywords) == {"model_factory", "delivery_factory", "capture_factory"}
    # Second layer beside the core.
    assert (root / "extensions/compass/adapters").is_dir() and not (
        root / "extensions/compass/implementation/adapters"
    ).exists()


@pytest.mark.asyncio
async def test_scripted_session_records_evidence_maintains_and_delivers_the_brief(tmp_path, monkeypatch):
    ModelReply = part("implementation.ports").ModelReply
    maintenance: list[str] = []

    async def maintain(self, *, system_prompt, user_prompt, response_schema, max_output_tokens, timeout_seconds):
        title = response_schema["title"]
        maintenance.append(title)
        if title == "IssueRequirementExtraction":
            payload = {"requirements": [{"id": "R1", "text": TASK}], "constraints": [], "signature_changes": []}
        else:
            payload = {key: [] for key in response_schema["required"]}
            if title == "ClaimMaintenanceDelta":
                data, _ = json.JSONDecoder().raw_decode(user_prompt.split("INPUT:\n", 1)[1])
                evidence = [row["id"] for row in data.get("evidence_delta", [])]
                if evidence:
                    payload["new_claims"] = [
                        {
                            "statement": "f returns list(items), so empty input already yields []",
                            "kind": "observation",
                            "evidence_refs": evidence[-1:],
                            "evidence_digest": "def f(items): return list(items)",
                            "verdict": "supported",
                            "assumes_external_provision": False,
                        }
                    ]
                payload["requirement_coverage"] = [
                    {"requirement_id": "R1", "covered_by": ["<new:0>"] if evidence else []}
                ]
        return ModelReply(json.dumps(payload))

    reads: list[str] = []

    @tool
    async def read_file(path: str) -> str:
        """Read synthetic source."""
        reads.append(path)
        return "def f(items): return list(items)"

    set_tool_kind(read_file, "filesystem.read")
    sent: list[list] = []

    class Recorder(MockChatClient):
        def _inner_get_response(self, *, messages, stream, options, **kwargs):
            sent.append(list(messages))
            return super()._inner_get_response(messages=messages, stream=stream, options=options, **kwargs)

    client = Recorder(
        responses=[
            MockResponse(tool_calls=[("read_file", "r1", {"path": "a.py"})]),
            MockResponse(tool_calls=[("update_compass_brief", "u1", {})]),
            MockResponse(tool_calls=[("inspect_compass_brief", "q1", {"refs": ["E-001"]})]),
            MockResponse(text="done"),
        ]
    )
    _patch_runtime(monkeypatch, [client], [read_file])
    monkeypatch.setattr(part("adapters.model").SelectedModel, "complete", maintain)
    monkeypatch.setattr(TurnBindings, "_BACKOFF_SCHEDULE", (0,))
    settings, models = _make_settings_and_models()
    profile = _make_profile()
    profile.extensions.append("compass")
    host = ChrysSessionHost(
        profile_name=profile.name,
        settings=replace(settings, max_transient_retries=1),
        agent_registry=_make_agent_registry(profile),
        model_registry=models,
        state_store=JsonFileStateStore(tmp_path / "sessions"),
        cwd=str(tmp_path),
        surface=SessionSurface.TUI,
    )
    try:
        final = await host.run_until_final(TASK, timeout=ENGINE_TURN_TIMEOUT)
        directory = host.engine.session_dir / EXTENSION_DATA_DIR_NAME / "compass"
        runtime = part("adapters.session.tool_session").command_session(directory, host.engine.session_id)
        gate = runtime.gate
        evidence = [(e.sequence, e.tool_name) for e in gate.session.evidence.snapshot()]
        delivery = gate.state()[part("implementation.gate.controller").STATE]["delivery"]
        marker = f"compass:{host.engine.session_id}:"
    finally:
        await host.shutdown()

    results = {c.call_id: str(c.result) for m in sent[-1] for c in m.contents if c.type == "function_result"}
    audit = [json.loads(line) for line in (directory / "adapter-input.jsonl").read_text().splitlines()]
    dispositions = {(r["tool"]["name"], r["disposition"]) for r in audit if r["source"] == "after_tool"}
    assert final.text == "done" and reads == ["a.py"]
    assert evidence == [(1, "read_file")]
    assert ("read_file", "repository_observation") in dispositions
    assert ("update_compass_brief", "compass_feedback_not_repository_evidence") in dispositions
    assert maintenance[:2] == ["IssueRequirementExtraction", "ClaimMaintenanceDelta"]
    assert json.loads(results["u1"])["outcome"] == "updated"
    assert "E-001" in results["q1"]
    assert delivery.get("requested_sequence") == delivery["latest"]["sequence"] == 1
    assert any(marker in str(m.additional_properties) for request in sent for m in request)


@pytest.mark.asyncio
async def test_tui_registers_and_opens_compass_status_from_the_plugin_entry(tmp_path, monkeypatch):
    command = part("adapters.ui.command")
    commands = part("adapters.ui.commands")
    status = part("adapters.ui.status")
    snapshot = commands.CompassStatus(
        goal="Current goal",
        contracts=(),
        claims=(),
        evidence=(),
        revision=0,
        active_claims=0,
        queued_observations=0,
        pending_evidence=0,
        phase="idle",
        reason="",
        error="",
        brief="",
    )
    # Only the session lookup is stubbed; registration and dispatch are this host's own code paths.
    monkeypatch.setattr(command, "command_session", lambda directory, session_id: object())
    monkeypatch.setattr(command, "status_snapshot", lambda runtime: snapshot)
    engine = SessionGenerationEngine()
    # The harness engine lacks the identity a real engine always has.
    engine.session_dir = tmp_path / "session"
    engine.session_id = "plugin-check"
    app = make_chrys_app(tmp_path / "state", engine=engine)
    async with app.run_test(size=(120, 40)) as pilot:
        main, _, sent = await _ready(pilot, monkeypatch)
        assert "compass status" in [c.name for c in main._suggestions._slash_commands]
        await _type(pilot, "/compass status")
        await pilot.press("enter")
        await wait_for(
            lambda: isinstance(app.screen, status.CompassStatusDialog) and app.screen.is_mounted,
            pilot=pilot,
            description="Compass status dialog opened",
        )
        assert not sent.texts


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="the helper requires an owner-only (0600) POSIX key file")
async def test_packaged_credential_command_reads_the_key(tmp_path):
    credentials = part("adapters.credentials")
    key = tmp_path / "key"
    key.write_text("plugin-key-marker", encoding="utf-8")
    key.chmod(0o600)
    template = credentials.key_file_template(key)
    assert "compass.adapters.icode.credentials" not in template
    handle = resolve_env_templates(template, location="test.api_key")
    await refresh([handle])
    assert substitute(handle) == "plugin-key-marker"
