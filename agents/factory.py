"""One place that builds every agent, so every agent gets the same safety setup.

`build_agent(spec, message_id, claimant_id)`:

1. checks the message belongs to the claimant, and issues a case token for this agent and message
   (15 minutes). The token goes in the MCP connection headers; the model never sees it.
2. loads the MCP server's tools and keeps only the agent's allowed names. A missing allowed tool
   is an error: a misconfigured agent fails loudly.
3. builds the agent with `create_agent`: Claude Opus 5.5 at the agent's effort, the system prompt
   from its file, native structured output (`ProviderStrategy`, chosen in the spike: Opus 5.5
   refuses forced tool calls, so `ToolStrategy` can't be used), and tool-call and model-call
   limits.

`AgentRunner.run(instruction)` runs it once and returns the parsed result. Every run, including a
failed one, is recorded in `agent_runs` with tokens, cost, time and the tools it called. Anything
that goes wrong becomes one `AgentRunError`, which the graph routes to a person.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Generic, Literal, TypeVar

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.agents.middleware.tool_call_limit import ToolCallLimitExceededError
from langchain.agents.structured_output import ProviderStrategy, StructuredOutputValidationError
from langchain_core.exceptions import ModelRefusalError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, ValidationError

from agents.cost_tracker import RunRecorder, ToolCall, record_run
from config.settings import PROJECT_ROOT, settings
from data.db import connect
from mcp_server.guards import AGENTS, TOKEN_HEADER, TOOL_ALLOWLIST, issue_case_token

T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium", "high", "xhigh", "max"]
ErrorKind = Literal["refusal", "timeout", "limit", "schema", "tool", "model", "config", "unexpected"]

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
TOKEN_TTL = timedelta(minutes=15)


class AgentRunError(Exception):
    """The one error type the graph sees: the agent didn't produce a usable result.

    kind: refusal (the model declined), timeout, limit (too many tool or model calls),
    schema (output didn't fit), tool (MCP server unreachable or broken), model (API error),
    config (agent set up wrongly), unexpected (anything else).
    """

    def __init__(self, agent: str, kind: ErrorKind, detail: str):
        self.agent, self.kind, self.detail = agent, kind, detail
        super().__init__(f"{agent} agent failed ({kind}): {detail}")


@dataclass(frozen=True)
class AgentSpec(Generic[T]):
    name: str
    prompt_file: str                   # agents/prompts/<name>.md, relative to the project
    mcp_tools: frozenset[str]          # allowed MCP tool names
    output: type[T]
    effort: Effort
    max_tool_calls: int
    max_model_calls: int = 10
    extra_tools: tuple[str, ...] = ()  # names of agent-layer tools, e.g. "ask_guidance"; the tools
                                       # themselves are made per case and passed to build_agent
    model: str = MODEL
    timeout_s: float = 180
    max_tokens: int = 16000
    fallbacks: bool = True             # server-side fallback model if Opus 5.5 declines

    def __post_init__(self) -> None:
        if self.name not in AGENTS:
            raise ValueError(f"unknown agent {self.name!r}")
        beyond = set(self.mcp_tools) - TOOL_ALLOWLIST[self.name]
        if beyond:  # the server would refuse them anyway: catch the mistake here
            raise ValueError(f"{self.name} may not have tools {sorted(beyond)} (see guards.TOOL_ALLOWLIST)")
        if self.max_tool_calls < 1 or self.max_model_calls < 1:
            raise ValueError("limits must be at least 1")

    def system_prompt(self) -> str:
        return (PROJECT_ROOT / self.prompt_file).read_text(encoding="utf-8")


# ── Building blocks (replaceable in tests) ──────────────────────────────────────────────────────

def make_model(spec: AgentSpec) -> BaseChatModel:
    """Claude at the agent's effort. ChatAnthropic adds adaptive thinking itself."""
    from langchain_anthropic import ChatAnthropic

    if not settings.anthropic_api_key:
        raise AgentRunError(spec.name, "config", "ANTHROPIC_API_KEY is not set (add it to .env)")
    extra: dict[str, Any] = {}
    if spec.fallbacks:
        extra = {"betas": [FALLBACK_BETA], "model_kwargs": {"fallbacks": "default"}}
    return ChatAnthropic(model=spec.model, api_key=settings.anthropic_api_key, effort=spec.effort,
                         max_tokens=spec.max_tokens, max_retries=2, **extra)


ToolLoader = Callable[[str, dict[str, str]], Awaitable[list[BaseTool]]]


async def load_mcp_tools(url: str, headers: dict[str, str]) -> list[BaseTool]:
    """All the server's tools, over streamable HTTP, with these headers on every call.
    A guard refusal comes back to the model as an error tool result; the server audits it."""
    from langchain_mcp_adapters.client import MultiServerMCPClient

    client = MultiServerMCPClient({"uc": {"transport": "streamable_http", "url": url, "headers": headers}})
    return await client.get_tools()


def issue_token(conn, message_id: int, claimant_id: int, agent: str, ttl: timedelta = TOKEN_TTL) -> str:
    """A case token for one agent and one message, after checking the message is the claimant's."""
    row = conn.execute("SELECT claimant_id FROM journal_messages WHERE id = ?", (message_id,)).fetchone()
    if row is None:
        raise AgentRunError(agent, "config", f"message {message_id} not found")
    if row["claimant_id"] != claimant_id:
        raise AgentRunError(agent, "config", f"message {message_id} is not claimant {claimant_id}'s")
    return issue_case_token(conn, message_id, agent, ttl)


# ── The runner ─────────────────────────────────────────────────────────────────────────────────

@dataclass
class AgentRunner(Generic[T]):
    spec: AgentSpec[T]
    agent: Any                         # the compiled create_agent graph
    message_id: int
    claimant_id: int
    db_path: Path
    tool_names: list[str]
    last_tool_calls: list[ToolCall] = field(default_factory=list)  # for checks after the run

    async def run(self, instruction: str) -> T:
        """Runs the agent once and returns its structured result. Raises AgentRunError."""
        recorder = RunRecorder()
        start = time.perf_counter()
        outcome = "failed"
        try:
            result = await self._invoke(instruction, recorder)
            outcome = "answered"
            return result
        except AgentRunError as e:
            outcome = "refused" if e.kind == "refusal" else "failed"
            raise
        finally:
            self.last_tool_calls = list(recorder.tool_calls)
            conn = connect(self.db_path)
            try:
                record_run(conn, message_id=self.message_id, agent=self.spec.name, model=self.spec.model,
                           effort=self.spec.effort, recorder=recorder, outcome=outcome,
                           latency_ms=int((time.perf_counter() - start) * 1000))
            finally:
                conn.close()

    async def _invoke(self, instruction: str, recorder: RunRecorder) -> T:
        name = self.spec.name
        config = {"callbacks": [recorder], "recursion_limit": 4 * self.spec.max_model_calls + 10}
        try:
            out = await asyncio.wait_for(
                self.agent.ainvoke({"messages": [HumanMessage(instruction)]}, config=config),
                timeout=self.spec.timeout_s)
        except Exception as e:  # noqa: BLE001  every failure becomes one AgentRunError
            if recorder.refused or isinstance(e, ModelRefusalError):
                raise AgentRunError(name, "refusal", "the model declined to answer") from e
            raise _classify(name, e) from e
        if recorder.refused:
            raise AgentRunError(name, "refusal", "the model declined to answer")
        result = out.get("structured_response")
        if result is None:
            raise AgentRunError(name, "schema", "the agent finished without a structured result")
        try:
            return result if isinstance(result, self.spec.output) else self.spec.output.model_validate(result)
        except ValidationError as e:
            raise AgentRunError(name, "schema", str(e).splitlines()[0]) from e


def _classify(agent: str, e: BaseException) -> AgentRunError:
    if isinstance(e, AgentRunError):
        return e
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return AgentRunError(agent, "timeout", "the agent took too long")
    if isinstance(e, (ToolCallLimitExceededError, ModelCallLimitExceededError, GraphRecursionError)):
        return AgentRunError(agent, "limit", str(e).splitlines()[0])
    if isinstance(e, (StructuredOutputValidationError, ValidationError)):
        return AgentRunError(agent, "schema", str(e).splitlines()[0][:300])
    try:
        import anthropic

        if isinstance(e, anthropic.APIError):
            return AgentRunError(agent, "model", f"{type(e).__name__}: {str(e)[:300]}")
    except ImportError:  # pragma: no cover
        pass
    if "mcp" in type(e).__module__ or isinstance(e, (ConnectionError, OSError)):
        return AgentRunError(agent, "tool", f"{type(e).__name__}: {str(e)[:300]}")
    return AgentRunError(agent, "unexpected", f"{type(e).__name__}: {str(e)[:300]}")


async def build_agent(spec: AgentSpec[T], message_id: int, claimant_id: int, *,
                      db_path: str | Path | None = None, mcp_url: str | None = None,
                      model: BaseChatModel | None = None,
                      tool_loader: ToolLoader = load_mcp_tools,
                      extra_tools: list[BaseTool] | None = None) -> AgentRunner[T]:
    """Creates the token, the MCP client with the token header, filters tools, builds the agent.

    `model` and `tool_loader` are for tests; normally they come from `make_model` and the server.
    `extra_tools` are the agent-layer tools the spec names (e.g. this case's ask_guidance tool).
    """
    extra = {t.name: t for t in (extra_tools or [])}
    if set(extra) != set(spec.extra_tools):
        raise AgentRunError(spec.name, "config", f"needs extra tools {sorted(spec.extra_tools)}, "
                                                 f"got {sorted(extra)}")
    db_path = Path(db_path or settings.db_path)
    conn = connect(db_path)
    try:
        token = issue_token(conn, message_id, claimant_id, spec.name)
    finally:
        conn.close()

    try:
        all_tools = await tool_loader(mcp_url or settings.mcp_url, {TOKEN_HEADER: token})
    except Exception as e:  # noqa: BLE001
        raise AgentRunError(spec.name, "tool", f"could not load MCP tools: {type(e).__name__}: {e}") from e
    by_name = {t.name: t for t in all_tools}
    missing = sorted(spec.mcp_tools - by_name.keys())
    if missing:
        raise AgentRunError(spec.name, "config", f"MCP server has no tool(s) {missing}")
    tools = [by_name[n] for n in sorted(spec.mcp_tools)] + [extra[n] for n in spec.extra_tools]

    try:
        prompt = spec.system_prompt()
    except OSError as e:
        raise AgentRunError(spec.name, "config", f"prompt file missing: {spec.prompt_file}") from e

    agent = create_agent(
        model or make_model(spec),
        tools=tools,
        system_prompt=prompt,
        response_format=ProviderStrategy(spec.output),
        middleware=[
            ToolCallLimitMiddleware(run_limit=spec.max_tool_calls, exit_behavior="error"),
            ModelCallLimitMiddleware(run_limit=spec.max_model_calls, exit_behavior="error"),
        ],
        name=spec.name,
    )
    return AgentRunner(spec=spec, agent=agent, message_id=message_id, claimant_id=claimant_id,
                       db_path=db_path, tool_names=[t.name for t in tools])
