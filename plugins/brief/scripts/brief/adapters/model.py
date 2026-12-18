"""Short checks use the current iCode callback model. Long calls keep the selected profile."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from contextvars import ContextVar, Token
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from chrys.extensions import Model, ModelMessage
from chrys.foundation.text.tokenizer import MixedLanguageTokenizer
from chrys.foundation.trajectory.context import side_call_scope
from chrys.kernel import Message
from chrys.service.llm.clients import create_client
from chrys.service.llm.one_shot import get_final_response
from chrys.service.profiles.models.options import effective_chat_options

from ..implementation.model_calls.policy import ModelCallError
from ..implementation.ports import ModelReply
from ..implementation.provenance import dump

from .session.diagnostics import MaintenanceDiagnostics

if TYPE_CHECKING:
    from chrys.service.profiles.models.schema import ModelProfile


# Keep one small comparison within an equal share of the host's per-turn
# extension budget. The host still owns admission across all extensions.
_REQUEST_SHARE = 65536 // 8
_TOKENIZER = MixedLanguageTokenizer()


def _host_limit(title: str, instructions: str, prompt: str) -> int | None:
    """Select the transport before dispatch. A repair stays on the same transport."""
    if title == "BriefRecordSearch":
        cap = 1024  # at most five IDs and short relevance notes
    elif title == "RequirementCheck" and prompt.startswith("INPUT:\n"):
        try:
            payload, end = json.JSONDecoder().raw_decode(prompt, len("INPUT:\n"))
        except ValueError:
            return None
        pairs = payload.get("pairs") if isinstance(payload, dict) else None
        if not isinstance(pairs, list) or not 1 <= len(pairs) <= 2:
            return None
        # An appended repair prompt cannot redirect a failed request to a private client.
        prompt = prompt[:end]
        cap = 4096
    else:
        return None
    cost = _TOKENIZER.count_tokens(instructions + "\n\n" + prompt) + 6 + cap
    return cap if cost <= _REQUEST_SHARE else None


class SelectedModel:
    def __init__(
        self,
        profile: ModelProfile,
        report_usage: Callable[[Mapping[str, Any]], None] | None = None,
        diagnostics: MaintenanceDiagnostics | None = None,
    ) -> None:
        self.diagnostics = diagnostics
        self.profile = deepcopy(profile)
        self.report_usage = report_usage
        self.client = None
        self.closed = False
        self.lock = asyncio.Lock()
        self._host: ContextVar[Model | None] = ContextVar("brief_callback_model", default=None)

    def bind(self, model: Model | None) -> Token[Model | None]:
        """Caller uses the returned token as a context manager for this callback only."""
        return self._host.set(model)

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_schema: Mapping[str, Any],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> ModelReply:
        if self.closed:
            raise RuntimeError("Brief model is closed")
        instructions = system_prompt + "\nReturn a JSON object matching this schema:\n" + dump(response_schema)
        host = self._host.get()
        if host is not None:
            limit = _host_limit(response_schema.get("title", ""), instructions, user_prompt)
            if limit is not None:
                return await self._host_complete(
                    host,
                    instructions,
                    user_prompt,
                    response_schema,
                    min(limit, max_output_tokens, host.info.max_output_tokens),
                    min(timeout_seconds, 30),
                )
        return await self._profile_complete(
            instructions, user_prompt, response_schema, max_output_tokens, timeout_seconds
        )

    async def _host_complete(
        self,
        host: Model,
        instructions: str,
        prompt: str,
        schema: Mapping[str, Any],
        cap: int,
        timeout: float,
    ) -> ModelReply:
        # The public extension model is text-only. Keep the schema and data in
        # one request, and let Brief validate the result just as on the long path.
        message = ModelMessage("user", instructions + "\n\n" + prompt)
        diagnostics = self.diagnostics
        call_id = None
        if diagnostics is not None:
            call_id = diagnostics.begin(
                transport="ctx.model",
                message_role="user",
                model=host.info.model_id,
                provider=host.info.provider,
                system_prompt=instructions,
                user_prompt=prompt,
                response_schema=dict(schema),
                max_output_tokens=cap,
                timeout_seconds=timeout,
            )
        try:
            result = await host.complete([message], max_output_tokens=cap, timeout=timeout)
        except BaseException as exc:
            if diagnostics is not None and call_id is not None:
                diagnostics.response(call_id, stage="request", error_type=type(exc).__name__)
            raise
        usage = None
        if result.usage:
            usage = {
                "input_token_count": result.usage.input_tokens,
                "output_token_count": result.usage.output_tokens,
                "total_token_count": result.usage.total_tokens,
            }
        if diagnostics is not None and call_id is not None:
            diagnostics.response(
                call_id,
                stage="response",
                text=result.text,
                finish_reason="length" if result.truncated else "stop",
                usage=usage or {},
            )
        if result.truncated:
            raise ModelCallError("truncated")
        if not result.text.strip():
            raise ModelCallError("empty")
        # iCode already attributed this call to the extension and its usage ledger.
        return ModelReply(result.text, usage)

    async def _profile_complete(
        self,
        instructions: str,
        user_prompt: str,
        response_schema: Mapping[str, Any],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> ModelReply:
        options = deepcopy(effective_chat_options(self.profile) or {})
        # Keep the selected provider's routing, headers and credentials. Only
        # maintenance-specific output controls differ from the main request.
        for key in ("tools", "tool_choice", "max_completion_tokens", "max_output_tokens", "reasoning_effort"):
            options.pop(key, None)
        options.update(max_tokens=max_output_tokens, temperature=0, response_format={"type": "json_object"})
        extra = options["extra_body"] = dict(options.get("extra_body") or {})
        if "openrouter.ai" in self.profile.base_url:
            extra["reasoning"] = {"enabled": False}
        elif self.profile.provider == "deepseek-openai":
            extra["thinking"] = {"type": "disabled"}
        messages = [
            Message("system", [instructions]),
            Message("user", [user_prompt]),
        ]
        call_id = (
            self.diagnostics.begin(
                transport="selected_profile",
                model=self.profile.model_id,
                provider=self.profile.provider,
                system_prompt=messages[0].text,
                user_prompt=user_prompt,
                response_schema=dict(response_schema),
                max_output_tokens=max_output_tokens,
                timeout_seconds=timeout_seconds,
                temperature=0,
                response_format=options["response_format"],
            )
            if self.diagnostics is not None
            else None
        )
        try:
            async with self.lock:
                if self.closed:
                    raise RuntimeError("Brief model is closed")
                if self.client is None:
                    self.client = await create_client(self.profile)
            with side_call_scope("brief_maintenance"):
                async with asyncio.timeout(timeout_seconds):
                    response = await get_final_response(self.client, messages, stream=False, options=options)
        except BaseException as exc:
            if call_id is not None:
                self.diagnostics.response(
                    call_id, stage="request", error_type=type(exc).__name__, error_message=str(exc)
                )
            raise
        if call_id is not None:
            self.diagnostics.response(
                call_id,
                stage="response",
                text=response.text,
                finish_reason=response.finish_reason,
                usage=dict(response.usage_details or {}),
            )
        if self.report_usage and response.usage_details:
            self.report_usage(response.usage_details)
        if response.finish_reason == "length":
            raise ModelCallError("truncated")
        if response.finish_reason != "stop" or not response.text:
            raise RuntimeError("Brief maintenance response incomplete")
        return ModelReply(response.text, response.usage_details)

    async def aclose(self) -> None:
        async with self.lock:
            self.closed = True
            if self.client is not None:
                await self.client.aclose()
                self.client = None
