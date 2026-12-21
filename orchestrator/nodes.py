"""One function per graph step (DAY2-IMPLEMENTATION.md section 5), plus the routing between them.

Rules:
  * Routing is plain code on the state, never a model's choice.
  * Any error in any step goes to `failed`, with no partial draft.
  * Only `apply` posts to the journal or changes the claimant record, and only after a decision.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from langchain_core.language_models import BaseChatModel
from langgraph.errors import GraphBubbleUp
from langgraph.types import Send, interrupt

from agents import change as change_agent
from agents import health as health_agent
from agents import payment as payment_agent
from agents import reviewer as reviewer_agent
from agents import triage as triage_agent
from agents.factory import AgentPool, AgentRunError, AgentSpec, RunOutcome, ToolLoader, load_mcp_tools
from agents.guidance import ASK_GUIDANCE, GUIDANCE, GuidanceSession
from agents.schemas import CheckResult, Decision, Issue, IssueResult, Review
from config.settings import settings
from data.db import connect
from mcp_server.redact import masked_message
from orchestrator import store
from orchestrator.state import BranchInput, CaseState

# Which branch handles each issue type. "other" always goes to a person.
BRANCH_FOR_TYPE = {"payment_query": "payment", "change_of_rent": "change", "health": "health"}

HANDOFF_LINE = reviewer_agent.HANDOFF_ABOUT
DRAFT_OPENING = reviewer_agent.OPENING

# Each specialist: its spec, how to word its instruction, and the code check on its result.
SPECIALISTS = {
    "payment": (payment_agent.PAYMENT,
                lambda issue, mid, cid, iid: payment_agent.instruction(issue, mid, cid),
                payment_agent.check_payment),
    "change": (change_agent.CHANGE, change_agent.instruction, change_agent.check_change),
    "health": (health_agent.HEALTH, health_agent.instruction, health_agent.check_health),
}


@dataclass(frozen=True)
class Deps:
    """What the steps need from outside. Tests swap the model and the tools.

    Holds the AgentPool: every agent is built once and shared by all the messages this Deps runs."""

    db_path: Path
    mcp_url: str
    model_factory: Callable[[AgentSpec], BaseChatModel] | None = None
    tool_loader: ToolLoader = field(default=load_mcp_tools)
    use_reviewer: bool = True        # False: the day 2 placeholder (the plan's first cut if behind)
    pool: AgentPool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "pool", AgentPool(self.db_path, self.mcp_url, model_factory=self.model_factory,
                                                   tool_loader=self.tool_loader,
                                                   extra_tools={"ask_guidance": ASK_GUIDANCE}))

    @classmethod
    def from_settings(cls, **kw) -> "Deps":
        return cls(db_path=Path(kw.pop("db_path", settings.db_path)),
                   mcp_url=kw.pop("mcp_url", settings.mcp_url), **kw)

    def conn(self):
        return connect(self.db_path)

    async def run(self, spec: AgentSpec, message_id: int, claimant_id: int, instruction: str,
                  guidance: GuidanceSession | None = None) -> RunOutcome:
        """Runs one agent once for this message (the pool's shared agent, a new case token)."""
        return await self.pool.run(spec, message_id, claimant_id, instruction, guidance=guidance)

    def guidance_session(self, message_id: int, claimant_id: int) -> GuidanceSession:
        """Fresh ask_guidance state for one agent on one issue."""
        return GuidanceSession(lambda text: self.run(GUIDANCE, message_id, claimant_id, text))


def _error(step: str, e: BaseException) -> str:
    if isinstance(e, AgentRunError):
        return f"{step}: {e.kind}: {e.detail}"
    return f"{step}: {type(e).__name__}: {e}"


def guarded(step: str):
    """Any exception in the step becomes state.error, which routes to `failed`."""
    def wrap(fn):
        @functools.wraps(fn)
        async def run(self, state):
            try:
                return await fn(self, state)
            except GraphBubbleUp:  # the approval pause (interrupt) must reach LangGraph
                raise
            except Exception as e:  # noqa: BLE001
                return {"status": "failed", "error": _error(step, e)}
        return run
    return wrap


def _issue(d: dict) -> Issue:
    return Issue.model_validate({k: v for k, v in d.items() if k != "id"})


class Steps:
    def __init__(self, deps: Deps):
        self.deps = deps

    # ── load and triage ────────────────────────────────────────────────────────
    @guarded("load_message")
    async def load_message(self, state: CaseState) -> dict:
        conn = self.deps.conn()
        try:
            msg = store.get_message(conn, state["message_id"])
            if msg is None or msg["direction"] != "in":
                raise ValueError(f"no incoming message {state['message_id']}")
            if msg["claimant_id"] != state["claimant_id"]:
                raise ValueError("message belongs to another claimant")
            store.set_status(conn, msg["id"], "received")
            # masked as the agents see it: the triage quote check compares against what the model read,
            # and no identifier reaches the checkpoint or issues.quoted_span
            return {"message_text": masked_message(conn, msg["body"], msg["claimant_id"]).text,
                    "status": "received", "error": None}
        finally:
            conn.close()

    @guarded("triage")
    async def triage(self, state: CaseState) -> dict:
        mid, cid = state["message_id"], state["claimant_id"]
        outcome = await self.deps.run(triage_agent.TRIAGE, mid, cid, triage_agent.instruction(mid, cid))
        checked = triage_agent.check_triage(outcome.result, state["message_text"])
        issues = [i.model_dump() for i in checked.issues]
        conn = self.deps.conn()
        try:
            ids = store.save_issues(conn, mid, issues)
            store.set_status(conn, mid, "triaged")
            vulnerable = any(d["vulnerability"] for d in issues)
            store.record(conn, "orchestrator", "triage_done", mid, cid,
                         reason=f"issues={len(issues)} vulnerable={'yes' if vulnerable else 'no'}")
        finally:
            conn.close()
        return {"issues": [{"id": i, **d} for i, d in zip(ids, issues)],
                "vulnerable": any(d["vulnerability"] for d in issues), "status": "triaged"}

    @guarded("prioritise")
    async def prioritise(self, state: CaseState) -> dict:
        """Moves the message up the queue. The queue (day 4) orders by vulnerable issues first;
        this step records that it happened, before any draft exists."""
        conn = self.deps.conn()
        try:
            store.record(conn, "orchestrator", "prioritise", state["message_id"], state["claimant_id"])
        finally:
            conn.close()
        return {"vulnerable": True}

    # ── branches ───────────────────────────────────────────────────────────────
    async def _specialist(self, name: str, branch: BranchInput) -> dict:
        """Runs one specialist on one issue, with its own ask_guidance tool, then checks its result in
        code. Any failure fails this issue (and so the message, at review), with no partial draft."""
        spec, make_instruction, check = SPECIALISTS[name]
        mid, cid, issue_d = branch["message_id"], branch["claimant_id"], branch["issue"]
        issue = _issue(issue_d)
        session = self.deps.guidance_session(mid, cid)
        change_ids: list[int] = []
        tool_calls = []
        conn = self.deps.conn()
        try:
            store.set_status(conn, mid, "drafting")
            try:
                outcome = await self.deps.run(spec, mid, cid, make_instruction(issue, mid, cid, issue_d.get("id")),
                                              guidance=session)
                result, tool_calls = outcome.result, outcome.tool_calls
                check(result, tool_calls)
                result = result.model_copy(update={"citations": session.check_used(result.citations)})
                change_ids = change_agent.proposed_change_ids(tool_calls)
                out = IssueResult(issue=issue, agent=name, outcome="answered", result=result)
                store.set_issue_status(conn, issue_d.get("id"), "drafted")
            except Exception as e:  # noqa: BLE001
                out = IssueResult(issue=issue, agent=name, outcome="failed", error=_error(name, e))
                store.set_issue_status(conn, issue_d.get("id"), "failed")
                # keep any proposal it made, so the `failed` step can withdraw it
                change_ids = change_agent.proposed_change_ids(tool_calls or getattr(e, "tool_calls", []))
        finally:
            conn.close()
        return {"results": [out.model_dump()], "proposed_change_ids": change_ids, "sources": session.sources,
                "guidance_misses": session.misses}

    async def payment(self, branch: BranchInput) -> dict:
        return await self._specialist("payment", branch)

    async def change(self, branch: BranchInput) -> dict:
        return await self._specialist("change", branch)

    async def health(self, branch: BranchInput) -> dict:
        return await self._specialist("health", branch)

    async def handoff(self, branch: BranchInput) -> dict:
        issue_d = branch["issue"]
        conn = self.deps.conn()
        try:
            store.set_issue_status(conn, issue_d.get("id"), "handed_off")
        finally:
            conn.close()
        out = IssueResult(issue=_issue(issue_d), agent="handoff", outcome="handed_off")
        return {"results": [out.model_dump()]}

    async def gather(self, state: CaseState) -> dict:
        """Runs once, after every branch has finished."""
        return {"status": "drafting"}

    # ── review ─────────────────────────────────────────────────────────────────
    def _ordered_results(self, state: CaseState) -> list[IssueResult]:
        order = [_issue(d).model_dump() for d in state.get("issues", [])]
        return sorted((IssueResult.model_validate(r) for r in state.get("results", [])),
                      key=lambda r: order.index(r.issue.model_dump()) if r.issue.model_dump() in order else 99)

    @guarded("review")
    async def review(self, state: CaseState) -> dict:
        results = self._ordered_results(state)
        failed = [r for r in results if r.outcome == "failed"]
        if failed:
            return {"status": "failed", "error": "; ".join(r.error or "failed" for r in failed), "review": None}
        if not any(r.outcome == "answered" for r in results):  # everything went to a person
            kinds = sorted({r.issue.type for r in results})
            return {"status": "needs_human", "review": None,
                    "handoff_reason": f"no agent answers: {', '.join(kinds)}"}
        if not self.deps.use_reviewer:
            return self._placeholder_review(state, results)

        mid, cid = state["message_id"], state["claimant_id"]
        session = self.deps.guidance_session(mid, cid)
        outcome = await self.deps.run(reviewer_agent.REVIEWER, mid, cid,
                                      reviewer_agent.instruction(mid, cid, results, state.get("vulnerable", False)),
                                      guidance=session)
        review = outcome.result
        if not review.passed:
            notes = review.reasons or [f"{c.check}: {c.note}" for c in review.checklist if not c.passed]
            return {"status": "needs_human", "review": None,
                    "handoff_reason": "reviewer: " + ("; ".join(notes) or "failed")}
        reasons = reviewer_agent.check_review(review, results, outcome.tool_calls, session.cited_ids)
        if reasons:
            return {"status": "needs_human", "review": None,
                    "handoff_reason": "review check: " + "; ".join(reasons)}

        conn = self.deps.conn()
        try:
            draft_id = reviewer_agent.saved_draft_id(outcome.tool_calls)
            if draft_id is not None:  # use the reviewer's saved draft only if it is exactly the passed text
                row = conn.execute("SELECT body FROM drafts WHERE id = ? AND message_id = ?", (draft_id, mid)).fetchone()
                if row is None or row["body"] != review.draft_body:
                    draft_id = None
            store.set_status(conn, mid, "reviewed")
        finally:
            conn.close()
        return {"review": review.model_dump(), "status": "reviewed", "draft_id": draft_id,
                "sources": session.sources, "guidance_misses": session.misses}

    def _placeholder_review(self, state: CaseState, results: list[IssueResult]) -> dict:
        """The day 2 placeholder: joins the explanations, no checks. Used only with use_reviewer=False."""
        answered = [r for r in results if r.outcome == "answered"]
        parts = [DRAFT_OPENING] + [r.result.explanation.strip() for r in answered]
        handed = list(dict.fromkeys(HANDOFF_LINE[r.issue.type] for r in results if r.outcome == "handed_off"))
        if handed:
            parts.append("A member of the team will reply separately about " + _join(handed) + ".")
        citations = list(dict.fromkeys(c for r in answered for c in r.result.citations))
        review = Review(passed=True, draft_body="\n\n".join(parts), citations=citations,
                        checklist=[CheckResult(check="placeholder reviewer", passed=True,
                                               note="the reviewer agent is switched off")])
        conn = self.deps.conn()
        try:
            store.set_status(conn, state["message_id"], "reviewed")
        finally:
            conn.close()
        return {"review": review.model_dump(), "status": "reviewed"}

    # ── approval pause ─────────────────────────────────────────────────────────
    @guarded("save_draft")
    async def save_draft(self, state: CaseState) -> dict:
        """Saves the draft and marks the message awaiting approval. A separate step from `approval`,
        because a step that pauses runs again from its start when resumed."""
        conn = self.deps.conn()
        try:
            review = Review.model_validate(state["review"])
            notes = store.checklist_json([c.model_dump() for c in review.checklist])
            draft_id = state.get("draft_id")
            if draft_id is None:
                draft_id = store.save_draft(conn, state["message_id"], review.draft_body, review.citations, notes)
            else:  # the reviewer saved it with save_draft; add the checklist
                conn.execute("UPDATE drafts SET reviewer_notes = ? WHERE id = ?", (notes, draft_id))
                conn.commit()
            store.record(conn, "orchestrator", "draft_saved", state["message_id"], state["claimant_id"],
                         target=f"draft:{draft_id}")
            store.set_status(conn, state["message_id"], "awaiting_approval")
        finally:
            conn.close()
        return {"draft_id": draft_id, "status": "awaiting_approval"}

    @guarded("approval")
    async def approval(self, state: CaseState) -> dict:
        """Pauses the graph. Resumed with Command(resume=<Decision dict>) by the runner."""
        decision = interrupt({
            "message_id": state["message_id"], "claimant_id": state["claimant_id"],
            "draft_id": state.get("draft_id"), "draft": (state.get("review") or {}).get("draft_body"),
            "proposed_change_ids": state.get("proposed_change_ids", []),
            "vulnerable": state.get("vulnerable", False),
        })
        return {"decision": Decision.model_validate(decision).model_dump()}

    @guarded("apply")
    async def apply(self, state: CaseState) -> dict:
        """The only step that posts to the journal or writes to claimants."""
        decision = Decision.model_validate(state["decision"])
        mid, cid = state["message_id"], state["claimant_id"]
        conn = self.deps.conn()
        try:
            # the reject reason is free text: it is kept on the message (decision_reason), not in the log
            store.record(conn, decision.decided_by, "decision", mid, cid, reason=decision.action)
            if decision.action == "reject":
                store.set_status(conn, mid, "manual_reply")
                withdrawn = store.withdraw_changes(conn, cid, state.get("proposed_change_ids", []))
                if withdrawn:
                    store.record(conn, decision.decided_by, "withdraw_changes", mid, cid,
                                 reason=",".join(map(str, withdrawn)))
                return {"status": "manual_reply"}
            body = decision.edited_body if decision.action == "edit" else state["review"]["draft_body"]
            try:
                reply_id = store.post_reply(conn, mid, body)
                store.apply_changes(conn, cid, state.get("proposed_change_ids", []), decision.decided_by, mid)
                store._audit(conn, decision.decided_by, "reply_posted", f"journal_message:{reply_id}", mid, cid,
                             commit=False)
                conn.execute("UPDATE journal_messages SET status = 'posted' WHERE id = ?", (mid,))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            return {"status": "posted"}
        finally:
            conn.close()

    # ── endings ────────────────────────────────────────────────────────────────
    @staticmethod
    def _withdraw(conn, state: CaseState) -> None:
        withdrawn = store.withdraw_changes(conn, state["claimant_id"], state.get("proposed_change_ids", []))
        if withdrawn:
            store.record(conn, "orchestrator", "withdraw_changes", state["message_id"], state["claimant_id"],
                         reason=",".join(map(str, withdrawn)))

    async def needs_human(self, state: CaseState) -> dict:
        conn = self.deps.conn()
        try:
            store.set_status(conn, state["message_id"], "needs_human", handoff=state.get("handoff_reason"))
            self._withdraw(conn, state)
        finally:
            conn.close()
        return {"status": "needs_human", "review": None}

    async def failed(self, state: CaseState) -> dict:
        error = state.get("error") or "unknown error"
        code = ":".join(p.strip() for p in error.split(":")[:2])[:60]  # e.g. "payment: limit"
        conn = self.deps.conn()
        try:
            store.set_status(conn, state["message_id"], "failed", code)
            self._withdraw(conn, state)
            store.record(conn, "orchestrator", "failed", state["message_id"], state["claimant_id"],
                         allowed=False, reason=code)
        finally:
            conn.close()
        return {"status": "failed", "review": None}


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# ── routing (plain code) ──────────────────────────────────────────────────────

def fan_out(state: CaseState) -> list[Send]:
    """One branch per issue, chosen by type."""
    return [Send(BRANCH_FOR_TYPE.get(i["type"], "handoff"),
                 {"message_id": state["message_id"], "claimant_id": state["claimant_id"], "issue": i})
            for i in state["issues"]]


def ok_or_failed(next_step: str) -> Callable[[CaseState], str]:
    def route(state: CaseState) -> str:
        return "failed" if state.get("error") else next_step
    route.__name__ = f"to_{next_step}"
    return route


def after_triage(state: CaseState) -> Any:
    if state.get("error") or not state.get("issues"):
        return "failed"
    if state.get("vulnerable"):
        return "prioritise"
    return fan_out(state)


def after_prioritise(state: CaseState) -> Any:
    return "failed" if state.get("error") else fan_out(state)


def after_review(state: CaseState) -> str:
    if state.get("error") or state.get("status") == "failed":
        return "failed"
    if state.get("status") == "needs_human":
        return "needs_human"
    return "save_draft"
