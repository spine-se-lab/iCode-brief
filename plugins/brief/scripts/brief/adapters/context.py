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
        "Brief tracks the user's requirements (R), constraints (K), tool results (E) and Claims (C). "
        "It refreshes as you work. Use inspect_brief(refs) to look up an ID, file or question when useful.\n"
        "Call update_brief_requirements() when the task is missing or changes. Use update_brief() to "
        "refresh the summary after new work.\n"
        "Before committing, submitting or reporting completion, call review_brief(). It refreshes pending "
        "work and compares each requirement with the current code and Claims. Suggested links are hints.\n"
        "Read open_items for remaining gaps. Each why explains the gap and check suggests a next step. "
        "Address missing work and report any unresolved items by ID and reason. Review again only after "
        "relevant changes. On assessment_error, follow next_check. This review is advisory."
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
    # A check in the exact shortcut template can include a free-form lookup.
    if not argument or re.fullmatch(
        r"status|goal|claim(?:\s+C-\d+)?|update(?:\s+brief)?|check(?:\s+.*)?", argument, re.DOTALL
    ):
        return None
    return text
