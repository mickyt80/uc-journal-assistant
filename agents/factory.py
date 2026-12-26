"""One place that builds and runs every agent, so every agent gets the same safety setup.

Each agent is built once (`AgentPool.get`), the first time it's needed, and reused for every
message: the usual LangGraph pattern (BUILD-ONCE-PLAN.md). What belongs to one run is passed in at
run time instead.

`AgentPool.get(spec)` builds the agent:
1. loads the MCP server's tools once, with no case token, and keeps only the agent's allowed
   names. A missing allowed tool is an error: a misconfigured agent fails loudly.
2. builds it with `create_agent`: Claude Opus 5.5 at the agent's effort, the system prompt from
   its file, native structured output (`ProviderStrategy`, chosen in the spike: Opus 5.5 refuses
   forced tool calls, so `ToolStrategy` can't be used), and tool-call and model-call limits.

`AgentPool.run(spec, message_id, claimant_id, instruction)` runs it once:
1. checks the message belongs to the claimant, and issues a case token for this agent and message
   (15 minutes);
2. passes the token in the run's `RunContext`. `case_token_interceptor` adds it to the headers of
   every MCP call; the model never sees it, and a call without one is refused before it is sent;
3. returns the parsed result and the run's tool calls (`RunOutcome`). Every run, including a failed
   one, is recorded in `agent_runs` with tokens, cost, time and the tools it called. Anything that
   goes wrong becomes one `AgentRunError`, which the graph routes to a person.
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
from config.tracing import setup_tracing, trace_attributes
from data.db import connect
from mcp_server.guards import AGENTS, TOKEN_HEADER, TOOL_ALLOWLIST, issue_case_token

T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium", "high", "xhigh", "max"]
ErrorKind = Literal["refusal", "timeout", "limit", "schema", "tool", "model", "config", "unexpected"]

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
TOKEN_TTL = timedelta(minutes=15)


class AgentRunError(Exception):
    """The one error type the graph: the agent didn't produce a usable result.

    kind: refusal (the model declined), timeout, limit (too many tool or model calls),
    schema (output didn't fit), tool (MCP server unreachable or broken), model (API error),
    config (agent set up wrongly), unexpected (anything else).
    """

    def __init__(self, agent: str, kind: ErrorKind, detail: str):
        self.agent, self.kind, self.detail = agent, kind, detail
        self.tool_calls: list[ToolCall] = []   # set by AgentPool.run: what the run did before failing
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
    extra_tools: tuple[str, ...] = ()  # names of agent-layer tools, e.g. "ask_guidance"; the pool
                                       # holds the tools themselves (AgentPool(extra_tools=...))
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


ToolLoader = Callable[[str, list], Awaitable[list[BaseTool]]]


async def load_mcp_tools(url: str, interceptors: list) -> list[BaseTool]:
    """All the server's tools, over streamable HTTP, loaded once with no case token.
    The interceptors (case_token_interceptor) add this run's token to every call; each call opens
    its own MCP session. A guard refusal comes back to the model as an error tool result; the
    server audits it."""
    from langchain_mcp_adapters.client import MultiServerMCPClient

    client = MultiServerMCPClient({"uc": {"transport": "streamable_http", "url": url}},
                                  tool_interceptors=interceptors)
    return await client.get_tools()


def issue_token(conn, message_id: int, claimant_id: int, agent: str, ttl: timedelta = TOKEN_TTL) -> str:
    """A case token for one agent and one message, after checking the message is the claimant's."""
    row = conn.execute("SELECT claimant_id FROM journal_messages WHERE id = ?", (message_id,)).fetchone()
    if row is None:
        raise AgentRunError(agent, "config", f"message {message_id} not found")
    if row["claimant_id"] != claimant_id:
        raise AgentRunError(agent, "config", f"message {message_id} is not claimant {claimant_id}'s")
    return issue_case_token(conn, message_id, agent, ttl)


# ── Per run: the context and the token interceptor ─────────────────────────────────────────────

@dataclass(frozen=True, repr=False)
class RunContext:
    """What belongs to one agent run. Passed to `ainvoke(context=...)`: never in the graph state,
    so never checkpointed, and never in what the model sees."""

    token: str
    message_id: int
    claimant_id: int
    agent: str
    guidance: Any = None     # the GuidanceSession for ask_guidance, when the agent has that tool

    def __repr__(self) -> str:  # never print the token
        return f"RunContext(agent={self.agent!r}, message_id={self.message_id}, claimant_id={self.claimant_id})"


async def case_token_interceptor(request, handler):
    """Adds this run's case token to the MCP call's headers. No token in the run's context: the
    call is refused here, before any HTTP request (and the server would refuse it too)."""
    ctx = getattr(getattr(request, "runtime", None), "context", None)
    if not isinstance(ctx, RunContext) or not ctx.token:
        raise AgentRunError(getattr(ctx, "agent", "unknown"), "config", "MCP tool call without a case token")
    return await handler(request.override(headers={TOKEN_HEADER: ctx.token}))


@dataclass
class RunOutcome(Generic[T]):
    result: T
    tool_calls: list[ToolCall]   # in order, with outputs: for the checks the graph runs afterwards


# ── The pool: each agent built once ───────────────────────────────────────────────────────────

class AgentPool:
    """Builds each agent once, the first time it's needed, and runs it with a new context each time.

    The agents hold no per-run state: the token, the recorder and the guidance session are passed
    in on each run, and the tool calls come back in the RunOutcome. A failed build isn't kept, so
    the next run tries again (for example when the MCP server wasn't up yet).

    Everything built belongs to one event loop (the model's HTTP clients, the lock). If the pool is
    used from a new loop (a CLI or test that calls asyncio.run more than once), it rebuilds.
    """

    def __init__(self, db_path: str | Path, mcp_url: str, *,
                 model_factory: Callable[[AgentSpec], BaseChatModel] | None = None,
                 tool_loader: ToolLoader = load_mcp_tools,
                 extra_tools: dict[str, BaseTool] | None = None):
        self.db_path = Path(db_path)
        self.mcp_url = mcp_url
        self.model_factory = model_factory or make_model
        self.tool_loader = tool_loader
        self.extra_tools = dict(extra_tools or {})
        self.builds = 0                       # how many agents were built (tests, measurement)
        self._agents: dict[AgentSpec, Any] = {}
        self._tool_names: dict[AgentSpec, list[str]] = {}
        self._server_tools: list[BaseTool] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None
        setup_tracing()                       # Phoenix, if PHOENIX_COLLECTOR_ENDPOINT is set (once per process)

    def _this_loop(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if loop is not self._loop:
            self._loop, self._lock = loop, asyncio.Lock()
            self._agents.clear()
            self._tool_names.clear()
            self._server_tools = None
        return self._lock

    def tool_names(self, spec: AgentSpec) -> list[str]:
        return list(self._tool_names.get(spec, []))

    async def get(self, spec: AgentSpec[T]) -> Any:
        """The agent for this spec, built on first use. Raises AgentRunError (tool or config)."""
        lock = self._this_loop()
        if spec in self._agents:
            return self._agents[spec]
        async with lock:
            if spec not in self._agents:
                self._agents[spec] = await self._build(spec)
            return self._agents[spec]

    async def _build(self, spec: AgentSpec[T]) -> Any:
        unknown = sorted(set(spec.extra_tools) - self.extra_tools.keys())
        if unknown:
            raise AgentRunError(spec.name, "config", f"needs extra tools {unknown}, the pool has "
                                                     f"{sorted(self.extra_tools)}")
        if self._server_tools is None:
            try:
                self._server_tools = await self.tool_loader(self.mcp_url, [case_token_interceptor])
            except Exception as e:  # noqa: BLE001
                raise AgentRunError(spec.name, "tool", f"could not load MCP tools: {type(e).__name__}: {e}") from e
        by_name = {t.name: t for t in self._server_tools}
        missing = sorted(spec.mcp_tools - by_name.keys())
        if missing:
            raise AgentRunError(spec.name, "config", f"MCP server has no tool(s) {missing}")
        tools = [by_name[n] for n in sorted(spec.mcp_tools)] + [self.extra_tools[n] for n in spec.extra_tools]
        try:
            prompt = spec.system_prompt()
        except OSError as e:
            raise AgentRunError(spec.name, "config", f"prompt file missing: {spec.prompt_file}") from e
        agent = create_agent(
            self.model_factory(spec),
            tools=tools,
            system_prompt=prompt,
            response_format=ProviderStrategy(spec.output),
            middleware=[
                ToolCallLimitMiddleware(run_limit=spec.max_tool_calls, exit_behavior="error"),
                ModelCallLimitMiddleware(run_limit=spec.max_model_calls, exit_behavior="error"),
            ],
            context_schema=RunContext,
            name=spec.name,
        )
        self._tool_names[spec] = [t.name for t in tools]
        self.builds += 1
        return agent

    async def run(self, spec: AgentSpec[T], message_id: int, claimant_id: int, instruction: str, *,
                  guidance: Any = None) -> RunOutcome[T]:
        """Runs the agent once for this message: a new case token (15 minutes), a new context and a
        new recorder. Every run, including a failed one, is recorded in agent_runs. Raises
        AgentRunError, with the run's tool calls on `.tool_calls`."""
        if "ask_guidance" in spec.extra_tools and guidance is None:
            raise AgentRunError(spec.name, "config", "needs a guidance session for ask_guidance")
        agent = await self.get(spec)
        conn = connect(self.db_path)
        try:
            token = issue_token(conn, message_id, claimant_id, spec.name)
        finally:
            conn.close()
        ctx = RunContext(token=token, message_id=message_id, claimant_id=claimant_id, agent=spec.name,
                         guidance=guidance)

        recorder = RunRecorder()
        start = time.perf_counter()
        outcome = "failed"
        try:
            with trace_attributes(message_id, spec.name):
                result = await self._invoke(spec, agent, ctx, instruction, recorder)
            outcome = "answered"
            return RunOutcome(result=result, tool_calls=list(recorder.tool_calls))
        except AgentRunError as e:
            outcome = "refused" if e.kind == "refusal" else "failed"
            e.tool_calls = list(recorder.tool_calls)
            raise
        finally:
            conn = connect(self.db_path)
            try:
                record_run(conn, message_id=message_id, agent=spec.name, model=spec.model,
                           effort=spec.effort, recorder=recorder, outcome=outcome,
                           latency_ms=int((time.perf_counter() - start) * 1000))
            finally:
                conn.close()

    @staticmethod
    async def _invoke(spec: AgentSpec[T], agent: Any, ctx: RunContext, instruction: str,
                      recorder: RunRecorder) -> T:
        name = spec.name
        config = {"callbacks": [recorder], "recursion_limit": 4 * spec.max_model_calls + 10}
        try:
            out = await asyncio.wait_for(
                agent.ainvoke({"messages": [HumanMessage(instruction)]}, config=config, context=ctx),
                timeout=spec.timeout_s)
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
            return result if isinstance(result, spec.output) else spec.output.model_validate(result)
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
