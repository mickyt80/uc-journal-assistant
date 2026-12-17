"""Entry point for LangGraph Studio (`langgraph dev`, configured in langgraph.json).

Studio brings its own checkpointer, so the graph is compiled without one here. It uses the settings
in .env: the MCP server must be running, and the message must already be in the journal.
Input in Studio: {"message_id": <id>, "claimant_id": <id>}.
"""

from orchestrator.graph import build_graph
from orchestrator.nodes import Deps

graph = build_graph(Deps.from_settings())
