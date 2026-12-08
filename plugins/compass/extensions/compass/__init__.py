"""Compass bundle entry; package-local imports, no sys.path or global aliases.

Everything is registered from the plugin manifest ``icode.plugin.yaml`` at the
plugin root (``x-compass-integration.entrypoints``). ``extension`` uses the
existing extension author API. ``prepare``, ``command_definitions`` and
``dispatch`` are our explicit integration seams, not auto-discovered iCode
plugin APIs.
"""

from pathlib import Path

from .implementation.adapters.icode.registry import MANIFEST, load

_entry = load(Path(__file__).resolve().parents[2] / MANIFEST)
extension = _entry.extension
prepare = _entry.prepare
command_definitions = _entry.command_definitions
dispatch = _entry.dispatch

__all__ = ["command_definitions", "dispatch", "extension", "prepare"]
