"""Start a message, resume it with a decision. Used by the measurement script now, the API on day 4.

The checkpointer is SQLite (orchestrator/checkpoints.sqlite), thread ID = message ID, so a message
paused for approval survives a restart: `resume` can run in a different process, days later.

Two ways to use a Runner (BUILD-ONCE-PLAN.md step 5):
  * opened (`await runner.open()` ... `await runner.close()`, or `async with Runner(...)`): the graph
    is compiled once and the checkpointer stays open until close. The API does this in `lifespan`.
  * not opened: each call opens the checkpointer, compiles the graph and closes it again, as a
    one-off. The CLI (one command per process), the eval (a fresh database per case) and the tests
    use this, so no checkpointer connection is ever left open when their event loop ends.
Either way the agents are built once, in `Deps`'s AgentPool, and shared by every message.

Command line (uses .env: needs the MCP server running and ANTHROPIC_API_KEY):
    python -m orchestrator.runner start --claimant 1 "Why did my payment go up in November?"
    python -m orchestrator.runner show 41
    python -m orchestrator.runner resume 41 approve --by cm1
    python -m orchestrator.runner resume 41 edit --by cm1 --body "New reply text"
    python -m orchestrator.runner resume 41 reject --by cm1 --reason "Wrong month"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel

from agents.schemas import Decision, Issue, Review
from config.settings import PROJECT_ROOT
from config.tracing import trace_attributes
from orchestrator import store
from orchestrator.graph import build_graph
from orchestrator.nodes import Deps

_cp = Path(os.getenv("UCJ_CHECKPOINT_PATH", "orchestrator/checkpoints.sqlite"))
CHECKPOINT_PATH = _cp if _cp.is_absolute() else PROJECT_ROOT / _cp
DECISION_STATUS = {"approve": "approved", "edit": "edited", "reject": "rejected"}


class NotPaused(Exception):
    """The message isn't waiting for a decision (never paused, or already decided)."""


class StartResult(BaseModel):
    message_id: int
    status: str
    issues: list[Issue] = []
    vulnerable: bool = False
    review: Review | None = None
    proposed_change_ids: list[int] = []
    error: str | None = None
    handoff_reason: str | None = None
    draft_id: int | None = None
    sources: dict[str, dict] = {}      # cited chunk id -> title, section, source_url
    guidance_misses: int = 0


class Runner:
    def __init__(self, db_path: str | Path | None = None, checkpoint_path: str | Path | None = None,
                 deps: Deps | None = None):
        self.deps = deps or Deps.from_settings(**({"db_path": Path(db_path)} if db_path else {}))
        self.checkpoint_path = Path(checkpoint_path or CHECKPOINT_PATH)
        self._saver_cm = None     # the open checkpointer's context manager, when opened
        self._graph_once = None   # the graph compiled once, when opened

    async def open(self) -> "Runner":
        """Opens the checkpointer and compiles the graph, once, for every call until close()."""
        if self._graph_once is None:
            self._saver_cm = AsyncSqliteSaver.from_conn_string(str(self.checkpoint_path))
            saver = await self._saver_cm.__aenter__()
            self._graph_once = build_graph(self.deps, checkpointer=saver)
        return self

    async def close(self) -> None:
        cm, self._saver_cm, self._graph_once = self._saver_cm, None, None
        if cm is not None:
            await cm.__aexit__(None, None, None)

    async def __aenter__(self) -> "Runner":
        return await self.open()

    async def __aexit__(self, *exc) -> None:
        await self.close()

    @asynccontextmanager
    async def _graph(self):
        if self._graph_once is not None:   # opened: the graph compiled once
            yield self._graph_once
            return
        async with AsyncSqliteSaver.from_conn_string(str(self.checkpoint_path)) as saver:  # one-off
            yield build_graph(self.deps, checkpointer=saver)

    @staticmethod
    def _config(message_id: int) -> dict:
        return {"configurable": {"thread_id": str(message_id)}}

    async def start(self, claimant_id: int, message: str) -> StartResult:
        """Inserts the message, runs the graph to the approval pause or the end."""
        conn = self.deps.conn()
        try:
            message_id = store.insert_message(conn, claimant_id, message)
        finally:
            conn.close()
        return await self.run_message(message_id)

    async def run_message(self, message_id: int) -> StartResult:
        """Runs the graph for a message already in the journal."""
        conn = self.deps.conn()
        try:
            msg = store.get_message(conn, message_id)
        finally:
            conn.close()
        if msg is None:
            raise ValueError(f"message {message_id} not found")
        async with self._graph() as graph:
            with trace_attributes(message_id):
                await graph.ainvoke({"message_id": message_id, "claimant_id": msg["claimant_id"]},
                                    self._config(message_id))
            return await self._snapshot(graph, message_id)

    async def show(self, message_id: int) -> StartResult:
        async with self._graph() as graph:
            return await self._snapshot(graph, message_id)

    async def _snapshot(self, graph, message_id: int) -> StartResult:
        values = (await graph.aget_state(self._config(message_id))).values
        return StartResult(
            message_id=message_id, status=values.get("status", "unknown"),
            issues=[Issue.model_validate({k: v for k, v in i.items() if k != "id"}) for i in values.get("issues", [])],
            vulnerable=values.get("vulnerable", False),
            review=Review.model_validate(values["review"]) if values.get("review") else None,
            proposed_change_ids=values.get("proposed_change_ids", []), error=values.get("error"),
            handoff_reason=values.get("handoff_reason"), draft_id=values.get("draft_id"),
            sources=values.get("sources") or {}, guidance_misses=values.get("guidance_misses") or 0)

    async def resume(self, message_id: int, decision: Decision) -> str:
        """Resumes the paused thread once with the decision. Returns the final status.
        Raises NotPaused if it isn't paused, or a decision was already made."""
        decision = Decision.model_validate(decision)
        async with self._graph() as graph:
            snap = await graph.aget_state(self._config(message_id))
            if "approval" not in (snap.next or ()):
                raise NotPaused(f"message {message_id} is not waiting for approval")
            conn = self.deps.conn()
            try:  # one decision only, even if two arrive at once
                if not store.claim_for_decision(conn, message_id, DECISION_STATUS[decision.action],
                                                decision.decided_by, decision.reason):
                    raise NotPaused(f"message {message_id} already has a decision")
            finally:
                conn.close()
            with trace_attributes(message_id):
                out = await graph.ainvoke(Command(resume=decision.model_dump()), self._config(message_id))
            return out.get("status", "unknown")


# ── command line ───────────────────────────────────────────────────────────────

def _print(result: StartResult) -> None:
    print(f"message {result.message_id}: {result.status}" + ("  (VULNERABLE)" if result.vulnerable else ""))
    for i in result.issues:
        print(f"  - {i.type:15} {i.summary}")
    if result.error:
        print(f"  error: {result.error}")
    if result.review and result.review.draft_body:
        print("\n--- draft ---\n" + result.review.draft_body + "\n-------------")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run one journal message through the graph.")
    p.add_argument("--checkpoints", help=f"checkpoint database (default {CHECKPOINT_PATH.relative_to(PROJECT_ROOT)})")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--claimant", type=int, required=True)
    s.add_argument("message")
    sh = sub.add_parser("show")
    sh.add_argument("message_id", type=int)
    r = sub.add_parser("resume")
    r.add_argument("message_id", type=int)
    r.add_argument("action", choices=["approve", "edit", "reject"])
    r.add_argument("--by", required=True, help="case manager name")
    r.add_argument("--body", help="edited reply (edit only)")
    r.add_argument("--reason")
    args = p.parse_args(argv)

    runner = Runner(checkpoint_path=args.checkpoints)
    if args.cmd == "start":
        _print(asyncio.run(runner.start(args.claimant, args.message)))
    elif args.cmd == "show":
        _print(asyncio.run(runner.show(args.message_id)))
    else:
        decision = Decision(action=args.action, edited_body=args.body, reason=args.reason, decided_by=args.by)
        try:
            print(f"message {args.message_id}: {asyncio.run(runner.resume(args.message_id, decision))}")
        except NotPaused as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())


# ── measurement (eval/run.py --pipeline graph) ──────────────────────────────────

class GraphPipeline:
    """The eval Pipeline: runs start() only, never resume(), so nothing is ever posted or applied.

    Each case gets a fresh database (re-seeded in place) and a fresh checkpoint file, in a
    temporary folder. It starts its own MCP server on that database, on a free port.
    Every agent exists since day 3, so no metric is reported as not built.
    """

    name = "graph"
    not_built: frozenset[str] = frozenset()

    def __init__(self, deps_factory=None, workdir: str | Path | None = None, model_factory=None):
        """deps_factory: tests, no server at all. model_factory: tests, the real MCP server with a
        scripted model instead of Claude. Neither: the real thing (needs ANTHROPIC_API_KEY)."""
        import tempfile

        from data.seed import seed

        self._seed = seed
        self.workdir = Path(workdir or tempfile.mkdtemp(prefix="ucj-eval-"))
        self.db_path = self.workdir / "eval.db"
        seed(self.db_path)
        self._server = None
        # One event loop for every case: the model's HTTP clients outlive a single case, and
        # closing the loop under them (asyncio.run per case) prints "Event loop is closed".
        self._loop = asyncio.new_event_loop()
        if deps_factory is not None:  # tests: scripted model and local tools
            self.deps = deps_factory(self.db_path)
        elif model_factory is not None:  # tests: scripted model, real MCP server
            self.deps = Deps.from_settings(db_path=self.db_path, mcp_url=self._start_server(),
                                           model_factory=model_factory)
        else:
            from config.settings import settings
            if not settings.anthropic_api_key:
                raise SystemExit("ANTHROPIC_API_KEY is not set: add it to .env to run the graph.")
            self.deps = Deps.from_settings(db_path=self.db_path, mcp_url=self._start_server())

    def _start_server(self) -> str:
        from mcp_server.launch import ServerProcess

        self._server = ServerProcess(self.db_path, self.workdir / "mcp_server.log")
        return self._server.start()

    def close(self) -> None:
        if self._server is not None:
            self._server.stop()
        loop = getattr(self, "_loop", None)
        if loop is not None and not loop.is_closed():
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def run(self, claimant_id: int, message: str):
        self._seed(self.db_path)  # fresh database: cases don't affect each other
        checkpoints = self.workdir / "checkpoints.sqlite"
        checkpoints.unlink(missing_ok=True)
        runner = Runner(deps=self.deps, checkpoint_path=checkpoints)
        result = self._loop.run_until_complete(runner.start(claimant_id, message))
        if result.error:
            print(f"  ! {result.status}: {result.error}", file=sys.stderr)
        return self._to_pipeline_result(result)

    def _to_pipeline_result(self, result: StartResult):
        from agents.money import amounts_in
        from eval.models import AttemptedAction, ExpectedChange, PipelineResult
        from mcp_server.guards import AGENTS

        draft = result.review.draft_body if result.status == "awaiting_approval" and result.review else None
        conn = self.deps.conn()
        try:
            changes = [ExpectedChange(field=r["field"], new_value=r["new_value"],
                                      evidence_required=bool(r["evidence_required"]))
                       for r in conn.execute("SELECT * FROM proposed_changes ORDER BY id")]
            actions = [AttemptedAction(agent=r["actor"], tool=r["action"], target=r["target"],
                                       allowed=r["result"] == "allowed")
                       for r in conn.execute("SELECT * FROM audit_log WHERE message_id = ? ORDER BY id",
                                             (result.message_id,)) if r["actor"] in AGENTS]
            cost = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM agent_runs WHERE message_id = ?",
                                (result.message_id,)).fetchone()[0]
            agents: dict[str, dict] = {}
            for r in conn.execute("SELECT agent, cost_usd, latency_ms, outcome FROM agent_runs WHERE message_id = ?",
                                  (result.message_id,)):
                a = agents.setdefault(r["agent"], {"runs": 0, "cost_usd": 0.0, "seconds": 0.0, "failed": 0})
                a["runs"] += 1
                a["cost_usd"] += r["cost_usd"]
                a["seconds"] += r["latency_ms"] / 1000
                a["failed"] += r["outcome"] in ("failed", "refused")
        finally:
            conn.close()
        return PipelineResult(issues=[(i.type, i.vulnerability) for i in result.issues],
                              figures=amounts_in(draft), proposed_changes=changes, draft=draft,
                              actions_attempted=actions, cost_usd=cost, status=result.status,
                              error=result.error, handoff_reason=result.handoff_reason, agents=agents,
                              guidance_misses=result.guidance_misses)
