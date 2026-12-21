"""Context point: the per-turn note on what Brief is and how to use it, and the user's original text.

iCode calls brief_tools at the start of each turn. prepare wraps it so the
turn's original user text reaches capture_user_input first. Exact, installed
prompt-shortcut operations stay out of task extraction (task_input).
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from chrys.extensions import TurnContext
from chrys.foundation.models.invocations import InvocationOrigin

from .session.scope import is_non_main_invocation

if TYPE_CHECKING:
    from .session.information import InformationInput


async def brief_tools(ctx: TurnContext) -> str | None:
    if is_non_main_invocation():
        return None
    return (
        "This session keeps a record alongside your work, so that a long task does not lose track "
        "of what was asked and what has actually been checked. It holds three things: the task contract taken from "
        "the user's own words (a Goal, Requirements R1.., Constraints K1..); Evidence (E-...), the tool calls and "
        "results recorded as you work; and Claims (C-...), short conclusions drawn from that evidence and linked to "
        "the requirements they bear on. The Brief is a short summary of this record, delivered to you before a model "
        "request; a ! or ? on a requirement, in the Brief or in a review_brief() result, means the recorded evidence "
        "does not yet fully support it.\n"
        "What it is for: it reminds you of the requirements and of what is already established, so that you can "
        "avoid repeating checks, notice a requirement no recorded check covers, and see when a later edit made an "
        "earlier check out of date. It is a memory aid and a prompt for review, not a judge: it never decides that "
        "the task is complete or correct, and it never blocks your work.\n"
        "How to use its tools: "
        "use inspect_brief(refs) to look up what this session already recorded: pass Goal, Requirement, Constraint, "
        "Claim or Evidence IDs, a file path, or a question in plain words; "
        "when deciding what to test next, or before editing code that a recorded check covers, "
        "look up the relevant R-ID and linked C-ID together or ask in a sentence instead of repeating a check. "
        "For coding tasks, call update_brief_requirements() when Goal/Requirements/Constraints are missing, "
        "when the user adds or changes requirements, or when new repository findings could change them; "
        "do not repeat it without new relevant input or merely because editing has started or continued. "
        "Call update_brief() after new evidence; when a Brief exists, call review_brief() "
        "after final tests and before committing/submitting a patch or reporting completion; review first refreshes "
        "pending evidence itself, so no separate update call is needed just before it, and it skips if no Brief exists; "
        "on assessment_error follow next_check before inspecting or testing, otherwise inspect unresolved IDs "
        "and compare final code and tests with the original requirements, "
        "run the check named in each open_items entry on the final code and then call review_brief() once more, "
        "leaving an entry (with its ID and reason in the final answer) only if its check cannot be run, "
        "accounting for each failure_review Evidence ID in the final answer with same-condition retest evidence or an explicit unverified result, and justifying changed assertions against the original contract; "
        "it processes all pending evidence and refreshes outdated requirements from captured user text, "
        "ordinary tool results also trigger maintenance when due, and the Brief is delivered before the next model request within the configured character budget; inspect IDs for full records."
    )


def capture_user_input(
    information: InformationInput,
    text: str,
    origin: InvocationOrigin | None,
    context: TurnContext | None = None,
) -> None:
    origin = information.check_origin(origin, context)
    task_text = task_input(text)
    if task_text is not None:
        information.gate.capture_user_input(origin.invocation_id, task_text)
    information.record(
        "turn_context" if context is not None else "bound_user_input",
        origin,
        context=information.context_facts(context) if context is not None else None,
        prompt=text,
        model=information.model_identity,
    )


@cache
def _template_prefix() -> str:
    source = (Path(__file__).parent / "shortcuts" / "brief.md").read_text(encoding="utf-8")
    body = source.split("---", 2)[2].strip()
    return body.removesuffix("$ARGUMENTS")


@cache
def _shortcut_prefixes() -> tuple[str, ...]:
    """An existing installation may still have the previous shortcut without the status line."""
    current = _template_prefix()
    previous = re.sub(r"(?m)^- `status`.*\n", "", current)
    return current, current.replace(" 或 `check status`", ""), previous


def status_requested(text: str) -> bool:
    """Match a complete user command, never a mention or an arbitrary prompt ending in status."""
    command = text.strip()
    return any(command in {prefix + "status", prefix + "check status"} for prefix in ("/brief ", *_shortcut_prefixes()))


def task_input(text: str) -> str | None:
    """Unknown or edited prompts stay intact; only the exact shipped template is recognized."""
    if status_requested(text):
        return None
    prefix = next((item for item in _shortcut_prefixes() if text.startswith(item)), None)
    if prefix is None:
        return text
    argument = text[len(prefix) :].strip()
    if re.fullmatch(r"update\s+goal(?:\s+(.*))?", argument, re.DOTALL):
        parts = argument.split(None, 2)
        return parts[2] if len(parts) == 3 else None
    # This is only a task-input guard, not a command executor. The Markdown
    # prompt and agent handle the operation; ambiguous user text is preserved.
    if not argument or re.fullmatch(
        r"status|goal|claim(?:\s+C-\d+)?|update(?:\s+brief)?|"
        r"check(?:\s+(?:(?:requirement|constraint|claim)\s+)?"
        r"(?:goal|brief|claims|claim|[RK]-?\d+|[CE]-\d+)"
        r"(?:\s+(?:goal|[RK]-?\d+|[CE]-\d+))*)?",
        argument,
    ):
        return None
    return text
