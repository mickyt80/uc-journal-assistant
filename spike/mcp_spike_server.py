"""Spike Q3 + Q4: a one-tool FastMCP server over streamable HTTP.

The tool echoes back the case token it received in the X-Case-Token HTTP header,
so the client can check that headers reach the tool.

Run:  python spike/mcp_spike_server.py      (listens on http://127.0.0.1:8766/mcp)
"""

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers

PORT = 8766
mcp = FastMCP("spike")


@mcp.tool
def whoami(note: str = "") -> dict:
    """Return the case token this request was sent with."""
    headers = get_http_headers()
    return {"case_token": headers.get("x-case-token"), "note": note}


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=PORT)
