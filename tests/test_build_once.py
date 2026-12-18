"""BUILD-ONCE-PLAN.md: every agent is built once and shared by all messages; the case token is
passed per run (RunContext) and added to each MCP call by an interceptor.

  * the graph builds each agent once, however many messages and runs;
  * the case token never reaches the model, the callbacks or a tracer;
  * two claimants' messages through one opened Runner at the same time, against the real MCP
    server: every tool call is audited against its own message and claimant, none refused.
"""

import asyncio
import json
import re

import agents.factory as factory
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult

from agents.cost_tracker import RunRecorder
from data.db import connect
from data.seed import seed
from mcp_server.launch import ServerProcess
from orchestrator import store
from orchestrator.nodes import Deps
from orchestrator.runner import Runner
from tests.fakes import Scripts, ai, call
from tests.test_graph import PAY_MSG, env, issue, payment_script, triage_script  # noqa: F401
from tests.test_graph_day3 import CHUNK, guidance_script, reviewer, start
from tests.test_graph import EXPLANATION


# ── built once ────────────────────────────────────────────────────────────────

def test_agents_built_once_across_messages(env):
    """Three messages through one Runner: 6 agent runs, 2 agents built."""
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))] * 3,
                      payment=[payment_script()] * 3)
    r = env.runner(scripts)

    async def three():
        return [await r.start(1, PAY_MSG) for _ in range(3)]
    results = asyncio.run(three())
    assert [x.status for x in results] == ["awaiting_approval"] * 3, [x.error for x in results]
    assert r.deps.pool.builds == 2
    assert len(env.rows("SELECT * FROM agent_runs")) == 6
    assert len(env.rows("SELECT DISTINCT token FROM case_tokens")) == 6   # still a token per run


def test_opened_runner_compiles_the_graph_once(env, monkeypatch):
    import orchestrator.runner as runner_mod

    compiled = []
    real = runner_mod.build_graph
    monkeypatch.setattr(runner_mod, "build_graph", lambda *a, **k: compiled.append(1) or real(*a, **k))
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))] * 2,
                      payment=[payment_script()] * 2)

    async def go():
        async with env.runner(scripts) as r:
            a = await r.start(1, PAY_MSG)
            b = await r.start(1, PAY_MSG)
            await r.show(a.message_id)
            return a, b
    a, b = asyncio.run(go())
    assert a.status == b.status == "awaiting_approval"
    assert compiled == [1]


# ── the token stays out of everything but the MCP headers ─────────────────────

def test_token_never_reaches_model_callbacks_or_tracers(env, monkeypatch):
    """A run with a specialist, the guidance sub-agent and the reviewer. Everything the callbacks
    receive (what a tracer such as LangSmith would record) is captured and searched for tokens."""
    captured: list[str] = []

    class Spy(RunRecorder):
        def on_chat_model_start(self, serialized, messages, **kw):
            captured.append(repr(messages))

        def on_chain_start(self, serialized, inputs, **kw):
            captured.append(repr(inputs))

        def on_tool_start(self, serialized, input_str, **kw):
            captured.append(input_str + repr(kw.get("inputs")))
            return super().on_tool_start(serialized, input_str, **kw)
    monkeypatch.setattr(factory, "RunRecorder", Spy)

    pay = payment_script()
    pay.insert(2, ai(tool_calls=[call("ask_guidance", {"question": "What is the work allowance?"})]))
    final = json.loads(pay[-1].content)
    final["citations"] = [CHUNK]
    pay[-1] = ai(json.dumps(final))
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))],
                      payment=[pay], guidance=[guidance_script()],
                      reviewer=[reviewer("Thank you for your message.\n\n" + EXPLANATION, [CHUNK])])
    r = start(env, scripts, "Hi, my payment went up in November.")
    assert r.status == "awaiting_approval", r.error

    tokens = [row["token"] for row in env.rows("SELECT token FROM case_tokens")]
    assert len(tokens) == 4 and captured
    text = "\n".join(captured)
    assert not [t for t in tokens if t in text]
    assert "RunContext" not in text


# ── two claimants at once, real MCP server ─────────────────────────────────────

class IdsFromInstruction(BaseChatModel):
    """Triage stand-in for the concurrency test: reads the message and claimant IDs from its own
    instruction, so it doesn't matter which run starts first. Calls read_message and
    read_claimant_summary for them, then hands the message to a person ("other")."""

    @property
    def _llm_type(self) -> str:
        return "ids-from-instruction"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        human = next(m for m in messages if m.type == "human").content
        mid, cid = map(int, re.search(r"message (\d+) for claimant (\d+)", human).groups())
        done = sum(1 for m in messages if m.type == "tool")
        if done == 0:
            msg = ai(tool_calls=[call("read_message", {"message_id": mid})])
        elif done == 1:
            msg = ai(tool_calls=[call("read_claimant_summary", {"claimant_id": cid})])
        else:
            msg = ai(json.dumps({"issues": [{"type": "other", "summary": "Something else.",
                                             "quoted_span": "hello", "vulnerability": False,
                                             "confidence": 0.9}]}))
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        await asyncio.sleep(0.01)   # let the runs interleave
        return self._generate(messages, stop, run_manager, **kwargs)


def test_two_claimants_at_once_through_the_real_server(tmp_path):
    db = seed(tmp_path / "c.db")
    conn = connect(db)
    mids = {cid: store.insert_message(conn, cid, f"hello from claimant {cid}") for cid in (1, 2, 3, 4)}
    conn.close()
    server = ServerProcess(db, tmp_path / "mcp.log")
    try:
        deps = Deps(db_path=db, mcp_url=server.start(), model_factory=lambda spec: IdsFromInstruction())

        async def go():
            async with Runner(deps=deps, checkpoint_path=tmp_path / "cp.sqlite") as r:
                return await asyncio.gather(*(r.run_message(m) for m in mids.values()))
        results = asyncio.run(go())
    finally:
        server.stop()

    assert [x.status for x in results] == ["needs_human"] * 4, [x.error for x in results]
    assert deps.pool.builds == 1
    conn = connect(db)
    audit = [dict(r) for r in conn.execute("SELECT * FROM audit_log WHERE actor = 'triage'")]
    conn.close()
    assert len(audit) == 8                                  # two tool calls per message
    assert all(a["result"] == "allowed" for a in audit)     # no call carried another run's token
    for a in audit:
        assert mids[a["claimant_id"]] == a["message_id"]
        assert a["target"] in (f"message:{a['message_id']}", f"claimant:{a['claimant_id']}")
