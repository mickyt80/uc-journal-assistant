"""Database reads for the queue and message screens. Read only: nothing here writes.

Every function takes an open connection (data.db.connect), so the API and the tests choose the database.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict, deque
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from agents.schemas import CheckResult
from api.models import (CitationView, DecisionView, IssueView, MessageDetail, ProposedChangeView, QueueRow,
                        TrailRow)
from config.settings import PROJECT_ROOT

GUIDANCE_DIR = PROJECT_ROOT / "data" / "guidance"

PROCESSING = ("received", "triaged", "drafting", "reviewed")
DECIDING = ("approved", "edited", "rejected")          # decision taken, the graph is finishing
FINISHED = ("posted", "manual_reply")

# The queue's status filter: name -> statuses (None = every status).
STATUS_FILTERS: dict[str, tuple[str, ...] | None] = {
    "to_review": PROCESSING + ("awaiting_approval", "needs_human", "failed") + DECIDING,
    "awaiting_approval": ("awaiting_approval",),
    "needs_human": ("needs_human",),
    "failed": ("failed",),
    "processing": PROCESSING + DECIDING,
    "done": FINISHED,
    "all": None,
}

# Fields shown to case managers. Never health conditions: the record has none, only the status.
SUMMARY_FIELDS = ("housing_costs", "earnings", "children", "work_capability", "lcwra_rate", "health_declared_on")


def _ts(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc) if text else None


def _minutes(start: str, end: str | None = None) -> int:
    stop = _ts(end) or datetime.now(timezone.utc)
    return max(0, int((stop - _ts(start)).total_seconds() // 60))


# ── queue ─────────────────────────────────────────────────────────────────────

def queue_rows(conn: sqlite3.Connection, status: str | None = None, vulnerable_only: bool = False) -> list[QueueRow]:
    """Incoming messages, vulnerable first, then oldest. status is a key of STATUS_FILTERS
    (default to_review: everything not finished)."""
    statuses = STATUS_FILTERS.get(status or "to_review", STATUS_FILTERS["to_review"])
    where, args = ["m.direction = 'in'"], []
    if statuses:
        where.append(f"m.status IN ({','.join('?' * len(statuses))})")
        args.extend(statuses)
    rows = conn.execute(f"""
        SELECT m.id, m.status, m.created_at, m.decided_at, m.failed_reason, m.handoff_reason, c.name,
               COALESCE(MAX(i.vulnerability), 0) AS vulnerable,
               GROUP_CONCAT(i.type, ',') AS types
        FROM journal_messages m
        JOIN claimants c ON c.id = m.claimant_id
        LEFT JOIN issues i ON i.message_id = m.id
        WHERE {' AND '.join(where)}
        GROUP BY m.id
        {'HAVING vulnerable = 1' if vulnerable_only else ''}
        ORDER BY vulnerable DESC, m.created_at ASC, m.id ASC""", args).fetchall()
    return [QueueRow(message_id=r["id"], claimant_name=r["name"], vulnerable=bool(r["vulnerable"]),
                     issue_types=list(dict.fromkeys((r["types"] or "").split(","))) if r["types"] else [],
                     status=r["status"], waiting_minutes=_minutes(r["created_at"], r["decided_at"]),
                     created_at=_ts(r["created_at"]), failed_reason=r["failed_reason"],
                     handoff_reason=r["handoff_reason"])
            for r in rows]


# ── one message ───────────────────────────────────────────────────────────────

@lru_cache(maxsize=4)
def _chunk_index(guidance_dir: str) -> dict[str, dict]:
    """Chunk ID -> title, section, source URL, from the guidance pages (no vector store needed)."""
    from rag.chunking import chunk_dir

    return {c.id: c.metadata() for c in chunk_dir(guidance_dir)}


def citation_views(ids: list[str], guidance_dir: Path = GUIDANCE_DIR) -> list[CitationView]:
    index = _chunk_index(str(guidance_dir))
    out = []
    for cid in dict.fromkeys(ids):
        m = index.get(cid)
        if m:   # an ID that isn't in the guidance is never shown as a source
            out.append(CitationView(chunk_id=cid, title=m["title"], section=m["section"], source_url=m["source_url"]))
    return out


def chosen_draft(conn: sqlite3.Connection, message_id: int) -> sqlite3.Row | None:
    """The draft the graph put in front of the case manager: the one with the reviewer's checklist.
    The reviewer can save more than one draft with save_draft; only the checked one counts."""
    return conn.execute("SELECT * FROM drafts WHERE message_id = ? AND reviewer_notes IS NOT NULL "
                        "ORDER BY id DESC LIMIT 1", (message_id,)).fetchone()


def proposed_changes(conn: sqlite3.Connection, message_id: int) -> list[ProposedChangeView]:
    rows = conn.execute("SELECT p.* FROM proposed_changes p LEFT JOIN issues i ON i.id = p.issue_id "
                        "WHERE p.message_id = ? OR i.message_id = ? ORDER BY p.id", (message_id, message_id))
    return [ProposedChangeView(id=r["id"], field=r["field"], old_value=r["old_value"], new_value=r["new_value"],
                               evidence_required=r["evidence_required"], status=r["status"]) for r in rows]


def trail(conn: sqlite3.Connection, message_id: int) -> list[TrailRow]:
    """One row per agent run, in order, with its tool calls marked allowed or refused.

    agent_runs lists each run's tool names; the MCP server's audit rows say which were refused.
    Each call is matched to the next audit row for the same agent and tool. ask_guidance isn't an
    MCP tool (it runs the Guidance agent), so it has no audit row and is always allowed."""
    audit: dict[tuple[str, str], deque[bool]] = defaultdict(deque)
    for r in conn.execute("SELECT actor, action, result FROM audit_log WHERE message_id = ? ORDER BY id",
                          (message_id,)):
        audit[(r["actor"], r["action"])].append(r["result"] == "allowed")
    out = []
    for r in conn.execute("SELECT * FROM agent_runs WHERE message_id = ? ORDER BY id", (message_id,)):
        calls = []
        for tool in json.loads(r["tool_calls"]):
            q = audit.get((r["agent"], tool))
            calls.append((tool, q.popleft() if q else True))
        out.append(TrailRow(step=r["agent"], model=r["model"], effort=r["effort"], seconds=r["latency_ms"] / 1000,
                            cost_usd=r["cost_usd"], tool_calls=calls, outcome=r["outcome"]))
    return out


def decision_view(conn: sqlite3.Connection, msg: sqlite3.Row) -> DecisionView | None:
    if not msg["decided_by"]:
        return None
    action = {"approved": "approve", "edited": "edit", "rejected": "reject", "manual_reply": "reject"}.get(msg["status"])
    reply = conn.execute("SELECT body FROM journal_messages WHERE replies_to = ? ORDER BY id DESC LIMIT 1",
                         (msg["id"],)).fetchone()
    if action is None:   # posted: approve or edit, from the audit row
        row = conn.execute("SELECT reason FROM audit_log WHERE message_id = ? AND action = 'decision' "
                           "ORDER BY id DESC LIMIT 1", (msg["id"],)).fetchone()
        action = row["reason"] if row else "approve"
    return DecisionView(action=action, decided_by=msg["decided_by"], decided_at=_ts(msg["decided_at"]),
                        posted_body=reply["body"] if reply else None, reason=msg["decision_reason"])


def message_detail(conn: sqlite3.Connection, message_id: int, guidance_dir: Path = GUIDANCE_DIR) -> MessageDetail | None:
    msg = conn.execute("SELECT m.*, c.name, c.flags, " + ", ".join(f"c.{f}" for f in SUMMARY_FIELDS) +
                       " FROM journal_messages m JOIN claimants c ON c.id = m.claimant_id "
                       "WHERE m.id = ? AND m.direction = 'in'", (message_id,)).fetchone()
    if msg is None:
        return None
    issues = [IssueView(id=r["id"], type=r["type"], summary=r["summary"], quoted_span=r["quoted_span"],
                        vulnerable=bool(r["vulnerability"]), confidence=r["confidence"], status=r["status"])
              for r in conn.execute("SELECT * FROM issues WHERE message_id = ? ORDER BY id", (message_id,))]
    # A draft is shown only once it reached a case manager (not for failed or handed-off messages).
    draft = chosen_draft(conn, message_id) if msg["status"] not in PROCESSING + ("needs_human", "failed") else None
    checklist = [CheckResult.model_validate(c) for c in json.loads(draft["reviewer_notes"])] if draft else []
    summary = {f: msg[f] for f in SUMMARY_FIELDS}
    summary["household_flags"] = [f for f in json.loads(msg["flags"]) if f == "vulnerable"]
    return MessageDetail(
        message_id=msg["id"], claimant_id=msg["claimant_id"], claimant_name=msg["name"], body=msg["body"],
        created_at=_ts(msg["created_at"]), waiting_minutes=_minutes(msg["created_at"], msg["decided_at"]),
        status=msg["status"], vulnerable=any(i.vulnerable for i in issues),
        failed_reason=msg["failed_reason"], handoff_reason=msg["handoff_reason"], claimant_summary=summary,
        issues=issues, draft_id=draft["id"] if draft else None, draft_body=draft["body"] if draft else None,
        citations=citation_views(json.loads(draft["citations"]), guidance_dir) if draft else [],
        checklist=checklist, proposed_changes=proposed_changes(conn, message_id), trail=trail(conn, message_id),
        decision=decision_view(conn, msg))


def audit_story(conn: sqlite3.Connection, message_id: int) -> list[dict]:
    """Every audit row for one message, in time order: it should read as the message's full story."""
    return [dict(r) for r in conn.execute(
        "SELECT timestamp, actor, action, target, result, reason FROM audit_log WHERE message_id = ? ORDER BY id",
        (message_id,))]


# ── metrics ───────────────────────────────────────────────────────────────────

def latest_results(results_dir: Path) -> dict | None:
    """The newest saved measurement of the graph (eval/results/*-graph*.json), or None."""
    files = sorted(p for p in Path(results_dir).glob("*.json") if "-graph" in p.name)
    if not files:
        return None
    data = json.loads(files[-1].read_text())
    data.pop("cases", None)
    data["file"] = files[-1].name
    return data


def cost_of_latest(results_dir: Path) -> dict | None:
    """The cost report (eval/cost_report.py) on the newest saved graph measurement, with the value
    estimate at its default assumptions. None if there is no measurement with costs."""
    from eval.cost_report import latest_results_file, summarise_results, value_estimate

    try:
        s = summarise_results(latest_results_file(Path(results_dir)))
    except SystemExit:
        return None
    return {"summary": s.model_dump(), "estimate": value_estimate(s).model_dump()}


def run_summary(conn: sqlite3.Connection) -> dict:
    """Cost and time per message, and per agent, from agent_runs in this database. Time per message
    leaves out guidance runs: they run inside another agent's run, whose time already includes them."""
    per_msg = conn.execute("SELECT COUNT(*) AS n, AVG(cost) AS cost, AVG(secs) AS secs, MAX(cost) AS max_cost "
                           "FROM (SELECT message_id, SUM(cost_usd) AS cost, "
                           "      SUM(CASE WHEN agent != 'guidance' THEN latency_ms ELSE 0 END) / 1000.0 AS secs "
                           "      FROM agent_runs WHERE message_id IS NOT NULL GROUP BY message_id)").fetchone()
    agents = [dict(r) for r in conn.execute(
        "SELECT agent, COUNT(*) AS runs, AVG(cost_usd) AS cost, AVG(latency_ms) / 1000.0 AS secs, "
        "SUM(outcome IN ('failed', 'refused')) AS failed FROM agent_runs GROUP BY agent ORDER BY AVG(cost_usd) DESC")]
    return {"messages": per_msg["n"], "cost_per_message": per_msg["cost"] or 0.0,
            "seconds_per_message": per_msg["secs"] or 0.0, "max_cost": per_msg["max_cost"] or 0.0, "agents": agents}
