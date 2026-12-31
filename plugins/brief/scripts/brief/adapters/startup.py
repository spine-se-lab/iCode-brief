# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bind either Brief entry to the verified session model."""

# ruff: noqa: TID252 - iCode chooses the package name when loading a plugin.

from __future__ import annotations

import logging

from chrys.extensions import ToolContext
from chrys.service.profiles.models.schema import ModelProfile

from ..implementation.model_calls.policy import ModelCallError
from .model import SelectedModel
from .routing import maintenance_profile
from .session.tool_session import ToolBrief, open_runtime

logger = logging.getLogger(__name__)


class PausedModel(SelectedModel):
    """Keep local records available without opening any model transport."""

    maintenance_notice = (
        "Brief maintenance paused. Check the session model or set a valid profile ID "
        "in Brief's maintenance-profile.txt and restart iCode."
    )

    reason = "maintenance_profile_required"

    async def complete(self, **request):
        raise ModelCallError(self.reason)


class ProfileModel(SelectedModel):
    """Send every request on the selected profile, including short checks."""

    async def complete(self, **request):
        with self.bind(None):
            return await super().complete(**request)


async def start(ctx: ToolContext):
    return await start_session(ctx, extension_id="brief")


async def start_session(ctx: ToolContext, *, extension_id: str):
    runtime = await open_runtime(ctx)
    if isinstance(runtime, ToolBrief):
        try:
            profile = maintenance_profile(ctx, runtime)
        except Exception as exc:  # An unavailable host adapter must not block the main session.
            logger.warning(
                "Brief maintenance paused (%s). Check the session model or maintenance-profile.txt.",
                type(exc).__name__,
            )
            paused = ModelProfile(id="unconfigured", name="Brief maintenance paused", provider="unavailable")
            await runtime.attach(paused, model_factory=PausedModel, extension_id=extension_id)
        else:
            await runtime.attach(profile, model_factory=ProfileModel, extension_id=extension_id)
        # Only native keyed updates have a reliable receipt on the stock host.
        runtime.delivery.mode = "injection"
        runtime.gate.standalone = True
    return runtime
