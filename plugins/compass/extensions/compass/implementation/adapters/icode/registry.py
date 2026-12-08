"""First layer: the plugin manifest names the function behind every extension point.

Nothing else in Compass registers with iCode. ``load`` reads
``x-compass-integration.entrypoints`` from ``icode.plugin.yaml``, imports each
named function and registers it, in the manifest's order. A manifest that is
incomplete, names an unknown point or a function that does not exist, or
disagrees with ``components.extension/compass.exports`` fails the whole load:
iCode then reports the extension unavailable instead of running half of it.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import yaml

from chrys.extensions import Extension

MANIFEST = "icode.plugin.yaml"
POINTS = frozenset({"tools", "contexts", "hooks", "session", "model", "middleware", "ui"})
# "compass" in the source tree, "<bundle>.implementation" in the packaged plugin.
ROOT = __package__.removesuffix(".adapters.icode")


class ManifestError(ValueError):
    """The manifest cannot drive registration."""


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
        duplicates = sorted({str(key) for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ManifestError(f"Duplicate manifest keys: {', '.join(duplicates)}")
        return super().construct_mapping(node, deep=deep)


@dataclass(frozen=True, slots=True)
class Entry:
    """What the extension entry exports to iCode."""

    extension: Extension
    prepare: Callable[..., Any]
    command_definitions: Callable[..., Any]
    dispatch: Callable[..., Any]


def _split(ref: object) -> tuple[str, str]:
    module, _, attribute = ref.partition(":") if isinstance(ref, str) else ("", "", "")
    if not module or not attribute:
        raise ManifestError(f"call must be 'module:attribute', got {ref!r}")
    return module, attribute


def resolve(ref: object) -> Any:
    """Import ``module:attribute`` relative to the Compass package root."""
    module, attribute = _split(ref)
    try:
        return getattr(importlib.import_module(f"{ROOT}.{module}"), attribute)
    except (ImportError, AttributeError) as exc:
        raise ManifestError(f"Cannot resolve {ref!r}") from exc


def _deferred(ref: object) -> Callable[..., Any]:
    """Resolve on first call: UI modules import Textual, which headless and ACP runs never load."""
    module, _ = _split(ref)
    if importlib.util.find_spec(f"{ROOT}.{module}") is None:
        raise ManifestError(f"Cannot resolve {ref!r}")

    def call(*args: Any, **kwargs: Any) -> Any:
        return resolve(ref)(*args, **kwargs)

    return call


def _spec(value: object, where: str, options: frozenset[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict) or "call" not in value or set(value) - options - {"call"}:
        allowed = ", ".join(sorted({"call", *options}))
        raise ManifestError(f"{where} must be a mapping with call and only: {allowed}")
    return value


def _mapping(value: object, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{where} must be a mapping")
    return value


def read(path: Path) -> dict[str, Any]:
    """Safe-parse the manifest, refusing duplicate keys."""
    with path.open(encoding="utf-8") as stream:
        return _mapping(yaml.load(stream, Loader=_UniqueKeyLoader), str(path))


def load(path: Path) -> Entry:
    """Register every extension point the manifest at *path* names."""
    manifest = read(path)
    try:
        points = _mapping(manifest["x-compass-integration"]["entrypoints"], "entrypoints")
        exports = manifest["components"]["extension/compass"]["exports"]["tools"]
    except (KeyError, TypeError) as exc:
        raise ManifestError("Manifest lacks x-compass-integration.entrypoints or the extension's tool exports") from exc
    if set(points) != POINTS:
        raise ManifestError(f"entrypoints must name exactly: {', '.join(sorted(POINTS))}")

    extension = Extension()
    tools = _mapping(points["tools"], "entrypoints.tools")
    if list(tools) != exports:
        raise ManifestError("entrypoints.tools must list the exported tools, in the same order")
    for name, value in tools.items():
        spec = _spec(value, f"tools.{name}", frozenset({"requires_approval", "max_result_tokens"}))
        options = {key: spec[key] for key in ("requires_approval", "max_result_tokens") if key in spec}
        extension.tool(name=name, **options)(resolve(spec["call"]))
    for name, value in _mapping(points["contexts"], "entrypoints.contexts").items():
        spec = _spec(value, f"contexts.{name}", frozenset({"timeout"}))
        extension.context(name=name, **{k: spec[k] for k in ("timeout",) if k in spec})(resolve(spec["call"]))
    hooks = _mapping(points["hooks"], "entrypoints.hooks")
    if set(hooks) != {"after_tool"} or not isinstance(hooks["after_tool"], list):
        raise ManifestError("entrypoints.hooks must hold only an after_tool list")
    for index, value in enumerate(hooks["after_tool"]):
        spec = _spec(value, f"hooks.after_tool[{index}]", frozenset({"timeout"}))
        extension.after_tool(**{k: spec[k] for k in ("timeout",) if k in spec})(resolve(spec["call"]))

    middleware = _mapping(points["middleware"], "entrypoints.middleware")
    if set(middleware) != {"delivery", "capture"}:
        raise ManifestError("entrypoints.middleware must name delivery and capture")
    prepare = partial(
        resolve(_spec(points["session"], "session")["call"]),
        model_factory=resolve(_spec(points["model"], "model")["call"]),
        delivery_factory=resolve(_spec(middleware["delivery"], "middleware.delivery")["call"]),
        capture_factory=resolve(_spec(middleware["capture"], "middleware.capture")["call"]),
    )
    ui = _mapping(points["ui"], "entrypoints.ui")
    if set(ui) != {"commands", "dispatch"}:
        raise ManifestError("entrypoints.ui must name commands and dispatch")
    return Entry(
        extension=extension,
        prepare=prepare,
        command_definitions=_deferred(_spec(ui["commands"], "ui.commands")["call"]),
        dispatch=_deferred(_spec(ui["dispatch"], "ui.dispatch")["call"]),
    )
