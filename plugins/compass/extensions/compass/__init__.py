"""Compass bundle entry; package-local imports, no sys.path or global aliases.

The tools export uses the existing extension author API. `prepare` is our
explicit integration seam, not an auto-discovered iCode plugin API.
"""

from .implementation.adapters.icode.host import prepare
from .implementation.adapters.icode.tools import extension

__all__ = ["extension", "prepare"]
