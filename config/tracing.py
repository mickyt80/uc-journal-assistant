"""Tracing to Arize Phoenix: every graph run, agent run, model call and tool call as one trace.

Off unless PHOENIX_COLLECTOR_ENDPOINT is set (tests and CI leave it unset, so nothing changes there).
When it is set, `setup_tracing()` points OpenTelemetry at Phoenix and turns on OpenInference's
LangChain instrumentation, which records LangGraph and LangChain runs through their callbacks:
the time, tokens and stop reason of each model call, and each tool call with its result.

    PHOENIX_COLLECTOR_ENDPOINT  http://phoenix:6006/v1/traces (Compose) or http://localhost:6006/v1/traces
    PHOENIX_API_KEY             a Phoenix API key; if unset, PHOENIX_ADMIN_SECRET is used (Phoenix
                                accepts it as a bearer token). Phoenix 23 has authentication on.
    PHOENIX_PROJECT_NAME        default uc-journal-assistant
    OPENINFERENCE_HIDE_INPUTS / OPENINFERENCE_HIDE_OUTPUTS  true: keep prompt and reply text out of
                                the traces (times, tokens and tool names are still recorded)

What the traces hold: what the model sees, which is the masked message (mcp_server/redact.py) and
the reduced claimant summary, plus tool results. They stay in the Phoenix container's volume.

`trace_attributes(message_id, agent)` groups spans by message: the session id is the message ID (the
same as the LangGraph thread ID, which OpenInference also uses as the session, so one message is one
session), with the agent name as a tag and in the metadata, so Phoenix can filter one agent.

The tracer provider is NOT made the global OpenTelemetry provider: the Anthropic SDK and FastAPI emit
their own spans to the global one, which would count every model call twice (as `ChatAnthropic`
and `anthropic.messages.create`) and add a span for every web request.
Tracing never stops a run: a failed setup is logged and the app carries on without it.
"""

from __future__ import annotations

import logging
import os
from contextlib import AbstractContextManager, nullcontext
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_PROJECT = "uc-journal-assistant"

_instrumentor: Any = None   # the LangChainInstrumentor while tracing is on


def tracing_enabled() -> bool:
    return _instrumentor is not None


def setup_tracing(tracer_provider: Any = None) -> bool:
    """Turns tracing on once per process. Returns whether it is on.

    tracer_provider: use this provider instead of one built from the environment (tests pass one
    with an in-memory exporter)."""
    global _instrumentor
    if _instrumentor is not None:
        return True
    if tracer_provider is None:
        endpoint = os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "").strip()
        if not endpoint:
            return False
    try:
        from openinference.instrumentation.langchain import LangChainInstrumentor

        if tracer_provider is None:
            from phoenix.otel import register

            tracer_provider = register(
                endpoint=endpoint, protocol="http/protobuf" if "/v1/traces" in endpoint else None,
                project_name=os.getenv("PHOENIX_PROJECT_NAME") or DEFAULT_PROJECT,
                api_key=os.getenv("PHOENIX_API_KEY") or os.getenv("PHOENIX_ADMIN_SECRET") or None,
                batch=True, verbose=False, set_global_tracer_provider=False)
        instrumentor = LangChainInstrumentor()
        instrumentor.instrument(tracer_provider=tracer_provider)
    except Exception as e:  # noqa: BLE001  tracing is optional: never stop the app for it
        log.warning("tracing to Phoenix is off: %s", e)
        return False
    _instrumentor = instrumentor
    log.info("tracing to Phoenix is on")
    return True


def stop_tracing() -> None:
    """Turns the instrumentation off again (tests)."""
    global _instrumentor
    if _instrumentor is not None:
        _instrumentor.uninstrument()
        _instrumentor = None


def trace_attributes(message_id: int | None, agent: str | None = None) -> AbstractContextManager:
    """Tags every span started inside the block with the message (session) and agent."""
    if _instrumentor is None:
        return nullcontext()
    from openinference.instrumentation import using_attributes

    metadata: dict[str, Any] = {}
    if message_id is not None:
        metadata["message_id"] = message_id
    if agent:
        metadata["agent"] = agent
    return using_attributes(session_id=str(message_id) if message_id is not None else "",
                            metadata=metadata, tags=[agent] if agent else None)
