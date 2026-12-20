"""Tool point: the four Brief tools the main-session model calls.

They are plain functions; the plugin's tools/brief.yaml names them
and registry.load registers them. Briefs and ID lookups are lossless, so that
file gives every tool max_result_tokens: 0, the host's opt-out from its default
result ceiling.
"""

from __future__ import annotations

import json
from typing import Annotated

from chrys.extensions import ToolContext

from ..implementation.provenance import dump

from .session.tool_session import tool_session


async def inspect_brief(
    ctx: ToolContext,
    refs: Annotated[
        list[str],
        "Any mix of: IDs (goal, R1 requirement, K1 constraint, C-001 claim, E-001 evidence); a repository file path, for the recorded evidence that names it; a question in plain words, to search every recorded Claim and Evidence; claims for all recorded Claims including inactive history; failure_review for all historical failed checks; contract_review for the full requirement/claim comparison records; [] for full Brief",
    ],
) -> str:
    """Look up what this session has already recorded: which checks ran and what they showed, which
    results a later edit made stale, and what each requirement currently rests on.
    Use it whenever that history can save a step: before editing code an earlier check covered, before
    repeating a check, or when a one-line Brief row is not enough to decide what to do next.
    Pass IDs from the Brief, a file path, or a question in plain words such as "was the cycle error
    message checked after the last edit?". A question searches every recorded Claim and Evidence,
    including ones the Brief no longer shows, and returns the matching records with their IDs.
    Use ["claims"] for all recorded Claims with Evidence IDs, ["failure_review"] for historical failures
    or ["contract_review"] for the full comparison records behind a review; they combine with IDs.
    Read-only: no extraction or maintenance call. ID and file lookups are instant; a question makes
    one short search call that only selects which records to show.
    """
    runtime = tool_session(ctx)
    with runtime.model.bind(ctx.model):
        return await runtime.inspect(refs)


async def update_brief_requirements(ctx: ToolContext) -> str:
    """Create or revise Goal/Requirements/Constraints from captured user text.

    Call when Goal/Requirements/Constraints are missing, when the user adds or changes requirements,
    or after repository exploration reveals information that could change them. Original user
    messages are captured by the host extension, not rewritten as arguments.
    After a successful update, do not call again unless user requirements change or new repository findings
    could change the current Goal/Requirements/Constraints.
    Starting or continuing edits is not a reason to call this tool; use update_brief() to refresh
    implementation and test evidence.
    Repeated calls skip extraction when user text and repository context are
    unchanged. Existing claims and evidence are preserved.
    """
    runtime = tool_session(ctx)
    with runtime.model.bind(ctx.model):
        await runtime.update_requirements()
    delivery = "before_next_model_request" if runtime.gate.pending_brief() else "already_in_request"
    return dump({"outcome": "requirements_ready", "delivery": delivery})


async def update_brief(ctx: ToolContext) -> str:
    """Process pending evidence and queue the current Brief for the next model request.

    Missing or outdated Goal/Requirements are first refreshed from captured user text.
    Call after new evidence; review_brief() includes this refresh for final review. Revised requirements
    are reassessed using recorded evidence; all unprocessed evidence bypasses
    the ordinary batch window, including final edits and commit checks. Unchanged requirements with no new
    evidence reuse the current Brief. Historical failed checks remain available through inspect_brief(["failure_review"]) and the final review tool. Initialization alone does not force maintenance.
    """
    runtime = tool_session(ctx)
    with runtime.model.bind(ctx.model):
        outcome = json.loads(await runtime.update_brief())
    # Maintenance health and the durable delivery queue are independent.
    if runtime.gate.pending_brief():
        delivery = "before_next_model_request"
    else:
        delivery = "already_in_request" if runtime.gate.latest_brief() else "not_queued"
    return dump(
        {key: value for key, value in outcome.items() if key not in {"brief", "failure_review", "completion_review"}}
        | {"delivery": delivery}
    )


async def review_brief(ctx: ToolContext) -> str:
    """Review with the Brief before committing/submitting a patch or reporting task completion.

    Use after final tests when a Brief exists; otherwise this tool returns skipped without
    creating a Goal or Brief. It first runs the same pending-evidence maintenance as update_brief(),
    then one closing maintenance pass over requirements still open, and returns soft reminders plus
    open_items (what stays weak, why, and the check to run) and queues the updated Brief for the next model request.
    requirement_statuses lists every requirement and constraint ID under its status: met, partial or unverified from
    an assessment, and by_rule where no assessment stands: not assessed, lapsed after a later change, or settled by
    the evidence rule alone. A non-empty assessment_error means the assessment call failed and this review assessed
    no status: call review once more to retry it.
    No separate update call is needed immediately before review. Run each open item's check on the final code, then
    call review once more; state an item's ID and reason in the final answer only if its check cannot be run; this tool does not certify completion or block submission.
    Reuse an unchanged review; call again only after relevant changes or new evidence.
    """
    runtime = tool_session(ctx)
    with runtime.model.bind(ctx.model):
        return await runtime.review_brief()
