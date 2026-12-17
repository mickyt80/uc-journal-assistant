"""Guidance agent, its citation check, and the "ask guidance" tool other agents call.

The Guidance agent searches the GOV.UK guidance (search_guidance on the MCP server) and answers one
question with the chunk IDs it relied on. After every answer the code checks that each cited ID
was returned by a search in that same run; if not, the answer counts as not covered.

`GuidanceSession` is the "ask guidance" tool for one specialist agent on one issue. Each call runs
the Guidance agent as a sub-agent (recorded as its own `guidance` row in agent_runs), at most
`max_calls` times. It remembers which chunk IDs it handed back, so the graph can check the
specialist only cites chunks the Guidance agent really gave it.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from typing import Awaitable, Callable

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from agents.cost_tracker import ToolCall
from agents.factory import AgentRunError, AgentRunner, AgentSpec
from agents.schemas import GuidanceAnswer

GUIDANCE = AgentSpec(
    name="guidance",
    prompt_file="agents/prompts/guidance.md",
    mcp_tools=frozenset({"search_guidance"}),
    output=GuidanceAnswer,
    effort="low",
    max_tool_calls=3,      # allows two reworded searches
    max_model_calls=6,
)

NOT_COVERED = "Not covered by the guidance."
MAX_CALLS = 3              # guidance questions per agent per issue (cost control)


def instruction(question: str) -> str:
    return f"Question: {question}"


def retrieved_chunks(tool_calls: list[ToolCall]) -> dict[str, dict]:
    """Every chunk returned by search_guidance in this run: id -> its metadata (no text)."""
    out: dict[str, dict] = {}
    for call in tool_calls:
        if call.name != "search_guidance" or call.error:
            continue
        data = call.json() or {}
        for r in data.get("results", []) if isinstance(data, dict) else []:
            if isinstance(r, dict) and "id" in r:
                out[r["id"]] = {k: r.get(k) for k in ("id", "title", "section", "source_url")}
    return out


def check_citations(answer: GuidanceAnswer, retrieved_ids: set[str]) -> GuidanceAnswer:
    """Any cited ID not retrieved in this run, or a 'covered' answer with no citation, means the
    answer can't be trusted: it becomes not covered."""
    if not answer.covered:
        return GuidanceAnswer(answer=NOT_COVERED, cited_chunk_ids=[], covered=False)
    cited = list(dict.fromkeys(answer.cited_chunk_ids))
    if not cited or not set(cited) <= retrieved_ids:
        return GuidanceAnswer(answer=NOT_COVERED, cited_chunk_ids=[], covered=False)
    return answer.model_copy(update={"cited_chunk_ids": cited})


class _Question(BaseModel):
    question: str = Field(description=(
        "One question about Universal Credit rules, in general terms. Don't include the claimant's "
        "name, health details or anything else personal."))


class CitationError(ValueError):
    """An agent cited a chunk the Guidance agent didn't give it."""


class GuidanceSession:
    """The ask_guidance tool for one agent run on one issue."""

    def __init__(self, build: Callable[[], Awaitable[AgentRunner]], max_calls: int = MAX_CALLS):
        self._build = build
        self.max_calls = max_calls
        self.calls = 0
        self.answers: list[tuple[str, GuidanceAnswer]] = []
        self.sources: dict[str, dict] = {}     # chunk id -> title, section, source_url (cited ones only)

    async def ask(self, question: str) -> GuidanceAnswer:
        # Run in a fresh context: otherwise LangChain hands the calling agent's callbacks to the
        # sub-agent, and its model calls are counted in the caller's agent_runs row as well as its own.
        return await asyncio.create_task(self._ask(question), context=contextvars.Context())

    async def _ask(self, question: str) -> GuidanceAnswer:
        runner = await self._build()
        answer = await runner.run(instruction(question))
        chunks = retrieved_chunks(runner.last_tool_calls)
        checked = check_citations(answer, set(chunks))
        for cid in checked.cited_chunk_ids:
            self.sources[cid] = chunks[cid]
        self.answers.append((question, checked))
        return checked

    async def _tool(self, question: str) -> str:
        if self.calls >= self.max_calls:
            return json.dumps({"error": f"You have already asked {self.max_calls} guidance questions for "
                                        "this issue. Answer with what you have."})
        self.calls += 1
        try:
            a = await self.ask(question)
        except AgentRunError as e:
            return json.dumps({"covered": False, "answer": NOT_COVERED, "citations": [],
                               "error": f"The guidance agent couldn't answer ({e.kind})."})
        return json.dumps({"covered": a.covered, "answer": a.answer,
                           "citations": [self.sources[c] for c in a.cited_chunk_ids]})

    @property
    def misses(self) -> int:
        """How many questions the guidance didn't cover (for the failure breakdown)."""
        return sum(not a.covered for _, a in self.answers)

    @property
    def cited_ids(self) -> set[str]:
        return set(self.sources)

    def tool(self) -> BaseTool:
        return StructuredTool.from_function(
            coroutine=self._tool, name="ask_guidance", args_schema=_Question,
            description=("Ask one question about Universal Credit rules. Another agent answers from the "
                         "GOV.UK guidance and returns the answer with citations (chunk id, title, "
                         "section, source_url). Cite only chunk ids returned here. covered=false means "
                         f"the guidance doesn't answer it. At most {self.max_calls} questions."))

    def check_used(self, citations: list[str]) -> list[str]:
        """The agent's citations must all have come from this session. Returns them de-duplicated."""
        unknown = [c for c in citations if c not in self.sources]
        if unknown:
            raise CitationError(f"cited {unknown} without getting them from ask_guidance")
        return list(dict.fromkeys(citations))
