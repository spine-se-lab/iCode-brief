"""Host-independent correlation for one serialized maintenance window."""

from contextvars import ContextVar

maintenance_id: ContextVar[str | None] = ContextVar("compass_maintenance_id", default=None)
