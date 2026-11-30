"""Keep exact, installed prompt-shortcut operations out of task extraction."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path


@cache
def _template_prefix() -> str:
    source = (Path(__file__).parent / "shortcuts/compass.md").read_text(encoding="utf-8")
    body = source.split("---", 2)[2].strip()
    return body.removesuffix("$ARGUMENTS")


def task_input(text: str) -> str | None:
    """Unknown or edited prompts stay intact; only the exact shipped template is recognized."""
    prefix = _template_prefix()
    if not text.startswith(prefix):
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
