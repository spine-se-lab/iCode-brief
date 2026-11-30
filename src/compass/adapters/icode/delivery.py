"""Deliver committed Briefs in the request copy, without chat-history injections."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence

from chrys.foundation.models.invocations import InvocationOrigin
from chrys.kernel import Message
from chrys.kernel.middleware import ChatContext, ChatMiddleware
from compass.gate.controller import CompassGate

logger = logging.getLogger(__name__)


class CompassBriefDeliveryMiddleware(ChatMiddleware):
    """One delivery path for native interactive and headless main sessions.

    Only an unacknowledged snapshot is attached to the next eligible request.
    Maintenance or an explicit update must publish a new version to send again.
    ChatContext is a request-local list; rebinding
    it does not add user messages to the host's durable history or Messages UI.
    """

    def __init__(
        self,
        gate: CompassGate,
        origin: Callable[[], InvocationOrigin],
    ) -> None:
        self.gate = gate
        self.origin = origin
        self._retry_brief = None
        self._retry_invocation = None

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        origin = self.origin()
        if self.gate.closed or origin.kind != "turn" or origin.session_id != self.gate.session_id:
            await call_next()
            return
        invocation = getattr(origin, "invocation_id", None)
        brief = (
            await self.gate.prepare_brief_for_request()
            if self.gate.pending_brief()
            else (self._retry_brief if invocation == self._retry_invocation else None)
        )
        # Continuation polls do not send new messages to the provider.
        if brief and (context.options or {}).get("continuation_token") is None:
            # Re-entry on the same request (or an old persisted exact envelope)
            # must not add a duplicate. Never modify shared Message objects.
            if not any(
                content.type == "text" and content.text == brief["text"]
                for message in context.messages
                for content in message.contents
            ):
                context.messages = [*context.messages, Message("user", [brief["text"]])]

            # A failed provider attempt may re-enter the middleware with a new
            # ChatContext. Retain only this in-flight version until completion.
            self._retry_brief, self._retry_invocation = brief, invocation

            def complete(response):
                if self._retry_brief is brief:
                    self._retry_brief = None
                return response

            if context.stream:
                context.stream_result_hooks.append(complete)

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
        await call_next()
        if brief and not context.stream and (context.options or {}).get("continuation_token") is None:
            complete(context.result)
