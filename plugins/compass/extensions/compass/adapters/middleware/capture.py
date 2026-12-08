"""Capture replies and readable reasoning as statements, without changing the main response."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING

from chrys.foundation.models.invocations import InvocationOrigin
from chrys.kernel import ChatResponse, ContextProvider, Message
from chrys.kernel.middleware import ChatContext, ChatMiddleware
from ...implementation.provenance import dump, sha

if TYPE_CHECKING:
    from ..session.information import InformationInput

logger = logging.getLogger(__name__)


def _statement(message: Message) -> str:
    """R5 statement format: visible reply plus the first readable reasoning field.

    Some gateways mirror reasoning in text and JSON replay fields. Read one
    representation, without decoding encrypted payloads or treating it as Evidence.
    """
    for content in message.contents:
        if content.type != "text_reasoning":
            continue
        thought = content.text
        if not thought:
            try:
                details = json.loads(content.protected_data or "null")
            except ValueError:
                continue
            if isinstance(details, list):
                details = "".join(
                    item["text"] for item in details if isinstance(item, dict) and isinstance(item.get("text"), str)
                )
            thought = details if isinstance(details, str) else ""
        if thought.strip():
            return f"{message.text}\n[reasoning]\n{thought.strip()}".strip()
    return message.text


async def record_assistant_messages(
    information: InformationInput, messages: Sequence[Message], origin: InvocationOrigin | None
) -> None:
    """Capture finalized replies and readable reasoning as statements, not tool Evidence."""
    origin = information.check_origin(origin)
    async with information.gate.lock:
        session = await information.gate.ready()
        for message in messages:
            if message.role != "assistant":
                continue
            text = _statement(message)
            if not text.strip():
                continue
            # Provider IDs are not the host's tool-event IDs. Retain them in
            # the identity, but do not manufacture a false Evidence linkage.
            calls = [item.call_id for item in message.contents if item.type == "function_call"]
            identity = message.message_id or sha(dump([text, calls]))
            if session.record_assistant_reply(
                message_id=f"icode:{origin.invocation_id}:{identity}",
                text=text,
                order=len(session.statements.seen),
            ):
                information.record(
                    "assistant_reply",
                    origin,
                    message_id=identity,
                    text=text,
                    provider_call_ids=calls,
                )
        information.gate.save()


class CompassLLMResponseCaptureMiddleware(ContextProvider, ChatMiddleware):
    """Capture replies and readable reasoning without changing the main response."""

    def __init__(
        self,
        information: InformationInput,
        origin: Callable[[], InvocationOrigin],
        *,
        delivery=None,
    ) -> None:
        ContextProvider.__init__(self, "compass-llm-response-capture")
        self.information = information
        self.origin = origin
        from .delivery import CompassBriefDeliveryMiddleware

        self.delivery = delivery or CompassBriefDeliveryMiddleware(information.gate, origin)
        self.delivery.origin = origin

    async def before_run(self, *, agent, session, context, state) -> None:
        from .prompts import BRIEF_READING_GUIDE

        context.extend_instructions(self.source_id, BRIEF_READING_GUIDE)
        self.delivery.bind(agent)
        if self.delivery.mode == "tool":
            self.delivery.tool_identity.calls.clear()
            context.extend_middleware("compass-tool-delivery-identity", self.delivery.tool_identity)
        context.extend_middleware("compass-brief-delivery", self.delivery)
        context.extend_middleware(self.source_id, self)

    async def after_run(self, *, agent, session, context, state) -> None:
        # The already registered ContextProvider receives completed turns. Never
        # run the main agent again or represent this persisted snapshot as delivery.
        try:
            self.information.check_origin(self.origin())
            async with asyncio.timeout(240):
                outcome = await self.information.gate.finish_turn()
                if outcome and outcome["maintenance_error"]:
                    logger.warning("Compass turn-end maintenance did not commit; pending evidence retained")
        except Exception as exc:
            logger.warning("Compass turn-end maintenance failed (%s)", type(exc).__name__)

    async def process(self, context: ChatContext, call_next: Callable[[], Awaitable[None]]) -> None:
        origin = self.origin()

        async def capture(response: ChatResponse) -> ChatResponse:
            try:
                await record_assistant_messages(self.information, response.messages, origin)
            except Exception as exc:
                logger.warning(
                    "Compass assistant statement capture failed (%s)",
                    type(exc).__name__,
                )
            return response

        if context.stream:
            context.stream_result_hooks.append(capture)
        await call_next()
        if not context.stream and isinstance(context.result, ChatResponse):
            await capture(context.result)
