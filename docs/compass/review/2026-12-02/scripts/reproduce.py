# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Reproduce tool-delivery defects and controls through the native offline host."""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
ORIGINAL_WEB_RESULT = "Important original web result"
HOOK_NOTE = "ordinary hook note"


def delivery_state(host):
    from tests.integration.compass.test_tool_interface import runtime_for

    from compass.gate.controller import STATE

    return copy.deepcopy(runtime_for(host).gate.state().get(STATE, {}).get("delivery", {}))


def tool_results(messages):
    return [
        {"call_id": content.call_id, "text": str(content.result)}
        for message in messages
        for content in message.contents
        if content.type == "function_result"
    ]


def request_data(client):
    return [
        {
            "request_number": index + 1,
            "tool_results": tool_results(messages),
            "standalone_briefs": [
                content.text
                for message in messages
                for content in message.contents
                if content.type == "text" and (content.text or "").startswith("[Compass Brief ")
            ],
            "delivery_state_at_request": client.ledgers[index],
        }
        for index, (messages, _) in enumerate(client.call_history)
    ]


async def run_case(path, patch, *, suffix=None, mode="tool"):
    from tests.integration.compass.support import ROOT_TASK, host_for, read, update
    from tests.integration.compass.test_delivery_modes import configure
    from tests.support.tool_packs import install_tools

    from chrys.foundation.tool_kinds import set_tool_kind
    from chrys.kernel import tool
    from chrys.service.hooks.schema import HookDecision, HooksFile
    from chrys.service.llm.mock import MockResponse
    from compass.adapters.icode.interactive_model import SelectedModel

    configure(path, patch, mode)
    patch.setattr("chrys.service.hooks.loader.load_hooks_dir", lambda _: HooksFile())
    contention = suffix is None
    responses = (
        [
            MockResponse(
                tool_calls=[
                    ("update_compass_requirements", "u1", {}),
                    ("web_fetch", "w1", {"url": "https://example.com"}),
                ]
            ),
            MockResponse(text="done"),
        ]
        if contention
        else [update(), read(), MockResponse(text="done")]
    )
    host, client, probe, _, _ = await host_for(path, patch, responses)
    client.inspect = lambda: delivery_state(host)
    maintenance_calls = []
    started = asyncio.Event()

    async def maintain(self, *, system_prompt, user_prompt, response_schema, max_output_tokens, timeout_seconds):
        started.set()
        if contention:
            await asyncio.sleep(11)
        reply = await probe.complete(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_schema=response_schema,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
        )
        maintenance_calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "response_schema": response_schema,
                "max_output_tokens": max_output_tokens,
                "timeout_seconds": timeout_seconds,
                "response_text": reply.text,
                "simulated_latency_seconds": 11 if contention else 0,
            }
        )
        return reply

    patch.setattr(SelectedModel, "complete", maintain)
    if contention:

        @tool
        async def web_fetch(url: str) -> str:
            """Return synthetic page text; no network request is made."""
            await started.wait()
            return ORIGINAL_WEB_RESULT

        set_tool_kind(web_fetch, "web_fetch")
        install_tools(patch, [web_fetch])
    else:

        async def after(
            *,
            manager,
            session_id,
            profile_name,
            tool_name,
            kind,
            call_id,
            args,
            result_text,
            duration_ms,
            errored,
            failed,
            approval_rejected,
            rejection_source,
            workspace_cwd,
            hook_confirmation="",
            target_operation_id=None,
            origin=None,
        ):
            return HookDecision(extra_context=[HOOK_NOTE] if suffix else [])

        patch.setattr("chrys.service.agent_middleware.events.tool_events.fire_after_tool_hooks", after)

    start = time.monotonic()
    try:
        await host.run_until_final(ROOT_TASK, timeout=40)
        requests = request_data(client)
        final_state = delivery_state(host)
        history = host.engine.current.require_loaded().bindings.backend.history_state
        output = {
            "input": {
                "user_prompt": ROOT_TASK,
                "delivery_mode": mode,
                "main_model_steps": (
                    [["update_compass_requirements", "web_fetch"], "done"]
                    if contention
                    else ["update_compass_requirements", "read_file", "done"]
                ),
                "tool_arguments": {"web_fetch": {"url": "https://example.com"}}
                if contention
                else {"read_file": {"path": "a.py"}},
                "original_tool_result": ORIGINAL_WEB_RESULT if contention else "def f(items): return list(items)",
                "hook_extra_context": [HOOK_NOTE] if suffix else [],
            },
            "elapsed_seconds": round(time.monotonic() - start, 3),
            "maintenance_calls": maintenance_calls,
            "requests": requests,
            "persisted_history_tool_results": tool_results(history["messages"]),
            "delivery_state_after_run": final_state,
        }
        if contention:
            web_result = next(row["text"] for row in requests[-1]["tool_results"] if row["call_id"] == "w1")
            output["actual"] = {
                "web_result_in_request": web_result,
                "original_result_preserved": ORIGINAL_WEB_RESULT in web_result,
                "delivery_hook_timed_out": "deliver_after_execution failed (it took longer than 10 seconds)"
                in web_result,
            }
            output["expected"] = (
                "Original successful web result remains visible even while Compass maintenance holds its lock."
            )
            output["defect_reproduced"] = not output["actual"]["original_result_preserved"]
        else:
            first_brief = requests[1]["delivery_state_at_request"]["latest"]["text"]
            copies = [sum(row["text"].count(first_brief) for row in req["tool_results"]) for req in requests]
            output["actual"] = {
                "first_brief_text": first_brief,
                "complete_brief_copies_per_request": copies,
                "requested_sequence_after_run": final_state.get("requested_sequence", 0),
                "complete_brief_copies_in_history": sum(
                    row["text"].count(first_brief) for row in output["persisted_history_tool_results"]
                ),
            }
            output["expected"] = (
                "Complete sequence-1 Brief is acknowledged and retained once, including when hook context follows it."
            )
            output["defect_reproduced"] = copies[-1] > 1 and final_state.get("requested_sequence", 0) == 0
        return output
    finally:
        await host.shutdown()


async def run():
    from pytest import MonkeyPatch

    cases = {}
    scenarios = [
        ("suffix_tool", {"suffix": True}),
        ("suffix_control_no_extra_context", {"suffix": False}),
        ("lock_tool", {"mode": "tool"}),
        ("lock_control_injection", {"mode": "injection"}),
    ]
    for name, options in scenarios:
        with tempfile.TemporaryDirectory(prefix="compass-review-") as directory, MonkeyPatch.context() as patch:
            cases[name] = await run_case(Path(directory).resolve(), patch, **options)
        sys.stderr.write(f"{name}: defect_reproduced={cases[name]['defect_reproduced']}\n")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from chrys.foundation.platform.process import windows_hidden_subprocess_kwargs

    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is required to record the reviewed commit")
    commit = subprocess.run(  # noqa: S603 — resolved git executable with fixed read-only arguments.
        [git, "rev-parse", "HEAD"],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        **windows_hidden_subprocess_kwargs(),
    ).stdout.strip()
    cases = asyncio.run(run())
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "python": platform.python_version(),
        "cases": cases,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    reproduced = all(cases[key]["defect_reproduced"] for key in ("suffix_tool", "lock_tool"))
    controls_ok = all(
        not cases[key]["defect_reproduced"] for key in ("suffix_control_no_extra_context", "lock_control_injection")
    )
    return 0 if reproduced and controls_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
