"""Compass tools shared by the main-session and headless adapters."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Annotated

from chrys.extensions import Extension, ToolCall, ToolContext, ToolResult, TurnContext
from ....provenance import dump

from ..host.information import EVIDENCE_KINDS
from .scope import is_non_main_invocation
from ..session.tool_session import tool_session

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ....evaluation.run_state import RunState


def make_extension(owner: RunState) -> Extension:
    """Independent evaluation tools bound to one RunState; never discovered by iCode."""
    extension = Extension()

    @extension.tool(requires_approval=False, max_result_tokens=0)
    async def start_compass_brief(
        ctx: ToolContext,
        exploration_summary: Annotated[str, "Repository findings, paths and unresolved assumptions"],
    ) -> str:
        """Finish repository exploration and initialize Compass. Call alone before editing."""
        return await owner.handoff(exploration_summary)

    @extension.tool(requires_approval=False, max_result_tokens=0)
    async def inspect_compass_brief(
        ctx: ToolContext,
        refs: Annotated[list[str], "Requirement, claim or evidence IDs; empty for overview"],
    ) -> str:
        """Read full Compass records. This is context, not new repository evidence."""
        return await owner.core.inspect(refs)

    return extension


def make_tool_extension() -> Extension:
    """The product interface: tools, observation and automatic Brief feedback."""
    # Briefs and ID lookups are lossless; use the host's existing opt-out from
    # its default result ceiling instead of silently cutting stored records.
    tools = Extension()

    @tools.context
    async def compass_tools(ctx: TurnContext) -> str | None:
        if is_non_main_invocation():
            return None
        return (
            "Use inspect_compass_brief(refs) to look up Goal, Requirement, Constraint, Claim or Evidence by ID; "
            'pass [] for the current Brief or ["claims"] for all recorded Claims including inactive history. '
            "For coding tasks, call update_compass_requirements() when Goal/Requirements/Constraints are missing, "
            "when the user adds or changes requirements, or when new repository findings could change them; "
            "do not repeat it without new relevant input or merely because editing has started or continued. "
            "Call update_compass_brief() after new evidence; when a Compass Brief exists, call review_compass_brief() "
            "after final tests and before committing/submitting a patch or reporting completion; review first refreshes "
            "pending evidence itself, so no separate update call is needed just before it, and it skips if no Brief exists; "
            "treat its reminders as advisory, inspect unresolved IDs and compare final code and tests with the original requirements, "
            "accounting for each failure_review Evidence ID in the final answer with same-condition retest evidence or an explicit unverified result, and justifying changed assertions against the original contract; "
            "it processes all pending evidence and refreshes outdated requirements from captured user text, "
            "ordinary tool results also trigger maintenance when due, and the Brief is delivered before the next model request within the configured character budget; inspect IDs for full records."
        )

    @tools.tool(requires_approval=False, max_result_tokens=0)
    async def inspect_compass_brief(
        ctx: ToolContext,
        refs: Annotated[
            list[str],
            "IDs: goal, R1 requirement, K1 constraint, C-001 claim, E-001 evidence, claims for all recorded Claims including inactive history, failure_review for all historical failed checks; [] for full Brief",
        ],
    ) -> str:
        """Query Compass records by ID or use ["claims"] for all recorded Claims with Evidence IDs. Read-only: no extraction or maintenance call."""
        return await tool_session(ctx).inspect(refs)

    @tools.tool(requires_approval=False, max_result_tokens=0)
    async def update_compass_requirements(ctx: ToolContext) -> str:
        """Create or revise Goal/Requirements/Constraints from captured user text.

        Call when Goal/Requirements/Constraints are missing, when the user adds or changes requirements,
        or after repository exploration reveals information that could change them. Original user
        messages are captured by the host extension, not rewritten as arguments.
        After a successful update, do not call again unless user requirements change or new repository findings
        could change the current Goal/Requirements/Constraints.
        Starting or continuing edits is not a reason to call this tool; use update_compass_brief() to refresh
        implementation and test evidence.
        Repeated calls skip extraction when user text and repository context are
        unchanged. Existing claims and evidence are preserved.
        """
        runtime = tool_session(ctx)
        await runtime.update_requirements()
        delivery = "before_next_model_request" if runtime.gate.pending_brief() else "already_in_request"
        return dump({"outcome": "requirements_ready", "delivery": delivery})

    @tools.tool(requires_approval=False, max_result_tokens=0)
    async def update_compass_brief(ctx: ToolContext) -> str:
        """Process pending evidence and queue the current Brief for the next model request.

        Missing or outdated Goal/Requirements are first refreshed from captured user text.
        Call after new evidence; review_compass_brief() includes this refresh for final review. Revised requirements
        are reassessed using recorded evidence; all unprocessed evidence bypasses
        the ordinary batch window, including final edits and commit checks. Unchanged requirements with no new
        evidence reuse the current Brief. Historical failed checks remain available through inspect_compass_brief(["failure_review"]) and the final review tool. Initialization alone does not force maintenance.
        """
        runtime = tool_session(ctx)
        outcome = json.loads(await runtime.update_brief())
        # Maintenance health and the durable delivery queue are independent.
        if runtime.gate.pending_brief():
            delivery = "before_next_model_request"
        else:
            delivery = "already_in_request" if runtime.gate.latest_brief() else "not_queued"
        return dump(
            {
                key: value
                for key, value in outcome.items()
                if key not in {"brief", "failure_review", "completion_review"}
            }
            | {"delivery": delivery}
        )

    @tools.tool(requires_approval=False, max_result_tokens=0)
    async def review_compass_brief(ctx: ToolContext) -> str:
        """Review with Compass before committing/submitting a patch or reporting task completion.

        Use after final tests when a Compass Brief exists; otherwise this tool returns skipped without
        creating a Goal or Brief. It first runs the same pending-evidence maintenance as update_compass_brief(),
        then returns soft reminders from the latest ledger and queues the updated Brief for the next model request.
        No separate update call is needed immediately before review. Inspect relevant IDs, address confirmed
        gaps or report unresolved checks; this tool does not certify completion or block submission.
        Reuse an unchanged review; call again only after relevant changes or new evidence.
        """
        return await tool_session(ctx).review_brief()

    @tools.after_tool
    async def observe_execution(call: ToolCall, result: ToolResult) -> None:
        if is_non_main_invocation():
            return
        try:
            await tool_session(call.context).observe(call, result)
        except Exception as exc:
            # Observation must never hide the host's actual tool result.
            logger.warning(
                "Compass evidence capture failed (%s); original result retained",
                type(exc).__name__,
            )

    @tools.after_tool(timeout=250)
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

    @tools.after_tool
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

    return tools


# The independent evaluation adapter still uses make_extension(owner) above.
# Normal discovery exposes only this tool interface, never the evaluation gate.
extension = make_tool_extension()
