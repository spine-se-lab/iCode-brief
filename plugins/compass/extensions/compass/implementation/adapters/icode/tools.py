"""Tool point: the four Compass tools the main-session model calls.

They are plain functions; icode.plugin.yaml (x-compass-integration.entrypoints)
names them and registry.load registers them. Briefs and ID lookups are
lossless, so the manifest gives every tool max_result_tokens: 0, the host's
opt-out from its default result ceiling.
"""

from __future__ import annotations

import json
from typing import Annotated

from chrys.extensions import ToolContext
from ...provenance import dump

from .session.tool_session import tool_session


async def inspect_compass_brief(
    ctx: ToolContext,
    refs: Annotated[
        list[str],
        "IDs: goal, R1 requirement, K1 constraint, C-001 claim, E-001 evidence, claims for all recorded Claims including inactive history, failure_review for all historical failed checks; [] for full Brief",
    ],
) -> str:
    """Look up the requirement and linked claim before repeating a check whose scope is unclear.
    Pass IDs from the current Brief together. Open the linked E-ID if the original input or output
    would change your next action. Skip the lookup if the visible evidence already answers the question.
    Use ["claims"] for all recorded Claims with Evidence IDs or ["failure_review"] for historical failures.
    Read-only: no extraction or maintenance call.
    """
    return await tool_session(ctx).inspect(refs)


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
