"""Switchable Brief transport: native injection or appended tool results.

Both share the Gate outbox and acknowledge only a complete actual request payload.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

from chrys.foundation.models.history_markers import HistoryMarkerKind
from chrys.foundation.models.invocations import InvocationOrigin
from chrys.foundation.trajectory.metadata import (
    ANALYTICS_ITEM_ID_KEY,
    TOOL_RESULT_ITEM_ID_METADATA_KEY,
)
from chrys.kernel import Message
from chrys.kernel.middleware import (
    ChatContext,
    ChatMiddleware,
    FunctionInvocationContext,
    FunctionMiddleware,
    split_middleware,
)
from chrys.service.agent_middleware.events.hook_dispatch import get_call_id
from chrys.service.agent_middleware.injection import InjectionMiddleware
from ...implementation.gate.controller import CompassGate

logger = logging.getLogger(__name__)


class CompassToolDeliveryIdentity(FunctionMiddleware):
    """Correlate after_tool's event ID with the host's unique result item ID."""

    def __init__(self) -> None:
        self.calls: dict[str, str] = {}

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        event_id = get_call_id(context)
        result_id = context.metadata.get(TOOL_RESULT_ITEM_ID_METADATA_KEY)
        if event_id and isinstance(result_id, str) and result_id:
            self.calls[event_id] = result_id
        await call_next()


class CompassBriefDeliveryMiddleware(ChatMiddleware):
    """One delivery path for native interactive and headless main sessions.

    Each published version is offered once until a request confirms delivery. The host retains consumed messages
    in the live loop, durable history and retry checkpoints; Compass only owns
    the outbox and observes the actual provider request before acknowledging it.
    """

    def __init__(
        self,
        gate: CompassGate,
        origin: Callable[[], InvocationOrigin],
        injection: InjectionMiddleware | None = None,
        *,
        mode: str = "injection",
    ) -> None:
        if mode not in ("injection", "tool"):
            raise ValueError("Unknown Compass delivery mode")
        self.mode = mode
        self.gate = gate
        self.origin = origin
        self.injection = injection
        self._queued_sequence = None
        self._queued_invocation = None
        self.tool_identity = CompassToolDeliveryIdentity()

    def bind(self, agent) -> None:
        """Resolve transport dependencies once per build; tool mode needs no injection."""
        if self.mode == "injection":
            injections = [
                item for item in split_middleware(agent.middleware).chat if isinstance(item, InjectionMiddleware)
            ]
            if len(injections) != 1:
                raise RuntimeError("Compass requires exactly one host-owned InjectionMiddleware")
            self.injection = injections[0]

    def _active(self) -> bool:
        origin = self.origin()
        if self.gate.closed or origin is None or origin.kind != "turn" or origin.session_id != self.gate.session_id:
            return False
        invocation = getattr(origin, "invocation_id", None)
        if invocation != self._queued_invocation:
            self._queued_sequence = None
            self._queued_invocation = invocation
        return True

    async def tool_result(self, original: str, *, result_id: str) -> str | None:
        """Append after evidence capture/maintenance; do not consume or acknowledge here."""
        if self.mode != "tool" or not self._active():
            return None
        # Optional delivery must not wait for model maintenance and cause the
        # host's 10-second after_tool deadline to withhold a successful result.
        if not self.gate.pending_brief() or self.gate.lock.locked():
            return None
        try:
            # Reprojection can yield and race with maintenance acquiring the lock.
            # Finish well before the host deadline; external cancellation propagates.
            async with asyncio.timeout(1):
                await self.gate.prepare_brief_for_request()
                async with self.gate.lock:
                    brief = self.gate.pending_brief()
                    if brief is None or self._queued_sequence == brief["sequence"]:
                        return None
                    self.gate.record_tool_delivery(brief["sequence"], result_id)
                    self._queued_sequence = brief["sequence"]
                    return original + "\n\n" + brief["text"]
        except TimeoutError:
            logger.info("Compass tool delivery deferred; original result retained and Brief remains pending")
            return None

    def _contains(self, messages: Sequence[Message], brief: dict) -> bool:
        """Match internal identity AND complete content; old same-text Briefs are not receipts."""
        injection_id = f"compass:{self.gate.session_id}:{brief['sequence']}"
        for message in messages:
            injected = message.additional_properties.get(HistoryMarkerKind.INJECTION_ID_KEY) == injection_id
            for content in message.contents:
                if injected and content.type == "text" and content.text == brief["text"]:
                    return True
                if (
                    content.type == "function_result"
                    and content.additional_properties.get(ANALYTICS_ITEM_ID_KEY) in brief.get("tool_result_ids", ())
                    # Later host hooks can append context after the complete body.
                    and "\n\n" + brief["text"] in str(content.result)
                ):
                    return True
        return False

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        if not self._active() or (context.options or {}).get("continuation_token") is not None:
            await call_next()
            return
        brief = await self.gate.prepare_brief_for_request() if self.gate.pending_brief() else None
        if brief and self.mode == "injection":
            if self.injection is None:
                raise RuntimeError("Compass delivery requires the host-owned InjectionMiddleware")
            injection_id = f"compass:{self.gate.session_id}:{brief['sequence']}"
            # On failed attempts the host replays its original consumed batch.
            # Do not enqueue that same version again while acknowledgement waits.
            if self._queued_sequence != brief["sequence"]:
                if not self._contains(context.messages, brief) and self.injection.pending_by_id(injection_id) is None:
                    self.injection.queue(brief["text"], injection_id=injection_id)
                self._queued_sequence = brief["sequence"]

        if brief:
            acknowledged = False

            def acknowledge(messages: Sequence[Message]) -> None:
                nonlocal acknowledged
                if not acknowledged and self._contains(messages, brief):
                    self.gate.acknowledge_request(brief["sequence"])
                    acknowledged = True
                    logger.info(
                        "Compass Brief entered model request: session=%s sequence=%s revision=%s",
                        self.gate.session_id,
                        brief["sequence"],
                        brief["revision"],
                    )

            context.request_message_observers.append(acknowledge)
        if brief and self.mode == "injection":
            # Provider middleware runs after the host's normal queue drain.
            # Drain only newly queued Briefs through the SAME host instance, so
            # its existing loop probe and persistence callbacks see them too.
            await self.injection.process(context, call_next)
        else:
            # Tool hooks may be rewritten/truncated downstream. Keep the outbox
            # pending and permit the next tool opportunity to retry if not observed.
            try:
                await call_next()
            finally:
                if brief and self.gate.pending_brief():
                    self._queued_sequence = None
