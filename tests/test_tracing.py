"""Tracing to Phoenix (config/tracing.py): off by default, and when on, every agent run's model and
tool calls are spans tagged with the message and agent.

No network and no API key: spans go to an in-memory exporter, and a scripted model stands in for Claude.
"""

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from config import tracing
from tests.fakes import ai, call
from tests.test_factory import TRIAGE_JSON, build, db, prompt, run  # noqa: F401  (fixtures)


@pytest.fixture
def spans():
    """Tracing on with an in-memory exporter; off again afterwards."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    assert tracing.setup_tracing(tracer_provider=provider)
    yield exporter
    tracing.stop_tracing()


def kind(span) -> str:
    return span.attributes.get("openinference.span.kind", "")


def test_off_without_an_endpoint(monkeypatch):
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "")
    assert tracing.setup_tracing() is False
    assert not tracing.tracing_enabled()
    with tracing.trace_attributes(1, "triage"):   # a no-op when off
        pass


def test_endpoint_from_env_and_admin_secret_as_key(monkeypatch):
    """With the endpoint set, it registers with Phoenix over HTTP; PHOENIX_ADMIN_SECRET is the key
    when PHOENIX_API_KEY isn't set."""
    import phoenix.otel

    seen = {}

    def fake_register(**kw):
        seen.update(kw)
        return TracerProvider()

    monkeypatch.setattr(phoenix.otel, "register", fake_register)
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "http://phoenix:6006/v1/traces")
    monkeypatch.delenv("PHOENIX_API_KEY", raising=False)
    monkeypatch.setenv("PHOENIX_ADMIN_SECRET", "admin-secret-for-test-0123456789abcdef")
    try:
        assert tracing.setup_tracing() is True
        assert tracing.setup_tracing() is True                       # once per process
    finally:
        tracing.stop_tracing()
    assert seen["endpoint"] == "http://phoenix:6006/v1/traces" and seen["protocol"] == "http/protobuf"
    assert seen["api_key"] == "admin-secret-for-test-0123456789abcdef"
    assert seen["project_name"] == "uc-journal-assistant" and seen["batch"] is True
    assert seen["set_global_tracer_provider"] is False   # else the Anthropic SDK and FastAPI add spans


def test_a_broken_setup_leaves_tracing_off(monkeypatch):
    import phoenix.otel

    def broken(**kw):
        raise RuntimeError("no collector")

    monkeypatch.setattr(phoenix.otel, "register", broken)
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "http://phoenix:6006/v1/traces")
    assert tracing.setup_tracing() is False
    assert not tracing.tracing_enabled()


def test_agent_run_is_traced_with_message_and_agent(db, prompt, spans):
    path, msg = db
    script = [ai(tool_calls=[call("read_message", {"message_id": msg})]), ai(TRIAGE_JSON)]
    pool, sp, _ = build(db, prompt, script)
    out = run(pool, sp, msg)
    assert out.result.issues[0].type == "payment_query"

    done = spans.get_finished_spans()
    llm = [s for s in done if kind(s) == "LLM"]
    tools = [s for s in done if kind(s) == "TOOL"]
    assert len(llm) == 2, [s.name for s in done]                  # two model calls, one span each
    assert [s.name for s in tools] == ["read_message"]
    for s in llm + tools:
        assert s.attributes["session.id"] == str(msg)
        assert "triage" in s.attributes["tag.tags"]
        assert '"agent": "triage"' in s.attributes["metadata"]
        assert s.end_time >= s.start_time                         # the call's duration
    assert llm[0].attributes["llm.token_count.prompt"] == 1000     # the scripted model's usage (fakes.ai)
    assert llm[0].attributes["llm.token_count.completion"] == 200
    assert tools[0].attributes.get("input.value")                  # the tool's input is recorded

    # the model calls sit inside the agent run's trace
    assert len({s.context.trace_id for s in llm + tools}) == 1


def test_case_token_is_not_in_any_span(db, prompt, spans):
    """The token goes in MCP headers only: it must not show up in the traces either."""
    path, msg = db
    script = [ai(tool_calls=[call("read_message", {"message_id": msg})]), ai(TRIAGE_JSON)]
    pool, sp, _ = build(db, prompt, script)
    run(pool, sp, msg)
    from data.db import connect

    conn = connect(path)
    token = conn.execute("SELECT token FROM case_tokens ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    conn.close()
    text = " ".join(str(v) for s in spans.get_finished_spans() for v in s.attributes.values())
    assert token and token not in text
