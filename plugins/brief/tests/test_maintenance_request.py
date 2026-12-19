# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""The options a maintenance request carries on each kind of model profile."""

# ruff: noqa: S101 - pytest assertions in the standalone plugin test directory.

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from plugins.brief.scripts.brief.adapters import model as model_module
from plugins.brief.scripts.brief.adapters.model import SelectedModel, maintenance_options

from chrys.kernel import Message
from chrys.service.llm.anthropic_messages.request import build_request
from chrys.service.profiles.models.schema import ModelProfile

_SCHEMA = {"title": "ClaimMaintenanceDelta", "type": "object"}


def _profile(provider="openai", base_url="https://api.openai.com/v1", **options):
    return ModelProfile(
        id="p1",
        name="p1",
        provider=provider,
        model_id="m1",
        base_url=base_url,
        api_key="unused",
        chat_options=json.dumps(options) if options else "",
    )


def _rejection(status=400):
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"))
    error = openai.BadRequestError if status == 400 else openai.InternalServerError
    return error("Unsupported value: 'temperature'", response=response, body=None)


class Endpoint:
    """Stands in for the host's one-shot request: records each request's options."""

    def __init__(self, *, refuses=lambda options: None, text='{"ok":true}'):
        self.requests = []
        self.refuses = refuses
        self.text = text

    async def create_client(self, profile):
        return object()

    async def get_final_response(self, client, messages, *, stream, options):
        self.requests.append(dict(options))
        if (error := self.refuses(options)) is not None:
            raise error
        return SimpleNamespace(text=self.text, finish_reason="stop", usage_details=None)


def _model(monkeypatch, profile, endpoint):
    monkeypatch.setattr(model_module, "create_client", endpoint.create_client)
    monkeypatch.setattr(model_module, "get_final_response", endpoint.get_final_response)
    return SelectedModel(profile)


async def _complete(model):
    return await model.complete(
        system_prompt="s", user_prompt="u", response_schema=_SCHEMA, max_output_tokens=4096, timeout_seconds=30
    )


def test_openai_compatible_profile_gets_json_mode_and_zero_temperature():
    options = maintenance_options(_profile(reasoning_effort="high", tools=[{"type": "x"}]), 4096)

    assert options == {
        "max_tokens": 4096,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "extra_body": {},
    }


def test_openrouter_and_deepseek_profiles_switch_reasoning_off():
    openrouter = maintenance_options(_profile(base_url="https://openrouter.ai/api/v1"), 4096)
    deepseek = maintenance_options(_profile(provider="deepseek-openai", base_url="https://api.deepseek.com"), 4096)

    assert openrouter["extra_body"] == {"reasoning": {"enabled": False}}
    assert deepseek["extra_body"] == {"thinking": {"type": "disabled"}}


def test_anthropic_profile_sends_no_schema_temperature_or_thinking():
    profile = _profile(
        provider="anthropic",
        base_url="https://api.anthropic.com",
        thinking={"type": "enabled", "budget_tokens": 32000},
    )

    options = maintenance_options(profile, 4096)

    assert options == {"max_tokens": 4096}
    # Through the host's own builder: JSON mode would become output_config.format.schema={"type": "json_object"}.
    built = build_request(
        [Message("system", ["s"]), Message("user", ["u"])],
        options,
        {},
        model=profile.model_id,
        base_url=profile.base_url,
        default_headers={},
    ).request
    assert not {"output_config", "temperature", "thinking"} & built.keys()
    assert built["max_tokens"] == 4096


async def test_refused_json_mode_is_asked_again_with_the_profile_options(monkeypatch):
    endpoint = Endpoint(refuses=lambda options: _rejection() if "temperature" in options else None)
    model = _model(monkeypatch, _profile(), endpoint)

    reply = await _complete(model)

    assert reply.text == '{"ok":true}'
    assert [sorted(request) for request in endpoint.requests] == [
        ["extra_body", "max_tokens", "response_format", "temperature"],
        ["extra_body", "max_tokens"],
    ]
    # The endpoint's answer is remembered: the next call does not pay for the refusal again.
    await _complete(model)
    assert len(endpoint.requests) == 3
    assert "temperature" not in endpoint.requests[2]


async def test_server_error_is_not_asked_again(monkeypatch):
    endpoint = Endpoint(refuses=lambda options: _rejection(500))
    model = _model(monkeypatch, _profile(), endpoint)

    with pytest.raises(openai.InternalServerError):
        await _complete(model)

    assert len(endpoint.requests) == 1


async def test_refusal_on_anthropic_has_no_second_request(monkeypatch):
    endpoint = Endpoint(refuses=lambda options: _rejection())
    model = _model(monkeypatch, _profile(provider="anthropic", base_url="https://api.anthropic.com"), endpoint)

    with pytest.raises(openai.BadRequestError):
        await _complete(model)

    assert len(endpoint.requests) == 1


async def test_fenced_reply_without_json_mode_is_unwrapped(monkeypatch):
    endpoint = Endpoint(text='```json\n{"ok":true}\n```')
    model = _model(monkeypatch, _profile(provider="anthropic", base_url="https://api.anthropic.com"), endpoint)

    assert (await _complete(model)).text == '{"ok":true}'


async def test_reply_under_json_mode_is_passed_through(monkeypatch):
    endpoint = Endpoint(text='```json\n{"ok":true}\n```')
    model = _model(monkeypatch, _profile(), endpoint)

    assert (await _complete(model)).text == '```json\n{"ok":true}\n```'
