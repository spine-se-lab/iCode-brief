"""Host-neutral interpretation of completed tool observations; never executes tools again."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field, replace

from .actions import (
    classify_shell,
    contains_test_attempt,
    inspect_action,
    is_test_attempt,
    is_test_command,
    pipefail_test_stage,
    printed_test_status,
    split_trailing_check,
)
from .models import EvidenceKind, evidence_excerpt

_MAX_RAW_CAPTURE_CHARS = 4000


@dataclass(frozen=True, slots=True)
class ToolObservation:
    tool_name: str
    tool_kind: str
    arguments: dict = field(default_factory=dict)
    result: str = ""
    failed: bool = False
    exit_code: int | None = None
    working_dir: str = ""
    phase: str = ""
    invocation_id: str = ""
    tool_call_id: str = ""
    action_input: str = ""
    step: int = 0
    shell_pipefail: bool = False


async def record_observation(tracker, observation: ToolObservation):
    """Record one completed tool call; an edit-then-check script is the edit, then the check."""
    args = observation.arguments
    key = next((name for name in ("cmd", "command", "script") if isinstance(args.get(name), str)), "")
    if observation.tool_kind == "shell" and key:
        errored = observation.failed or observation.exit_code not in (None, 0)
        edit, check = split_trailing_check(args[key], succeeded=not errored)
        if edit:
            # The script's status and output belong to its last line, the check.
            await _record(
                tracker,
                replace(
                    observation, arguments={**args, key: edit}, result="", failed=False, exit_code=None, action_input=""
                ),
            )
            observation = replace(observation, arguments={**args, key: check}, action_input="")
        elif (printed := printed_test_status(args[key], observation.result)) and classify_shell(args[key]) not in {
            "change",
            "environment",
        }:
            # The command printed its test runs' own status: record those runs with that status.
            observation = replace(
                observation, arguments={**args, key: printed[0]}, exit_code=printed[1], failed=False, action_input=""
            )
    return await _record(tracker, observation)


async def _record(tracker, observation: ToolObservation):
    args = observation.arguments
    tool_name, tool_kind = observation.tool_name, observation.tool_kind
    result, exit_code = observation.result, observation.exit_code
    errored = observation.failed or exit_code not in (None, 0)
    target = _target(args)
    command = _command(args) if tool_kind == "shell" else ""
    created_paths = tracker.created_paths()
    modified_paths = tracker.changed_paths()
    test_attempt = bool(command) and is_test_attempt(command)
    if test_attempt and observation.working_dir:
        # A test file written by a program (python -c, a script) never
        # reaches the tracker; git still sees it as untracked or modified.
        modified_paths |= await _git_dirty_paths(observation.working_dir)
    proven_stage = pipefail_test_stage(command) if observation.shell_pipefail and exit_code == 0 and not errored else ""
    paths = {"created_paths": created_paths, "modified_paths": modified_paths, "working_dir": observation.working_dir}
    shell_class = classify_shell(command, **paths) if tool_kind == "shell" else ""
    if proven_stage and shell_class == "other":
        shell_class = classify_shell(proven_stage, **paths)
    kind = _classify(tool_kind, shell_class, errored=errored)
    unverified_test_attempt = bool(
        command and not proven_stage and not is_test_command(command) and contains_test_attempt(command)
    )
    if unverified_test_attempt:
        # "ok" still describes the shell tool, not pytest. Do not grant repo-test
        # grounding (or infer pass/fail) from a successful pipeline's last stage.
        shell_class = "other"
        kind = "error" if errored else "test"
    facts = inspect_action(
        tool_name,
        tool_kind,
        args,
        result,
        succeeded=not errored,
        **paths,
    )
    summary = _summary(tool_name, kind, target, facts.files, shell_class=shell_class)
    if unverified_test_attempt:
        summary = f"test attempt; test success not established by command status: {target}"
    items = await tracker.record(
        kind=kind,
        outcome="error" if errored else "ok",
        tool_name=tool_name,
        tool_kind=tool_kind,
        action_class=shell_class,
        exit_code=exit_code,
        working_dir=observation.working_dir,
        phase=observation.phase,
        invocation_id=observation.invocation_id,
        tool_call_id=observation.tool_call_id,
        action_input=observation.action_input
        or (command if tool_kind == "shell" else json.dumps(args, ensure_ascii=False, default=str)),
        step=observation.step,
        target=target,
        summary=summary,
        excerpt=evidence_excerpt(result),
        files=facts.files,
        read_range=facts.read_range,
        read_full=facts.read_full,
        opaque_write=facts.opaque_write,
        creation_candidates=facts.creation_candidates,
        deleted_files=facts.deleted_files,
        raw_result=result,
    )
    return items


async def _git_dirty_paths(cwd: str) -> frozenset[str]:
    """Paths git reports as modified or untracked: everything written by any means."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            "status",
            "--porcelain",
            "--untracked-files=all",
            cwd=cwd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except OSError, TimeoutError:
        return frozenset()
    return frozenset(
        line[3:].split(" -> ")[-1].strip().strip('"')
        for line in out.decode(errors="replace").splitlines()
        if len(line) > 3
    )


def _classify(
    tool_kind: str,
    shell_class: str,
    *,
    errored: bool,
) -> EvidenceKind:
    if errored:
        return "error"
    if shell_class in {"test", "new_test", "self_script"}:
        return "test"
    if tool_kind == "filesystem.write" or shell_class == "change":
        return "change"
    return "observation"


def _target(args: dict[str, object]) -> str:
    for key in ("path", "file_path", "query", "pattern", "glob"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return _compact(value)
    return _compact(_command(args))


def _command(args: dict[str, object]) -> str:
    for key in ("cmd", "command", "script"):
        value = args.get(key)
        if isinstance(value, str):
            return value
    return ""


def _summary(
    tool_name: str,
    kind: EvidenceKind,
    target: str,
    files: tuple[str, ...],
    *,
    shell_class: str,
) -> str:
    subject = files[0] if len(files) == 1 else target
    if kind == "observation" and tool_name == "read_file" and subject:
        return f"read {subject}"
    if kind == "test":
        if shell_class == "self_script":
            return f"self-script: {target}" if target else f"self-script: {tool_name}"
        if shell_class == "new_test":
            return f"new-test: {target}" if target else f"new-test: {tool_name}"
        return f"ran tests: {target}" if target else f"{tool_name} ran tests"
    if kind == "change" and subject:
        return f"changed {subject}"
    if kind == "error":
        return f"{tool_name} failed"
    return f"{tool_name} observed"


def _compact(text: str) -> str:
    return " ".join(text[:_MAX_RAW_CAPTURE_CHARS].split())
