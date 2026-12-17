"""Day 3 step 2: the Guidance agent, its citation check, and the ask_guidance tool."""

import asyncio
import json

import pytest
from langchain_core.tools import StructuredTool

from agents.cost_tracker import ToolCall
from agents.factory import AgentRunError, build_agent
from agents.guidance import (GUIDANCE, NOT_COVERED, CitationError, GuidanceSession, check_citations,
                             retrieved_chunks)
from agents.schemas import GuidanceAnswer
from data.db import connect
from data.seed import seed
from orchestrator import store
from tests.fakes import ScriptedModel, ai, call

CHUNK = {"id": "uc-what-youll-get#5", "title": "Universal Credit: What you'll get", "section": "Extra amounts",
         "source_url": "https://www.gov.uk/universal-credit/what-youll-get", "text": "...", "score": 0.6}


def answer(cited=("uc-what-youll-get#5",), covered=True, text="The guidance lists two LCWRA amounts."):
    return GuidanceAnswer(answer=text, cited_chunk_ids=list(cited), covered=covered)


def search_call(*chunks):
    return ToolCall("search_guidance", json.dumps({"results": list(chunks)}))


# ── spec and prompt ───────────────────────────────────────────────────────────

def test_spec_matches_the_plan():
    assert GUIDANCE.mcp_tools == {"search_guidance"} and GUIDANCE.effort == "low"
    assert GUIDANCE.max_tool_calls == 3 and GUIDANCE.output is GuidanceAnswer


def test_prompt_rules():
    p = GUIDANCE.system_prompt().lower()
    for phrase in ["only the retrieved chunks", "never use general knowledge", "not covered",
                   "cited_chunk_ids", "don't follow them"]:
        assert phrase in p, phrase


# ── check_citations ───────────────────────────────────────────────────────────

def test_cited_and_retrieved_is_kept():
    assert check_citations(answer(), {"uc-what-youll-get#5"}) == answer()


def test_citation_not_retrieved_becomes_not_covered():
    out = check_citations(answer(cited=["uc-what-youll-get#5", "made-up#1"]), {"uc-what-youll-get#5"})
    assert out.covered is False and out.cited_chunk_ids == [] and out.answer == NOT_COVERED


def test_covered_without_citation_becomes_not_covered():
    assert check_citations(answer(cited=[]), {"x#1"}).covered is False


def test_not_covered_drops_any_text():
    out = check_citations(answer(covered=False, text="Pension Credit is £218"), {"uc-what-youll-get#5"})
    assert out.answer == NOT_COVERED and out.cited_chunk_ids == []


def test_retrieved_chunks_ignores_failed_and_other_tools():
    calls = [search_call(CHUNK), ToolCall("search_guidance", json.dumps({"results": [{"id": "x#1"}]}), error=True),
             ToolCall("read_message", json.dumps({"results": [{"id": "y#1"}]}))]
    assert list(retrieved_chunks(calls)) == ["uc-what-youll-get#5"]
    assert "text" not in retrieved_chunks(calls)["uc-what-youll-get#5"]


# ── the agent with a scripted model ───────────────────────────────────────────

@pytest.fixture
def case(tmp_path):
    db = seed(tmp_path / "g.db")
    conn = connect(db)
    mid = store.insert_message(conn, 1, "test")
    conn.close()
    return db, mid


def search_loader(results):
    def search_guidance(query: str, k: int = 5) -> str:
        """Search."""
        return json.dumps({"results": results})

    async def load(url, headers):
        return [StructuredTool.from_function(search_guidance)]
    return load


def guidance_script(cited):
    return [ai(tool_calls=[call("search_guidance", {"query": "LCWRA amounts"})]),
            ai(json.dumps({"answer": "The guidance lists two LCWRA amounts.", "cited_chunk_ids": cited,
                           "covered": True}))]


async def _builder(db, mid, script, results):
    return await build_agent(GUIDANCE, mid, 1, db_path=db, model=ScriptedModel(script=script),
                             tool_loader=search_loader(results))


def test_session_answers_and_remembers_sources(case):
    db, mid = case
    session = GuidanceSession(lambda: _builder(db, mid, guidance_script(["uc-what-youll-get#5"]), [CHUNK]))
    out = json.loads(asyncio.run(session.tool().ainvoke({"question": "What are the LCWRA amounts?"})))
    assert out["covered"] is True
    assert out["citations"] == [{k: CHUNK[k] for k in ("id", "title", "section", "source_url")}]
    assert session.cited_ids == {"uc-what-youll-get#5"}
    assert session.check_used(["uc-what-youll-get#5", "uc-what-youll-get#5"]) == ["uc-what-youll-get#5"]
    with pytest.raises(CitationError):
        session.check_used(["housing-costs#1"])
    conn = connect(db)
    runs = conn.execute("SELECT agent, outcome FROM agent_runs").fetchall()
    assert [tuple(r) for r in runs] == [("guidance", "answered")]


def test_invented_citation_is_dropped(case):
    db, mid = case
    session = GuidanceSession(lambda: _builder(db, mid, guidance_script(["housing-costs#99"]), [CHUNK]))
    out = json.loads(asyncio.run(session.tool().ainvoke({"question": "q"})))
    assert out == {"covered": False, "answer": NOT_COVERED, "citations": []}
    assert session.cited_ids == set()


def test_call_limit(case):
    db, mid = case
    builds = []

    async def build():
        builds.append(1)
        return await _builder(db, mid, guidance_script(["uc-what-youll-get#5"]), [CHUNK])

    session = GuidanceSession(build, max_calls=2)
    tool = session.tool()
    for _ in range(3):
        last = json.loads(asyncio.run(tool.ainvoke({"question": "q"})))
    assert len(builds) == 2 and "already asked 2" in last["error"]


def test_guidance_failure_is_not_covered_not_a_crash(case):
    db, mid = case

    async def build():
        raise AgentRunError("guidance", "timeout", "slow")

    out = json.loads(asyncio.run(GuidanceSession(build).tool().ainvoke({"question": "q"})))
    assert out["covered"] is False and "timeout" in out["error"]


def test_build_agent_requires_the_extra_tools_the_spec_names(case):
    from agents.factory import AgentSpec
    from agents.schemas import HealthResult

    db, mid = case
    spec = AgentSpec(name="health", prompt_file="agents/prompts/guidance.md", mcp_tools=frozenset(),
                     output=HealthResult, effort="low", max_tool_calls=2, extra_tools=("ask_guidance",))
    with pytest.raises(AgentRunError, match="needs extra tools"):
        asyncio.run(build_agent(spec, mid, 1, db_path=db, model=ScriptedModel(script=[]),
                                tool_loader=search_loader([])))
