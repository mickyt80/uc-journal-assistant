"""Day 2 step 2: the agent factory and cost tracker.

No API key and no network: a scripted fake model stands in for Claude, and fake tools stand in for
the MCP server (except the last test, which uses the real server over HTTP).
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from agents import factory as f
from tests.fakes import ScriptedModel, ai, call
from agents.cost_tracker import ModelCall, PRICES, UNKNOWN_PRICE, price_for
from agents.schemas import TriageResult
from data.db import connect
from data.seed import seed
from mcp_server.guards import TOKEN_HEADER

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TRIAGE_JSON = json.dumps({"issues": [{"type": "payment_query", "summary": "Asks why payment changed.",
                                      "quoted_span": "why is my payment lower", "vulnerability": False,
                                      "confidence": 0.9}]})


# ── Fakes ──────────────────────────────────────────────────────────────────────

@tool
def read_message(message_id: int) -> str:
    """Read the message."""
    return json.dumps({"message_id": message_id, "body": "why is my payment lower"})


@tool
def read_claimant_summary(claimant_id: int) -> str:
    """Read the claimant summary."""
    return json.dumps({"claimant_id": claimant_id})


@tool
def read_statements(claimant_id: int) -> str:
    """Read statements."""
    return "{}"


@tool
def calculate_award(claimant_id: int) -> str:
    """Calculate."""
    return "{}"


@tool
def propose_change(claimant_id: int, field: str, new_value: str) -> str:
    """Propose a change."""
    return "{}"


SERVER_TOOLS = [read_message, read_claimant_summary, read_statements, calculate_award, propose_change]


def fake_loader(tools=SERVER_TOOLS, seen_headers: list | None = None):
    async def load(url, headers):
        if seen_headers is not None:
            seen_headers.append(headers)
        return list(tools)
    return load


# ── Fixtures ───────────────────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path):
    path = seed(tmp_path / "factory.db")
    conn = connect(path)
    msg = conn.execute("INSERT INTO journal_messages (claimant_id, direction, body, created_at) "
                       "VALUES (1, 'in', 'why is my payment lower', '2026-12-10T09:00:00')").lastrowid
    conn.commit()
    conn.close()
    return path, msg


@pytest.fixture
def prompt(tmp_path, monkeypatch):
    """A prompt file inside the project is needed by the spec; use a temporary one."""
    p = PROJECT_ROOT / "agents" / "prompts" / "_test.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text("You are a test agent.")
    yield "agents/prompts/_test.md"
    p.unlink(missing_ok=True)


def spec(prompt, **kw):
    base = dict(name="triage", prompt_file=prompt,
                mcp_tools=frozenset({"read_message", "read_claimant_summary"}),
                output=TriageResult, effort="low", max_tool_calls=4)
    return f.AgentSpec(**(base | kw))


def runs(path) -> list[dict]:
    conn = connect(path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM agent_runs ORDER BY id")]
    conn.close()
    return rows


def build(db, prompt, script, loader=None, **kw):
    path, msg = db
    model = ScriptedModel(script=script, **{k: kw.pop(k) for k in ("delay",) if k in kw})
    runner = asyncio.run(f.build_agent(spec(prompt, **kw), msg, 1, db_path=path, model=model,
                                       tool_loader=loader or fake_loader()))
    return runner, model


# ── AgentSpec ──────────────────────────────────────────────────────────────────

def test_spec_rejects_tool_outside_server_allowlist(prompt):
    with pytest.raises(ValueError, match="may not have tools"):
        spec(prompt, mcp_tools=frozenset({"read_message", "propose_change"}))


def test_spec_rejects_unknown_agent(prompt):
    with pytest.raises(ValueError, match="unknown agent"):
        spec(prompt, name="boss")


def test_spec_rejects_zero_limits(prompt):
    with pytest.raises(ValueError):
        spec(prompt, max_tool_calls=0)


# ── Building: tools and token ──────────────────────────────────────────────────

def test_agent_sees_only_its_allowed_tools(db, prompt):
    runner, model = build(db, prompt, [ai(TRIAGE_JSON)])
    assert sorted(runner.tool_names) == ["read_claimant_summary", "read_message"]
    asyncio.run(runner.run("Triage message."))
    assert sorted(model.bound_tools) == ["read_claimant_summary", "read_message"]


def test_missing_allowed_tool_fails_loudly(db, prompt):
    with pytest.raises(f.AgentRunError) as e:
        build(db, prompt, [], loader=fake_loader([read_message]))
    assert e.value.kind == "config" and "read_claimant_summary" in e.value.detail


def test_wrong_claimant_for_message(db, prompt):
    path, msg = db
    with pytest.raises(f.AgentRunError) as e:
        asyncio.run(f.build_agent(spec(prompt), msg, 2, db_path=path, model=ScriptedModel(script=[]),
                                  tool_loader=fake_loader()))
    assert e.value.kind == "config"


def test_server_unreachable_is_tool_error(db, prompt):
    async def down(url, headers):
        raise ConnectionError("refused")
    with pytest.raises(f.AgentRunError) as e:
        build(db, prompt, [], loader=down)
    assert e.value.kind == "tool"


def test_missing_prompt_file(db, prompt):
    with pytest.raises(f.AgentRunError) as e:
        build(db, prompt, [], prompt_file="agents/prompts/nope.md")
    assert e.value.kind == "config"


def test_token_in_headers_not_in_model_input(db, prompt):
    path, msg = db
    headers: list = []
    runner, model = build(db, prompt, [ai(TRIAGE_JSON)], loader=fake_loader(seen_headers=headers))
    asyncio.run(runner.run("Triage message."))
    token = headers[0][TOKEN_HEADER]
    conn = connect(path)
    row = conn.execute("SELECT * FROM case_tokens WHERE token = ?", (token,)).fetchone()
    conn.close()
    assert row["agent"] == "triage" and row["message_id"] == msg and row["claimant_id"] == 1
    minutes = (datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"])).seconds / 60
    assert minutes == 15
    seen_text = json.dumps([[m.content for m in msgs] for msgs in model.seen])
    assert token not in seen_text


# ── Running: success and cost ──────────────────────────────────────────────────

def test_successful_run_with_tool_calls(db, prompt):
    path, msg = db
    script = [ai(tool_calls=[call("read_message", {"message_id": msg})]),
              ai(tool_calls=[call("read_claimant_summary", {"claimant_id": 1})]),
              ai(TRIAGE_JSON)]
    runner, _ = build(db, prompt, script)
    result = asyncio.run(runner.run("Triage message."))
    assert isinstance(result, TriageResult) and result.issues[0].type == "payment_query"
    assert [t.name for t in runner.last_tool_calls] == ["read_message", "read_claimant_summary"]
    assert runner.last_tool_calls[0].json()["body"] == "why is my payment lower"

    [row] = runs(path)
    assert row["agent"] == "triage" and row["outcome"] == "answered" and row["effort"] == "low"
    assert row["message_id"] == msg and row["model"] == "claude-opus-5-5"
    assert row["input_tokens"] == 3000 and row["output_tokens"] == 600
    assert row["cost_usd"] == pytest.approx((3000 * 4 + 600 * 20) / 1e6)
    assert json.loads(row["tool_calls"]) == ["read_message", "read_claimant_summary"]
    assert row["latency_ms"] >= 0


# ── Running: every failure becomes AgentRunError, and is still recorded ─────────

def test_refusal(db, prompt):
    path, _ = db
    runner, _ = build(db, prompt, [ai("", stop_reason="refusal")])
    with pytest.raises(f.AgentRunError) as e:
        asyncio.run(runner.run("Triage message."))
    assert e.value.kind == "refusal"
    assert runs(path)[0]["outcome"] == "refused" and runs(path)[0]["input_tokens"] == 1000


@pytest.mark.parametrize("text", ["not json", json.dumps({"issues": []}),
                                  json.dumps({"issues": [{"type": "rent"}]})])
def test_output_not_fitting_schema(db, prompt, text):
    path, _ = db
    runner, _ = build(db, prompt, [ai(text)])
    with pytest.raises(f.AgentRunError) as e:
        asyncio.run(runner.run("Triage message."))
    assert e.value.kind == "schema"
    assert runs(path)[0]["outcome"] == "failed"


def test_tool_call_limit(db, prompt):
    path, msg = db
    script = [ai(tool_calls=[call("read_message", {"message_id": msg}, i)]) for i in range(5)] + [ai(TRIAGE_JSON)]
    runner, _ = build(db, prompt, script, max_tool_calls=2)
    with pytest.raises(f.AgentRunError) as e:
        asyncio.run(runner.run("Triage message."))
    assert e.value.kind == "limit"
    assert runs(path)[0]["outcome"] == "failed"


def test_model_call_limit(db, prompt):
    path, msg = db
    script = [ai(tool_calls=[call("read_message", {"message_id": msg}, i)]) for i in range(5)] + [ai(TRIAGE_JSON)]
    runner, _ = build(db, prompt, script, max_tool_calls=10, max_model_calls=2)
    with pytest.raises(f.AgentRunError) as e:
        asyncio.run(runner.run("Triage message."))
    assert e.value.kind == "limit"


def test_timeout(db, prompt):
    path, _ = db
    runner, _ = build(db, prompt, [ai(TRIAGE_JSON)], delay=1.0, timeout_s=0.1)
    with pytest.raises(f.AgentRunError) as e:
        asyncio.run(runner.run("Triage message."))
    assert e.value.kind == "timeout"
    assert runs(path)[0]["outcome"] == "failed"


def test_fallback_model_recorded(db, prompt):
    path, msg = db
    script = [ai(tool_calls=[call("read_message", {"message_id": msg})]),
              ai(TRIAGE_JSON, model="claude-opus-5")]
    runner, _ = build(db, prompt, script)
    asyncio.run(runner.run("Triage message."))
    row = runs(path)[0]
    assert row["model"] == "claude-opus-5-5,claude-opus-5"
    assert row["cost_usd"] == pytest.approx((1000 * 4 + 200 * 20 + 1000 * 5 + 200 * 25) / 1e6)


# ── Cost tracker ───────────────────────────────────────────────────────────────

def test_cached_tokens_priced_separately():
    c = ModelCall("claude-opus-5-5", input_tokens=10_000, output_tokens=1000, cache_read=6000, cache_write=2000)
    assert c.cost_usd == pytest.approx((2000 * 4 + 6000 * 0.20 + 2000 * 5 + 1000 * 20) / 1e6)


def test_unknown_model_priced_at_highest():
    assert price_for("claude-something-new") == UNKNOWN_PRICE
    assert UNKNOWN_PRICE.output == max(p.output for p in PRICES.values())
    assert price_for("claude-opus-5-5") == PRICES["claude-opus-5-5"]


# ── The real model client (offline: request payload only) ──────────────────────

def test_real_model_request_payload(prompt, monkeypatch):
    from langchain.agents.structured_output import ProviderStrategy
    from langchain_core.messages import HumanMessage

    monkeypatch.setattr(f, "settings", replace(f.settings, anthropic_api_key="offline"))
    model = f.make_model(spec(prompt, effort="medium"))
    bound = model.bind_tools([read_message], **ProviderStrategy(TriageResult).to_model_kwargs())
    payload = model._get_request_payload([HumanMessage("hi")], **bound.kwargs)
    assert payload["model"] == "claude-opus-5-5"
    assert payload["output_config"]["effort"] == "medium"
    assert payload["output_config"]["format"]["type"] == "json_schema"
    assert payload.get("tool_choice") in (None, {"type": "auto"})  # never forced on Opus 5.5
    assert [t["name"] for t in payload["tools"]] == ["read_message"]
    assert payload["fallbacks"] == "default" and f.FALLBACK_BETA in payload["betas"]


def test_no_api_key_is_config_error(prompt, monkeypatch):
    monkeypatch.setattr(f, "settings", replace(f.settings, anthropic_api_key=None))
    with pytest.raises(f.AgentRunError) as e:
        f.make_model(spec(prompt))
    assert e.value.kind == "config"


# ── With the real MCP server over HTTP ─────────────────────────────────────────

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_real_server_tools_filtered_and_token_works(db, prompt):
    check = subprocess.run([sys.executable, "-c", "import mcp_server.server"], cwd=PROJECT_ROOT,
                           capture_output=True, text=True)
    if check.returncode != 0:
        pytest.skip("mcp_server/server.py does not import: " + check.stderr.strip().splitlines()[-1])
    path, msg = db
    port = _free_port()
    server = subprocess.Popen([sys.executable, "-m", "mcp_server.server"], cwd=PROJECT_ROOT,
                              env={**os.environ, "UCJ_DB_PATH": str(path), "MCP_SERVER_PORT": str(port)},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
                break
            except OSError:
                time.sleep(0.1)
        script = [ai(tool_calls=[call("read_message", {"message_id": msg})]), ai(TRIAGE_JSON)]
        model = ScriptedModel(script=script)
        runner = asyncio.run(f.build_agent(spec(prompt), msg, 1, db_path=path, model=model,
                                           mcp_url=f"http://127.0.0.1:{port}/mcp"))
        assert sorted(runner.tool_names) == ["read_claimant_summary", "read_message"]
        asyncio.run(runner.run("Triage message."))
        [tc] = runner.last_tool_calls
        assert not tc.error and "why is my payment lower" in tc.output
    finally:
        server.terminate()
        server.wait(timeout=10)
