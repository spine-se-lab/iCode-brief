"""Deliver new Briefs through the host-owned durable injection queue."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence

from chrys.foundation.models.invocations import InvocationOrigin
from chrys.kernel import Message
from chrys.kernel.middleware import ChatContext, ChatMiddleware
from chrys.service.agent_middleware.injection import InjectionMiddleware
from compass.gate.controller import CompassGate

logger = logging.getLogger(__name__)


class CompassBriefDeliveryMiddleware(ChatMiddleware):
    """One delivery path for native interactive and headless main sessions.

    Each published version is queued once. The host retains consumed messages
    in the live loop, durable history and retry checkpoints; Compass only owns
    the outbox and observes the actual provider request before acknowledging it.
    """

    def __init__(
        self,
        gate: CompassGate,
        origin: Callable[[], InvocationOrigin],
        injection: InjectionMiddleware | None = None,
    ) -> None:
        self.gate = gate
        self.origin = origin
        self.injection = injection
        self._queued_sequence = None
        self._queued_invocation = None

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        origin = self.origin()
        if self.gate.closed or origin.kind != "turn" or origin.session_id != self.gate.session_id:
            await call_next()
            return
        if (context.options or {}).get("continuation_token") is not None:
            await call_next()
            return
        invocation = getattr(origin, "invocation_id", None)
        if invocation != self._queued_invocation:
            # A new turn must not inherit an unsent attempt's in-memory guard.
            self._queued_sequence = None
            self._queued_invocation = invocation
        brief = await self.gate.prepare_brief_for_request() if self.gate.pending_brief() else None
        if brief:
            if self.injection is None:
                raise RuntimeError("Compass delivery requires the host-owned InjectionMiddleware")
            injection_id = f"compass:{self.gate.session_id}:{brief['sequence']}"
            # On failed attempts the host replays its original consumed batch.
            # Do not enqueue that same version again while acknowledgement waits.
            if self._queued_sequence != brief["sequence"]:
                if (
                    not any(
                        content.type == "text" and content.text == brief["text"]
                        for message in context.messages
                        for content in message.contents
                    )
                    and self.injection.pending_by_id(injection_id) is None
                ):
                    self.injection.queue(brief["text"], injection_id=injection_id)
                self._queued_sequence = brief["sequence"]

            acknowledged = False

            def acknowledge(messages: Sequence[Message]) -> None:
                nonlocal acknowledged
                if not acknowledged and any(
                    content.type == "text" and content.text == brief["text"]
                    for message in messages
                    for content in message.contents
                ):
                    self.gate.acknowledge_request(brief["sequence"])
                    acknowledged = True
                    logger.info(
                        "Compass Brief entered model request: session=%s sequence=%s revision=%s",
                        self.gate.session_id,
                        brief["sequence"],
                        brief["revision"],
                    )

            context.request_message_observers.append(acknowledge)
        if brief:
            # Provider middleware runs after the host's normal queue drain.
            # Drain only newly queued Briefs through the SAME host instance, so
            # its existing loop probe and persistence callbacks see them too.
            await self.injection.process(context, call_next)
        else:
            await call_next()
