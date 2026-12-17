"""Audit log: one row per tool call, allowed or refused.

Stores IDs, tool names and short refusal codes only: never message text, argument values or health
details.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def record(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    target: str | None,
    allowed: bool,
    reason: str | None = None,
    message_id: int | None = None,
    claimant_id: int | None = None,
) -> None:
    """Write one audit row and commit it straight away, so a refusal is logged even if the work fails."""
    conn.execute(
        "INSERT INTO audit_log (actor, action, target, message_id, claimant_id, result, reason, timestamp) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (actor, action, target, message_id, claimant_id, "allowed" if allowed else "refused", reason, now_iso()),
    )
    conn.commit()
