"""The graph's own database reads and writes (the agents go through the MCP server instead).

Writes here:
  * the incoming message's status (the queue), issues, drafts: bookkeeping by every step;
  * an outgoing journal message and changes to `claimants`: ONLY through `post_reply` and
    `apply_changes`, which only the graph's `apply` step calls, after a person's decision.

Audit rows (day 4): message received, triage done, draft saved, decision, change applied, reply
posted, failed. IDs, counts, field names and values only: never message or reply text.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from mcp_server import audit
from mcp_server.guards import CHANGE_FIELDS, SERVER_SET_FIELDS

APPLICABLE_FIELDS = set(CHANGE_FIELDS) | set(SERVER_SET_FIELDS)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def insert_message(conn: sqlite3.Connection, claimant_id: int, body: str) -> int:
    if conn.execute("SELECT 1 FROM claimants WHERE id = ?", (claimant_id,)).fetchone() is None:
        raise ValueError(f"claimant {claimant_id} not found")
    mid = conn.execute("INSERT INTO journal_messages (claimant_id, direction, body, status, created_at) "
                       "VALUES (?, 'in', ?, 'received', ?)", (claimant_id, body, now_iso())).lastrowid
    conn.commit()
    record(conn, "claimant", "message_received", mid, claimant_id)
    return mid


def get_message(conn: sqlite3.Connection, message_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM journal_messages WHERE id = ?", (message_id,)).fetchone()


def set_status(conn: sqlite3.Connection, message_id: int, status: str, reason: str | None = None,
               handoff: str | None = None) -> None:
    conn.execute("UPDATE journal_messages SET status = ?, failed_reason = ?, handoff_reason = ? WHERE id = ?",
                 (status, reason if status == "failed" else None,
                  handoff[:500] if handoff and status == "needs_human" else None, message_id))
    conn.commit()


def claim_for_decision(conn: sqlite3.Connection, message_id: int, status: str, decided_by: str | None = None,
                       reason: str | None = None) -> bool:
    """Atomically move a paused message from awaiting_approval to the decision status, recording who
    decided. False if it isn't awaiting approval (not paused, or already decided): a decision counts once."""
    cur = conn.execute("UPDATE journal_messages SET status = ?, decided_by = ?, decided_at = ?, decision_reason = ? "
                       "WHERE id = ? AND status = 'awaiting_approval'",
                       (status, decided_by, now_iso(), (reason or None) and reason[:1000], message_id))
    conn.commit()
    return cur.rowcount == 1


def save_issues(conn: sqlite3.Connection, message_id: int, issues: list[dict]) -> list[int]:
    ids = [conn.execute("INSERT INTO issues (message_id, type, summary, quoted_span, vulnerability, confidence) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (message_id, i["type"], i["summary"], i["quoted_span"], int(i["vulnerability"]),
                         i["confidence"])).lastrowid
           for i in issues]
    conn.commit()
    return ids


def set_issue_status(conn: sqlite3.Connection, issue_id: int | None, status: str) -> None:
    if issue_id is not None:
        conn.execute("UPDATE issues SET status = ? WHERE id = ?", (status, issue_id))
        conn.commit()


def save_draft(conn: sqlite3.Connection, message_id: int, body: str, citations: list[str],
               notes: str | None = None) -> int:
    """notes: the reviewer's checklist as JSON (see checklist_json)."""
    did = conn.execute("INSERT INTO drafts (message_id, body, citations, reviewer_notes, created_at) "
                       "VALUES (?, ?, ?, ?, ?)", (message_id, body, json.dumps(citations), notes, now_iso())).lastrowid
    conn.commit()
    return did


def post_reply(conn: sqlite3.Connection, message_id: int, body: str) -> int:
    """The outgoing journal message. Called only by the apply step."""
    msg = get_message(conn, message_id)
    return conn.execute("INSERT INTO journal_messages (claimant_id, direction, body, status, created_at, replies_to) "
                        "VALUES (?, 'out', ?, 'posted', ?, ?)",
                        (msg["claimant_id"], body, now_iso(), message_id)).lastrowid


def checklist_json(checklist: list[dict]) -> str:
    return json.dumps([{"check": c["check"], "passed": bool(c["passed"]), "note": c.get("note")} for c in checklist])


def apply_changes(conn: sqlite3.Connection, claimant_id: int, change_ids: list[int],
                  actor: str = "orchestrator", message_id: int | None = None) -> list[int]:
    """Apply pending proposed changes to the claimant record. Called only by the apply step.
    Server-set fields first, so the record's checks hold (a health status needs its declared date).

    A change that needs evidence is NOT applied: it stays pending, "evidence awaited". Recording
    that the evidence arrived is out of scope this week (a case manager does it in the real system).
    Each applied change gets a `change_applied` audit row: field, old value, new value."""
    if not change_ids:
        return []
    marks = ",".join("?" * len(change_ids))
    rows = conn.execute(f"SELECT * FROM proposed_changes WHERE id IN ({marks}) AND claimant_id = ? "
                        "AND status = 'pending' AND evidence_required IS NULL", (*change_ids, claimant_id)).fetchall()
    rows = sorted(rows, key=lambda r: (r["field"] not in SERVER_SET_FIELDS, r["id"]))
    applied = []
    for r in rows:
        if r["field"] not in APPLICABLE_FIELDS:  # never happens: the server refuses other fields
            continue
        value: object = int(r["new_value"]) if r["field"] == "housing_costs" else r["new_value"]
        conn.execute(f"UPDATE claimants SET {r['field']} = ? WHERE id = ?", (value, claimant_id))
        conn.execute("UPDATE proposed_changes SET status = 'approved', decided_at = ? WHERE id = ?",
                     (now_iso(), r["id"]))
        _audit(conn, actor, "change_applied", f"proposed_change:{r['id']}", message_id, claimant_id,
               f"{r['field']}: {r['old_value']} -> {r['new_value']}", commit=False)
        applied.append(r["id"])
    return applied


def withdraw_changes(conn: sqlite3.Connection, claimant_id: int, change_ids: list[int]) -> list[int]:
    """Close pending proposals that will never be approved through this message (the reply was
    rejected, or the message failed or went to a person). They are marked rejected; nothing changes."""
    if not change_ids:
        return []
    marks = ",".join("?" * len(change_ids))
    ids = [r["id"] for r in conn.execute(f"SELECT id FROM proposed_changes WHERE id IN ({marks}) AND claimant_id = ? "
                                         "AND status = 'pending'", (*change_ids, claimant_id))]
    for i in ids:
        conn.execute("UPDATE proposed_changes SET status = 'rejected', decided_at = ? WHERE id = ?", (now_iso(), i))
    conn.commit()
    return ids


def record(conn, actor: str, action: str, message_id: int, claimant_id: int, allowed: bool = True,
           reason: str | None = None, target: str | None = None) -> None:
    audit.record(conn, actor, action, target or f"message:{message_id}", allowed=allowed, reason=reason,
                 message_id=message_id, claimant_id=claimant_id)


def _audit(conn, actor, action, target, message_id, claimant_id, reason=None, commit=True) -> None:
    """An audit row inside the caller's transaction (commit=False): it is rolled back with the
    work if the work fails, so the log never says a change was applied when it wasn't."""
    conn.execute("INSERT INTO audit_log (actor, action, target, message_id, claimant_id, result, reason, timestamp) "
                 "VALUES (?, ?, ?, ?, ?, 'allowed', ?, ?)",
                 (actor, action, target, message_id, claimant_id, reason, now_iso()))
    if commit:
        conn.commit()
