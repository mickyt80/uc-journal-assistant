"""Spike for BUILD-ONCE-PLAN.md step 1: can one agent, built once, send a different case token on
each run?

The design: load the MCP tools once with no token, and add the token to each tool call with a
tool call interceptor that reads it from the run's `context`. This checks:

  A. the interceptor sees `request.runtime.context`, and it is the object passed to ainvoke;
  B. two runs of the same agent at the same time each send only their own token (50 rounds);
  C. a run with no context is refused before any HTTP call (fail closed);
  D. what the agent sees when the interceptor refuses (exception, or an error tool result).

Starts the spike echo server (spike/mcp_spike_server.py) itself. No API key: a tiny fake model
calls `whoami` once, then answers with what the tool returned.

Run:  python spike/spike_interceptor.py
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_mcp_adapters.client import MultiServerMCPClient

ROOT = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8766/mcp"


@dataclass(frozen=True)
class Ctx:
    token: str


class EchoModel(BaseChatModel):
    """Calls whoami once, then answers with the tool's output."""

    @property
    def _llm_type(self) -> str:
        return "echo"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        done = [m for m in messages if isinstance(m, ToolMessage)]
        if not done:
            msg = AIMessage(content="", tool_calls=[{"name": "whoami", "args": {}, "id": f"c{time.time_ns()}",
                                                     "type": "tool_call"}])
        else:
            content = done[-1].content
            if isinstance(content, list):  # content blocks
                content = next(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text")
            msg = AIMessage(content=str(content))
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        await asyncio.sleep(0.001)  # let the two runs interleave
        return self._generate(messages, stop, run_manager, **kwargs)


seen_context_types: set[str] = set()
http_calls = 0


async def token_interceptor(request, handler):
    global http_calls
    ctx = getattr(request.runtime, "context", None)
    seen_context_types.add(type(ctx).__name__)
    if not isinstance(ctx, Ctx) or not ctx.token:
        raise PermissionError("no case token in the run context")
    http_calls += 1
    return await handler(request.override(headers={"X-Case-Token": ctx.token}))


def token_seen(result: dict) -> str | None:
    text = result["messages"][-1].content
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return None
    return payload.get("case_token")


async def main() -> int:
    ok = True
    client = MultiServerMCPClient({"uc": {"transport": "streamable_http", "url": URL}},
                                  tool_interceptors=[token_interceptor])
    tools = await client.get_tools()  # loaded once, no token
    agent = create_agent(EchoModel(), tools=tools, context_schema=Ctx)  # built once

    # A
    out = await agent.ainvoke({"messages": [("user", "who am I?")]}, context=Ctx("case-A0"))
    a_ok = token_seen(out) == "case-A0" and seen_context_types == {"Ctx"}
    print(f"A  runtime.context reaches the interceptor: types seen {sorted(seen_context_types)}, "
          f"token echoed {token_seen(out)!r}  {'OK' if a_ok else 'FAIL'}")
    ok &= a_ok

    # B
    mixups = 0
    start = time.perf_counter()
    for i in range(50):
        a, b = f"case-A{i}", f"case-B{i}"
        ra, rb = await asyncio.gather(
            agent.ainvoke({"messages": [("user", "q")]}, context=Ctx(a)),
            agent.ainvoke({"messages": [("user", "q")]}, context=Ctx(b)))
        mixups += (token_seen(ra) != a) + (token_seen(rb) != b)
    ms = (time.perf_counter() - start) * 1000 / 100
    print(f"B  100 concurrent runs on one agent: {mixups} token mix-ups ({ms:.0f} ms per run)  "
          f"{'OK' if mixups == 0 else 'FAIL'}")
    ok &= mixups == 0

    # C + D
    before = http_calls
    try:
        out = await agent.ainvoke({"messages": [("user", "q")]})
        last_tool = next(m for m in reversed(out["messages"]) if isinstance(m, ToolMessage))
        what = f"error tool result: {str(last_tool.content)[:80]!r}"
    except Exception as e:  # noqa: BLE001
        what = f"exception {type(e).__name__}: {e}"
    c_ok = http_calls == before
    print(f"C  no context: HTTP calls made {http_calls - before}  {'OK' if c_ok else 'FAIL'}")
    print(f"D  the agent got: {what}")
    ok &= c_ok
    return 0 if ok else 1


def wait_for(port: int) -> None:
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            return
        except OSError:
            time.sleep(0.1)
    raise SystemExit("spike server did not start")


if __name__ == "__main__":
    server = subprocess.Popen([sys.executable, str(ROOT / "spike" / "mcp_spike_server.py")],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(8766)
        code = asyncio.run(main())
    finally:
        server.terminate()
        server.wait(timeout=10)
    sys.exit(code)
