"""Compass-owned native configuration; no host settings schema changes."""

import json
from pathlib import Path

from chrys.foundation.platform import conventional_config_dir

DEFAULT_BRIEF_BUDGET_CHARS = 15000


def load_brief_budget(config_directory: Path | None = None) -> int | None:
    return load_brief_options(config_directory)["brief_budget_chars"]


def load_brief_options(config_directory: Path | None = None) -> dict[str, int | str | None]:
    defaults = {
        "brief_budget_chars": DEFAULT_BRIEF_BUDGET_CHARS,
        "delivery_mode": "injection",
        "requirement_excerpt_chars": 80,
        "claim_excerpt_chars": 160,
    }
    path = (config_directory or conventional_config_dir()).resolve() / "compass.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return defaults
    except (ValueError, OSError) as exc:
        raise ValueError(f"Cannot read Compass configuration: {path}") from exc
    if not isinstance(raw, dict) or set(raw) - defaults.keys():
        raise ValueError(f"{path}: expected an object containing only {', '.join(defaults)}")
    value = raw.get("brief_budget_chars", DEFAULT_BRIEF_BUDGET_CHARS)
    if value is not None and (type(value) is not int or value < 1000):
        raise ValueError(f"{path}: brief_budget_chars must be an integer >= 1000, or null for unlimited")
    for key in ("requirement_excerpt_chars", "claim_excerpt_chars"):
        if key in raw and (type(raw[key]) is not int or raw[key] < 16):
            raise ValueError(f"{path}: {key} must be an integer >= 16")
    if raw.get("delivery_mode", "injection") not in ("injection", "tool"):
        raise ValueError(f"{path}: delivery_mode must be injection or tool")
    return defaults | raw
