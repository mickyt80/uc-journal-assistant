"""Spike Q3 (MCP tools load over streamable HTTP) and Q4 (custom headers reach the tool).

Needs the spike server running in another terminal:  python spike/mcp_spike_server.py
No API key needed.

Run:  python spike/spike_mcp.py
"""

import asyncio
import json
import time

from langchain_mcp_adapters.client import MultiServerMCPClient

URL = "http://127.0.0.1:8766/mcp"


def client_for(token: str) -> MultiServerMCPClient:
    # Headers are fixed when the client is created: one client per message run.
    return MultiServerMCPClient(
        {"uc": {"transport": "streamable_http", "url": URL, "headers": {"X-Case-Token": token}}}
    )


def result_payload(result) -> dict:
    # Tool results come back as a string or a list of content blocks, depending on version.
    if isinstance(result, list):
        result = next(b["text"] for b in result if isinstance(b, dict) and b.get("type") == "text")
    return json.loads(result) if isinstance(result, str) else result


async def main() -> None:
    # Q3: tools load
    start = time.perf_counter()
    tools = await client_for("case-AAA").get_tools()
    elapsed_ms = (time.perf_counter() - start) * 1000
    print(f"Q3 tools loaded: {[t.name for t in tools]}  ({elapsed_ms:.0f} ms to create client + list)")

    # Q4: header reaches the tool, and two clients keep their own tokens
    for token in ("case-AAA", "case-BBB"):
        tool = next(t for t in await client_for(token).get_tools() if t.name == "whoami")
        payload = result_payload(await tool.ainvoke({"note": "hello"}))
        ok = payload.get("case_token") == token
        print(f"Q4 sent {token} -> tool saw {payload.get('case_token')}  {'OK' if ok else 'FAIL'}")

    # The model cannot pass the token: it is not in the tool's input schema
    print("Q4 tool args the model sees:", list(tools[0].args_schema["properties"]) if isinstance(tools[0].args_schema, dict) else tools[0].args)


if __name__ == "__main__":
    asyncio.run(main())
