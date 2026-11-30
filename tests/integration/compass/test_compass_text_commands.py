"""Compass's multiword UI entry must coexist with its Markdown root command."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from chrys.app.tui.widgets.chrome.commands import SlashCommandDef
from chrys.foundation.i18n import msg
from chrys.service.prompt_shortcuts import PromptShortcut
from compass.adapters.icode.tui.command import command_definitions
from tests.app.tui.screens.test_prompt_shortcuts import _global_shortcut, _ready, _type
from tests.support.tui_app_harness import SessionGenerationEngine, make_chrys_app
from tests.support.tui_helpers import make_suggestion_handler, make_suggestion_screen
from tests.support.waiting import wait_for


@pytest.mark.parametrize(
    "argument",
    [
        "check",
        "check goal",
        "check claims",
        "check requirement R1",
        "update goal 只补测试",
        "update brief",
        "ui",
        "statusx",
    ],
)
def test_text_commands_are_not_intercepted(argument):
    screen = make_suggestion_screen()
    handler = make_suggestion_handler(screen)
    actions = []
    handler._slash_commands = list(command_definitions(actions.append))
    shortcut = PromptShortcut(name="compass", template="Manage: $ARGUMENTS", path="/compass.md")
    handler._prompt_shortcuts = [shortcut]
    handler._prompt_shortcuts_folders = handler._prompt_shortcut_folders()
    typed = handler.resolve_typed_name("/compass " + argument)
    assert (typed.kind, typed.arguments) == ("shortcut", argument)
    assert not handler.dispatch_slash_command("/compass " + argument)
    assert not actions
    assert handler.resolve_typed_name("/compass status").kind == "command"
    assert handler._exact_command_value("compass status") == "compass status"
    assert handler.dispatch_slash_command("/compass\tstatus")
    assert actions == ["status"]


def test_longest_registered_name_wins_and_arguments_are_preserved():
    handler = make_suggestion_handler(make_suggestion_screen())
    actions = []
    label = msg("test.command", fallback="test").bind()
    handler._slash_commands = [
        SlashCommandDef("demo", label, action=lambda arg: actions.append(("root", arg))),
        SlashCommandDef("demo ui", label, action=lambda arg: actions.append(("child", arg)), aliases=["view dialog"]),
    ]
    assert handler.dispatch_slash_command("/demo ui a  b")
    assert handler.dispatch_slash_command("/view dialog a  b")
    assert handler.dispatch_slash_command("/demo uix")
    assert actions == [("child", "a  b"), ("child", "a  b"), ("root", "uix")]


async def test_real_app_opens_status_and_expands_check_in_chat(tmp_path, monkeypatch):
    from compass.adapters.icode.commands import CompassStatus
    from compass.adapters.icode.tui import command
    from compass.adapters.icode.tui.status import CompassStatusDialog

    _global_shortcut("compass", "Manage Compass: $ARGUMENTS")
    snapshot = CompassStatus(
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
    monkeypatch.setattr(command, "command_session", lambda directory, session_id: object())
    monkeypatch.setattr(command, "status_snapshot", lambda runtime: snapshot)
    engine = SimpleNamespace(session_id="test", session_dir=None, is_running=False)
    app = make_chrys_app(tmp_path / "state", engine=SessionGenerationEngine())
    async with app.run_test(size=(120, 40)) as pilot:
        main, chat, sent = await _ready(pilot, monkeypatch)
        main._suggestions._slash_commands = list(
            command_definitions(lambda arg: command.dispatch(app, arg, engine=engine, session_id="test", busy=False))
        )
        await _type(pilot, "/compass status")
        await pilot.press("enter")
        await wait_for(
            lambda: isinstance(app.screen, CompassStatusDialog) and app.screen.is_mounted,
            pilot=pilot,
            description="Compass UI opened",
        )
        assert not sent.texts
        await pilot.press("escape")
        await wait_for(lambda: app.screen is main, pilot=pilot, description="Compass UI closed")
        chat.load_text("")
        chat.focus()
        await _type(pilot, "/compass check")
        await pilot.press("enter")
        await wait_for(lambda: chat.text == "Manage Compass: check", pilot=pilot, description="text shortcut expanded")
        assert not sent.texts
        assert app.screen is main
        await pilot.press("enter")
        await wait_for(
            lambda: sent.texts == ["Manage Compass: check"], pilot=pilot, description="check request submitted"
        )


@pytest.mark.parametrize(
    "argument",
    [
        "",
        "check",
        "check claims",
        "check claim",
        "check requirement R1",
        "check constraint K1",
        "check R1 C-001 E-001",
        "check goal",
        "update",
        "update brief",
    ],
)
def test_management_prompt_does_not_become_a_requirement(argument):
    from compass.adapters.icode.text_commands import _template_prefix, task_input

    assert task_input(_template_prefix() + argument) is None


def test_task_change_is_extracted_without_losing_original_audit(tmp_path):
    import json

    from chrys.foundation.models.invocations import InvocationOrigin
    from compass.adapters.icode.information import InformationInput
    from compass.adapters.icode.text_commands import _template_prefix, task_input

    captured, audit = [], []
    gate = SimpleNamespace(
        directory=tmp_path,
        closed=False,
        session_id="test",
        capture_user_input=lambda identity, text: captured.append((identity, text)),
    )
    artifacts = SimpleNamespace(append_text=lambda path, text: audit.append(json.loads(text)))
    profile = SimpleNamespace(id="test", provider="test", model_id="test")
    source = InformationInput(gate, artifacts, profile)
    delta = "只补测试，不要修改 pagination.py。\n原来通过的测试不许失败。"  # noqa: RUF001
    original = _template_prefix() + "update goal " + delta
    source.user_input(original, InvocationOrigin("turn", "test", "t1", None))
    source.user_input(_template_prefix() + "status", InvocationOrigin("turn", "test", "t2", None))
    assert captured == [("t1", delta)]
    assert [item["prompt"] for item in audit] == [original, _template_prefix() + "status"]
    assert task_input("修复 update_compass_brief 的错误。") == "修复 update_compass_brief 的错误。"
    unknown = _template_prefix() + "status 然后修改返回类型"
    assert task_input(unknown) == unknown
    assert task_input(original.replace("这是 Compass", "请处理 Compass", 1)) != delta


def test_status_with_extra_arguments_does_not_silently_open_popup():
    actions = []
    (entry,) = command_definitions(actions.append)
    assert entry.name == "compass status"
    entry.action("unexpected")
    assert actions == ["invalid-status-argument"]


@pytest.mark.parametrize(
    "argument", ["check claims", "check R1 C-001 E-001", "update brief", 'update goal 保留 "原文"\n不要修改实现']
)
def test_single_shipped_template_preserves_full_arguments(argument):
    from chrys.service.prompt_shortcuts.template import expand_template
    from compass.adapters.icode.text_commands import _template_prefix, task_input

    prefix = _template_prefix()
    expanded = expand_template(prefix + "$ARGUMENTS", argument, default_hint=lambda _: "operation")
    assert expanded.text == prefix + argument
    assert not expanded.fields
    assert "## check" in expanded.text and "## update" in expanded.text
    assert task_input(expanded.text) == (argument.split(None, 2)[2] if argument.startswith("update goal ") else None)


def test_query_with_added_task_scope_is_not_silently_discarded():
    from compass.adapters.icode.text_commands import _template_prefix, task_input

    value = _template_prefix() + "check R1 然后不要修改实现"
    assert task_input(value) == value
