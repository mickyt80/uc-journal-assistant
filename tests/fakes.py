"""Test doubles: a scripted chat model instead of Claude, and local tools instead of the MCP server.

The local tools read the test database directly (no guards). They let the graph run end to end with
no network and no API key. The guards are tested on their own in test_server_guards.py.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool

from data.db import connect
from mcp_server.calculator import calculate, circumstances_for, load_rates


def ai(content: str = "", tool_calls=None, stop_reason="end_turn", model="claude-opus-5-5",
       inp=1000, out=200) -> AIMessage:
    return AIMessage(content=content, tool_calls=tool_calls or [],
                     usage_metadata={"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out},
                     response_metadata={"model_name": model, "stop_reason": stop_reason})


_counter = iter(range(10**9))

# What the fake search_guidance returns.
FAKE_CHUNKS = [
    {"id": "uc-what-youll-get#5", "title": "Universal Credit: What you'll get",
     "section": "Extra amounts > If you have a disability or health condition",
     "source_url": "https://www.gov.uk/universal-credit/what-youll-get"},
    {"id": "housing-costs#1", "title": "Housing costs and Universal Credit", "section": "What you can get",
     "source_url": "https://www.gov.uk/housing-and-universal-credit"},
]


def call(name: str, args: dict, _i: int = 0) -> dict:
    return {"name": name, "args": args, "id": f"call_{name}_{next(_counter)}", "type": "tool_call"}


class ScriptedModel(BaseChatModel):
    """Returns the scripted messages in order. Records the tools and messages it was given."""

    script: list[Any]
    delay: float = 0.0
    bound_tools: list[str] = []
    seen: list[Any] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        self.bound_tools = [getattr(t, "name", None) or t.get("name") for t in tools]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        if not self.script:
            raise RuntimeError("scripted model ran out of replies")
        return ChatResult(generations=[ChatGeneration(message=self.script.pop(0))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.delay:
            await asyncio.sleep(self.delay)
        return self._generate(messages, stop, run_manager, **kwargs)


class RunScriptedModel(BaseChatModel):
    """One model for every run of one agent (the pool builds each agent once). Each new run takes
    the next script for that agent from `source`; later calls in the same run continue that script.
    Runs are told apart by the id LangGraph gives their first message, so runs at the same time
    (parallel branches) each keep their own script."""

    source: Any
    agent: str
    active: dict = {}
    bound_tools: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "run-scripted"

    def bind_tools(self, tools, **kwargs):
        self.bound_tools = [getattr(t, "name", None) or t.get("name") for t in tools]
        return self

    def _script_for(self, messages) -> list:
        first = next(m for m in messages if m.type != "system")
        key = first.id or id(first)
        if key not in self.active:
            queue = self.source.scripts[self.agent]
            if not queue:
                raise RuntimeError(f"no script left for the {self.agent} agent")
            self.active[key] = list(queue.pop(0))
        return self.active[key]

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        script = self._script_for(messages)
        if not script:
            raise RuntimeError("scripted model ran out of replies")
        return ChatResult(generations=[ChatGeneration(message=script.pop(0))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop, run_manager, **kwargs)


class Scripts:
    """model_factory for the graph: each agent run takes the next script for that agent's name."""

    def __init__(self, **scripts: list[list[AIMessage]]):
        self.scripts = defaultdict(list, {k: list(v) for k, v in scripts.items()})

    def __call__(self, spec) -> RunScriptedModel:
        return RunScriptedModel(source=self, agent=spec.name)


def local_tools(db_path: str | Path):
    """A tool_loader whose tools read the test database directly."""

    def q(sql, *args):
        conn = connect(db_path)
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def read_message(message_id: int) -> str:
        """Read the message."""
        [row] = q("SELECT id, body FROM journal_messages WHERE id = ?", message_id)
        return json.dumps({"message_id": row["id"], "claimant_data": row["body"]})

    def read_claimant_summary(claimant_id: int) -> str:
        """Read the claimant summary."""
        [row] = q("SELECT id, housing_costs, earnings FROM claimants WHERE id = ?", claimant_id)
        return json.dumps(dict(row))

    def read_statements(claimant_id: int, n: int = 3) -> str:
        """Read statements."""
        rows = q("SELECT * FROM statements WHERE claimant_id = ? ORDER BY period_start DESC LIMIT ?", claimant_id, n)
        return json.dumps({"claimant_id": claimant_id, "statements":
                           [{k: r[k] for k in r.keys() if k not in ("id", "claimant_id")} for r in rows]})

    def calculate_award(claimant_id: int) -> str:
        """Calculate."""
        [c] = q("SELECT * FROM claimants WHERE id = ?", claimant_id)
        [last] = q("SELECT period_end, other_deductions FROM statements WHERE claimant_id = ? "
                   "ORDER BY period_start DESC LIMIT 1", claimant_id)
        on = date.fromisoformat(last["period_end"]) + timedelta(days=1)
        ded = [("other deductions", last["other_deductions"])] if last["other_deductions"] else []
        return json.dumps(calculate(circumstances_for(dict(c), on, ded), load_rates()).as_dict())

    def propose_change(claimant_id: int, field: str, new_value: str, evidence: str | None = None,
                       issue_id: int | None = None) -> str:
        """Propose a change (writes a pending row, like the server; no guards)."""
        conn = connect(db_path)
        try:
            old = conn.execute(f"SELECT {field} FROM claimants WHERE id = ?", (claimant_id,)).fetchone()[0]
            # the server takes the message from the case token; here: the claimant's latest message
            mid = conn.execute("SELECT MAX(id) FROM journal_messages WHERE claimant_id = ? AND direction = 'in'",
                               (claimant_id,)).fetchone()[0]
            cid = conn.execute("INSERT INTO proposed_changes (claimant_id, message_id, issue_id, field, old_value, "
                               "new_value, evidence_required, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, "
                               "'pending', '2026-12-17T00:00:00')", (claimant_id, mid, issue_id, field, str(old),
                                                                    new_value, evidence)).lastrowid
            also = []
            if field == "work_capability":  # like the server: it adds the declared date itself
                did = conn.execute("INSERT INTO proposed_changes (claimant_id, message_id, issue_id, field, old_value, "
                                   "new_value, status, created_at) VALUES (?, ?, ?, 'health_declared_on', NULL, "
                                   "'2026-12-17', 'pending', '2026-12-17T00:00:00')",
                                   (claimant_id, mid, issue_id)).lastrowid
                also.append({"proposed_change_id": did, "field": "health_declared_on", "new_value": "2026-12-17"})
            conn.commit()
        finally:
            conn.close()
        return json.dumps({"proposed_change_id": cid, "status": "pending", "field": field, "old_value": str(old),
                           "new_value": new_value, "evidence_required": evidence, "also_proposed": also})

    def search_guidance(query: str, k: int = 5) -> str:
        """Search the guidance (two fixed chunks)."""
        return json.dumps({"results": [dict(c, text="...", score=0.6) for c in FAKE_CHUNKS]})

    def save_draft(message_id: int, body: str, citations: list[str] | None = None) -> str:
        """Save a draft."""
        conn = connect(db_path)
        try:
            did = conn.execute("INSERT INTO drafts (message_id, body, citations, created_at) VALUES (?, ?, ?, "
                               "'2026-12-17T00:00:00')", (message_id, body, json.dumps(citations or []))).lastrowid
            conn.commit()
        finally:
            conn.close()
        return json.dumps({"draft_id": did})

    tools = [StructuredTool.from_function(f) for f in
             (read_message, read_claimant_summary, read_statements, calculate_award, propose_change,
              search_guidance, save_draft)]

    async def load(url, interceptors):
        return tools
    return load
