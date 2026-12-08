"""Hook point: what iCode tells Compass after each tool call.

observe_execution records the result, maintain_after_execution runs automatic
maintenance when it is due, and deliver_after_execution appends a pending Brief
in tool delivery mode. They run in the order icode.plugin.yaml lists them.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from typing import TYPE_CHECKING

from chrys.extensions import ToolCall, ToolResult
from chrys.foundation.models.invocations import InvocationOrigin
from chrys.foundation.platform.paths import resolve_workspace_path
from chrys.foundation.tool_result_metadata import result_text_exit_code
from chrys.orchestration.invoker.origin import current_invocation_origin
from ..implementation.evidence.observation import ToolObservation

from .session.scope import is_non_main_invocation
from .session.tool_session import tool_session

if TYPE_CHECKING:
    from .session.information import InformationInput

logger = logging.getLogger(__name__)

EVIDENCE_KINDS = frozenset({"filesystem.read", "filesystem.write", "search", "shell"})
# Shells the native shell tool launches with -o pipefail. iCode keeps this list
# private (chrys.service.tools.builtins.shell); a test fails if the two differ.
PIPEFAIL_SHELLS = frozenset({"bash", "zsh", "git_bash"})


def record_tool_result(
    information: InformationInput, call: ToolCall, result: ToolResult, origin: InvocationOrigin | None
) -> None:
    origin = information.check_origin(origin, call.context)
    eligible = not result.rejected and call.kind in EVIDENCE_KINDS
    if result.rejected:
        disposition = "rejected_not_executed"
    elif call.kind == f"extension.{information.extension_id}":
        disposition = "compass_feedback_not_repository_evidence"
    elif not eligible:
        disposition = "unmapped_tool_kind"
    else:
        disposition = "repository_observation"
    requested = call.arguments.get("workdir") if call.kind == "shell" else None
    cwd = (
        resolve_workspace_path(requested, base_cwd=call.context.cwd)
        if isinstance(requested, str) and requested
        else str(call.context.cwd)
    )
    exit_code = result_text_exit_code(result.text) if call.kind == "shell" else None
    # The pinned native shell executor launches these tool names with -o pipefail.
    # This host capability belongs in the adapter, never inferred by the core.
    shell_pipefail = call.kind == "shell" and call.name in PIPEFAIL_SHELLS
    information.record(
        "after_tool",
        origin,
        context=information.context_facts(call.context),
        tool={
            "name": call.name,
            "kind": call.kind,
            "call_id": call.call_id,
            "arguments": call.arguments,
        },
        result=asdict(result),
        working_dir=cwd,
        working_dir_source="shell.workdir_resolved" if isinstance(requested, str) and requested else "context.cwd",
        exit_code=exit_code,
        shell_pipefail=shell_pipefail,
        exit_code_source="result_text_suffix" if exit_code is not None else "not_provided",
        evidence_eligible=eligible,
        disposition=disposition,
    )
    if eligible:
        information.gate.observe(
            ToolObservation(
                tool_name=call.name,
                tool_kind=call.kind,
                arguments=call.arguments,
                result=result.text,
                failed=result.failed,
                exit_code=exit_code,
                shell_pipefail=shell_pipefail,
                working_dir=cwd,
                phase="icode",
                invocation_id=origin.invocation_id,
                tool_call_id=call.call_id,
            )
        )


async def observe_execution(call: ToolCall, result: ToolResult) -> None:
    if is_non_main_invocation():
        return
    try:
        record_tool_result(tool_session(call.context).information, call, result, current_invocation_origin.get())
    except Exception as exc:
        # Observation must never hide the host's actual tool result.
        logger.warning(
            "Compass evidence capture failed (%s); original result retained",
            type(exc).__name__,
        )


async def maintain_after_execution(call: ToolCall, result: ToolResult) -> str | None:
    if is_non_main_invocation() or result.rejected or call.kind not in EVIDENCE_KINDS:
        return None
    try:
        # Finish inside the host hook timeout: a host timeout withholds the
        # original result. External cancellation still propagates normally.
        async with asyncio.timeout(240):
            outcome = await tool_session(call.context).gate.automatic_brief()
        if outcome is None:
            return None
        logger.info(
            "Compass automatic Brief maintained: reason=%s revision=%s processed=%s latest=%s",
            outcome["reason"],
            outcome["revision"],
            outcome["processed_evidence_seq"],
            outcome["latest_evidence_seq"],
        )
        return None
    except Exception as exc:
        logger.warning(
            "Compass automatic maintenance failed (%s); original result retained",
            type(exc).__name__,
        )
        return result.text + (
            "\n\n[Compass automatic check unavailable; the original tool result is preserved. "
            "Evidence remains pending; call update_compass_brief() to retry.]"
        )


async def deliver_after_execution(call: ToolCall, result: ToolResult) -> str | None:
    if is_non_main_invocation() or result.rejected:
        return None
    try:
        delivery = tool_session(call.context).delivery
        result_id = delivery.tool_identity.calls.pop(call.call_id, None)
        if result_id is None:
            return None
        return await delivery.tool_result(result.text, result_id=result_id)
    except Exception as exc:
        # A failed delivery never hides the original result or acknowledges the Brief.
        logger.warning(
            "Compass tool delivery failed (%s); Brief remains pending",
            type(exc).__name__,
        )
        return None
