"""Session point: attach one Compass runtime to a main build (host wiring); the host supplies its existing resources."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from chrys.foundation.models.invocations import InvocationOrigin
    from chrys.kernel import ContextProvider
    from chrys.orchestration.invoker.resources import PreparedAgent
    from chrys.service.profiles.models.schema import ModelProfile
    from chrys.service.tools.packs import ExtensionParts


async def prepare(
    model: ModelProfile,
    extensions: ExtensionParts,
    prepared: PreparedAgent,
    report_usage: Callable[[Mapping[str, Any]], None] | None,
    origin: Callable[[], InvocationOrigin],
    *,
    extension_id: str = "compass",
    model_factory: Callable[..., Any] | None = None,
    delivery_factory: Callable[..., Any] | None = None,
    capture_factory: Callable[..., ContextProvider] | None = None,
) -> ContextProvider:
    """Attach Compass to one main build; the host calls this only when the profile enables it.

    Workspace, session and storage come from the public TurnContext. Cleanup stays
    owned by PreparedAgent, including rollback when any later host-build step fails.
    Child builds do not call this function. The plugin entry passes the model and
    middleware classes the manifest names; omitted ones keep the defaults below.
    """
    from ..middleware.capture import CompassLLMResponseCaptureMiddleware
    from ..middleware.delivery import CompassBriefDeliveryMiddleware
    from ..model import SelectedModel
    from .tool_session import ToolCompass

    if extension_id not in extensions.details:
        raise ValueError("Compass was selected but its extension failed to assemble")
    context = next(context for context in extensions.contexts if context.extension_id == extension_id)
    where = context.turn_context("")
    compass = ToolCompass(
        model, where.cwd, where.session_data_dir, report_usage,
        session_id=where.session_id, extension_id=extension_id,
        model_factory=model_factory or SelectedModel,
        delivery_factory=delivery_factory or CompassBriefDeliveryMiddleware,
    )
    await prepared.own_or_release(compass.aclose)
    extensions.contexts[extensions.contexts.index(context)] = replace(
        context,
        declaration=replace(context.declaration, func=compass.context_callback(context.declaration.func, origin)),
    )
    compass.bind()
    capture = capture_factory or CompassLLMResponseCaptureMiddleware
    return capture(compass.information, origin, delivery=compass.delivery)
