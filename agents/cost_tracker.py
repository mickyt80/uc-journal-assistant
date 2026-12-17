"""Token use, cost and time for every agent run, written to `agent_runs`.

`RunRecorder` is a LangChain callback handler. It is passed in the run's config, so it sees every
model call and every tool call inside the agent, even when the run later fails: a failed run is
still recorded with what it spent.

One `agent_runs` row per agent run (not per model call): the totals of all its model calls, the
names of the tools it called, and the outcome.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import ToolMessage
from langchain_core.outputs import LLMResult


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float  # 5-minute cache write, 1.25 x input


# Anthropic first-party prices, checked on 2026-12-17. A server-side fallback can answer with
# another model, so the likely fallbacks are listed too.
PRICES: dict[str, Price] = {
    "claude-opus-5-5":  Price(4.00, 20.00, 0.20, 5.00),
    "claude-opus-5":    Price(5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-8":  Price(5.00, 25.00, 0.50, 6.25),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01, 0.125),
}
# An unknown model is costed at the highest known price, so cost is never under-reported.
UNKNOWN_PRICE = Price(*(max(getattr(p, f) for p in PRICES.values())
                        for f in ("input", "output", "cache_read", "cache_write")))


def price_for(model: str) -> Price:
    for name, price in PRICES.items():  # also matches dated or suffixed names
        if model == name or model.startswith(name + "-"):
            return price
    return UNKNOWN_PRICE


@dataclass
class ModelCall:
    model: str
    input_tokens: int        # all input, including cached
    output_tokens: int
    cache_read: int = 0
    cache_write: int = 0
    stop_reason: str | None = None

    @property
    def cost_usd(self) -> float:
        p = price_for(self.model)
        fresh = max(self.input_tokens - self.cache_read - self.cache_write, 0)
        return (fresh * p.input + self.cache_read * p.cache_read
                + self.cache_write * p.cache_write + self.output_tokens * p.output) / 1_000_000


@dataclass
class ToolCall:
    name: str
    output: str = ""
    error: bool = False

    def json(self) -> Any:
        """The tool's result parsed as JSON, or None if it isn't JSON."""
        try:
            return json.loads(self.output)
        except (TypeError, ValueError):
            return None


def _text(output: Any) -> tuple[str, bool]:
    """Text of a tool result, and whether it was an error."""
    error = False
    if isinstance(output, ToolMessage):
        error = output.status == "error"
        output = output.content
    if isinstance(output, list):  # content blocks
        output = "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in output)
    return (output if isinstance(output, str) else json.dumps(output, default=str)), error


class RunRecorder(BaseCallbackHandler):
    """Collects every model call and tool call made during one agent run."""

    run_inline = True  # keep calls in order

    def __init__(self) -> None:
        self.model_calls: list[ModelCall] = []
        self.tool_calls: list[ToolCall] = []
        self._open_tools: dict[UUID, ToolCall] = {}

    # model calls
    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for gens in response.generations:
            for gen in gens:
                msg = getattr(gen, "message", None)
                if msg is None:
                    continue
                usage = getattr(msg, "usage_metadata", None) or {}
                details = usage.get("input_token_details") or {}
                meta = getattr(msg, "response_metadata", None) or {}
                self.model_calls.append(ModelCall(
                    model=meta.get("model_name") or meta.get("model") or "unknown",
                    input_tokens=usage.get("input_tokens", 0),
                    output_tokens=usage.get("output_tokens", 0),
                    cache_read=details.get("cache_read", 0) or 0,
                    cache_write=details.get("cache_creation", 0) or 0,
                    stop_reason=meta.get("stop_reason"),
                ))

    # tool calls
    def on_tool_start(self, serialized: dict[str, Any] | None, input_str: str, *,
                      run_id: UUID, **kwargs: Any) -> None:
        name = kwargs.get("name") or (serialized or {}).get("name") or "unknown"
        call = ToolCall(name=name)
        self.tool_calls.append(call)
        self._open_tools[run_id] = call

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        call = self._open_tools.pop(run_id, None)
        if call is not None:
            call.output, call.error = _text(output)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        call = self._open_tools.pop(run_id, None)
        if call is not None:
            call.output, call.error = str(error), True

    # totals
    @property
    def refused(self) -> bool:
        return any(c.stop_reason == "refusal" for c in self.model_calls)

    @property
    def input_tokens(self) -> int:
        return sum(c.input_tokens for c in self.model_calls)

    @property
    def output_tokens(self) -> int:
        return sum(c.output_tokens for c in self.model_calls)

    @property
    def cost_usd(self) -> float:
        return sum(c.cost_usd for c in self.model_calls)

    @property
    def models(self) -> str:
        """Model(s) that answered, in order; more than one means a fallback ran."""
        seen = list(dict.fromkeys(c.model for c in self.model_calls))
        return ",".join(seen) if seen else ""


def record_run(conn: sqlite3.Connection, *, message_id: int | None, agent: str, model: str,
               effort: str | None, recorder: RunRecorder, latency_ms: int, outcome: str) -> int:
    """Write one row to agent_runs and return its id."""
    cur = conn.execute(
        "INSERT INTO agent_runs (message_id, agent, model, effort, input_tokens, output_tokens, "
        "cost_usd, latency_ms, tool_calls, outcome, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (message_id, agent, recorder.models or model, effort, recorder.input_tokens,
         recorder.output_tokens, round(recorder.cost_usd, 6), latency_ms,
         json.dumps([t.name for t in recorder.tool_calls]), outcome,
         datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")),
    )
    conn.commit()
    return cur.lastrowid
