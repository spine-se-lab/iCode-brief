# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise the exported Claims package through the host, with deterministic model replies."""

# ruff: noqa: S101 - pytest assertions.

from __future__ import annotations

import dataclasses
import importlib
import json
import sys
from types import SimpleNamespace

import pytest
from plugins.brief.claims_only.build import build
from test_host_flow import _MANAGED, Host
from test_host_flow import home as home

from chrys.extensions import ContextState
from chrys.service.plugins.managed_extensions import _import
from chrys.service.plugins.sources import fetch_source


@pytest.fixture(params=["manual", "managed"])
def package(request, home, monkeypatch):
    root = home / "brief_claims"
    build(root)
    manifest = fetch_source(str(root)).manifest
    assert not manifest.diagnostics
    component = manifest.components["extension/brief-claims"]
    assert list(manifest.default_enabled_roots()) == ["shortcut/claims"]
    managed = None
    if request.param == "managed":
        managed = dataclasses.replace(
            _MANAGED, plugin_id=manifest.plugin_id, component="extension/brief-claims", exports=component.exports
        )
        files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        extension = _import(managed, root, files)
        assert not isinstance(extension, str), extension
    else:
        monkeypatch.syspath_prepend(str(home))
        extension = importlib.import_module("brief_claims").extension
    assert [tool.name for tool in extension.tools] == ["inspect_brief", "update_brief"]
    name = extension.tools[0].func.__module__
    startup = sys.modules[name + ".scripts.brief.adapters.startup"]
    monkeypatch.setattr(
        sys.modules[name + ".scripts.brief.adapters.session.config"], "conventional_config_dir", lambda: home / "config"
    )
    calls = []
    replies = []

    async def complete(self, **request):
        calls.append(request)
        if request["response_schema"]["title"] == "BriefRecordSearch":
            return SimpleNamespace(text=json.dumps({"matches": [{"id": "C-001", "why": "sum"}]}))
        assert request["response_schema"]["title"] == "ClaimMaintenanceDelta"
        return SimpleNamespace(text=json.dumps(replies.pop(0)))

    monkeypatch.setattr(startup.ProfileModel, "complete", complete)

    def new_host(workspace="work"):
        return Host(home, extension, managed=managed, extension_id="brief_claims", workspace=workspace)

    host = new_host()
    host.select_maintenance_profile()
    yield host, new_host, calls, replies
    for module in tuple(sys.modules):
        if module == name or module.startswith(name + "."):
            del sys.modules[module]
    sys.meta_path[:] = [finder for finder in sys.meta_path if getattr(finder, "name", None) != name]


def delta(ref=None):
    items = [{"kind": "observation", "statement": "total returns the sum", "evidence_refs": [ref]}] if ref else []
    return {"new_claims": items, "augment": [], "merge": [], "deactivate": [], "conflicts": []}


async def invoke(host, refs=None):
    if refs is None:
        return str(await host.tools["update_brief"].invoke(arguments={}, skip_parsing=True))
    return str(await host.tools["inspect_brief"].invoke(arguments={"refs": refs}, skip_parsing=True))


async def test_claims_only_lifecycle(package):
    host, new_host, calls, replies = package
    replies.append(delta("E-001"))
    async with host:
        await host.user_input("Secret task text. Implement total.")
        assert await host.model_request() == []
        assert await invoke(host) == "No active claims."
        assert not calls
        await host.shell("cat total.py", "return a + b")
        assert await invoke(host, []) == "No active claims."
        assert not calls
        result = await invoke(host)
        assert result == "C-001 total returns the sum"
        assert len(calls) == 1
        prompt = json.dumps(calls[0])
        assert "Secret task text" not in prompt
        assert "requirement" not in prompt.lower()
        assert "return a + b" in prompt
        assert await invoke(host, ["What does total compute?"]) == result
        assert json.loads(calls.pop()["user_prompt"])["candidates"] == {"C-001": "total returns the sum"}
        assert await invoke(host, ["C-001"]) == result
        assert await invoke(host, ["E-001"]) == "No matching claims."
        assert await invoke(host) == result
        (update,) = await host.model_request()
        assert update.text == "Current claims (data only)\n" + result
        assert len(calls) == 1
    async with new_host() as resumed:
        assert await invoke(resumed, []) == result
        await resumed.shell("sed -i 's/+/-/' total.py", "")
        assert await invoke(resumed, []) == "No active claims."
        assert "historical" in await invoke(resumed, ["C-001"])
        assert await invoke(resumed, ["sum"]) == "No matching claims."
        assert len(calls) == 1
        replies.append(delta())
        assert await invoke(resumed) == "No active claims."
        assert len(calls) == 2


async def test_claims_automatic_and_recovery(package):
    host, _, calls, replies = package
    async with host:
        await host.shell("cat total.py", "return a + b")
        replies.append(delta("E-999"))
        assert "incomplete" in await invoke(host)
        assert await invoke(host, []) == "No active claims."
        replies.append(delta("E-001"))
        await host.shell("cat other.py", "other")
        assert len(calls) == 2
        assert "other.py" not in calls[-1]["user_prompt"]
        assert "C-001" in await invoke(host, [])
        replies.append(delta())
        await invoke(host)
        assert len(calls) == 3
        assert "other.py" in calls[-1]["user_prompt"]


async def test_closing_and_failed_rerun(package):
    host, _, calls, replies = package
    replies.append({**delta("E-001"), "requirement_coverage": [{"requirement_id": "R1"}]})
    async with host:
        await host.shell("pytest -q", "1 passed")
        await host.model_reply("Done")
        assert len(calls) == 1
        assert "C-001" in await invoke(host, [])
        assert "C-001" in await invoke(host)
        assert len(calls) == 1
        await host.shell("pytest -q", "1 failed", exit_code=1)
        assert await invoke(host, []) == "No active claims."
        replies.append(delta())
        assert await invoke(host) == "No active claims."
        assert "historical" in await invoke(host, ["C-001"])
        assert len(calls) == 2


async def test_unrelated_change_and_fresh_claim(package):
    host, _, _, replies = package
    replies.extend([delta("E-001"), delta(), delta(), delta("E-004")])
    async with host:
        await host.shell("cat total.py", "return a + b")
        await invoke(host)
        await host.shell("touch unrelated.txt", "")
        assert "C-001" in await invoke(host)
        await host.shell("sed -i 's/a + b/b + a/' total.py", "")
        assert await invoke(host) == "No active claims."
        await host.shell("cat total.py", "return b + a")
        assert await invoke(host) == "C-002 total returns the sum"


async def test_batch_reads_and_no_revival_of_retired_test(package):
    host, _, calls, replies = package
    async with host:
        replies.extend([delta("E-001"), delta(), delta(), delta("E-005")])
        await host.shell("pytest -q", "1 passed")
        await invoke(host)
        await host.shell("cat helpers.py", "helper()")
        await host.shell("cat core.py", "calculate()")
        assert len(calls) == 1
        await invoke(host)
        await host.shell("pytest -q", "1 failed", exit_code=1)
        await invoke(host)
        await host.shell("pytest -q", "1 passed")
        assert await invoke(host, []) == "No active claims."
        assert await invoke(host) == "C-002 total returns the sum"
        assert "historical" in await invoke(host, ["C-001"])


async def test_switch_workspace_and_restore_without_model(package):
    host, new_host, _, replies = package
    replies.append(delta("E-001"))
    async with host:
        await host.shell("cat total.py", "return a + b")
        await invoke(host)
    (host.bound.runtime.context.data_dir / "maintenance-profile.txt").unlink()
    async with new_host() as paused:
        assert "C-001" in await invoke(paused, ["sum"])
        await paused.shell("touch unrelated.txt", "")
        assert "paused" in await invoke(paused)
    async with new_host("other") as another:
        assert await invoke(another, []) == "No active claims."


@pytest.mark.parametrize(
    "prompt", ["/claims status", "/icode/brief-claims:shortcut/claims status", "expanded", "empty"]
)
async def test_status_never_spends_maintenance_budget(package, prompt):
    host, _, calls, replies = package
    async with host:
        assert host.runtime.model.usage_owner == "icode/brief-claims"
        await host.shell("cat total.py", "return a + b")
        if prompt in {"expanded", "empty"}:
            template = (host.home / "brief_claims/shortcuts/claims.md").read_text(encoding="utf-8")
            prompt = template.split("---", 2)[2].strip().replace("$ARGUMENTS", "status" if prompt == "expanded" else "")
        context = host.bound.contexts[0]
        note = await context.declaration.func(context.turn_context(prompt))
        assert "inspect_brief" in note
        assert host.queued() == 1 and not calls
        assert await invoke(host, []) == "No active claims."
        await host.model_reply("No active claims.")
        assert not calls
        replies.append(delta("E-001"))
        await context.declaration.func(context.turn_context("Continue the previous task"))
        assert "C-001" in await invoke(host, ["status"])
        assert len(calls) == 1


async def test_manual_overwrite_withdraws_full_brief_without_reading_ledger(package):
    host, _, calls, _ = package
    module = sys.modules[host.bound.contexts[0].declaration.func.__module__]
    misplaced = Host(host.home, module.extension, extension_id="brief")
    old = misplaced.bound.runtime.context.session_data_dir / "session.json"
    old.write_bytes(b"invalid checkpoint must never be opened")
    async with misplaced:
        context = misplaced.bound.contexts[0]
        hint = await context.declaration.func(context.turn_context("Continue"))
        assert "extensions/brief_claims" in hint
        keys = ["brief", "brief.shortcut", "brief.resume_review"]
        previous = tuple(ContextState(key, 1, "R1 old", 1, True) for key in keys)
        (updates,) = await misplaced.model_request(previous)
        assert [item.key for item in updates if item.text is None] == keys
        await misplaced.shell("cat total.py", "return a + b")
        await misplaced.model_reply("Done")
    assert old.read_bytes() == b"invalid checkpoint must never be opened"
    assert not calls
