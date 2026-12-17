"""Guards: the checks every tool call passes before it does any work.

The server holds the controls; prompts are only a second layer. A guard either returns normally or
raises Refused with a short message that is safe to show to the agent. Refusals never reveal whether
another claimant or message exists.
"""

from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

AgentName = Literal["triage", "payment", "change", "health", "guidance", "reviewer"]
AGENTS: tuple[str, ...] = ("triage", "payment", "change", "health", "guidance", "reviewer")

TOKEN_HEADER = "x-case-token"
TOKEN_TTL = timedelta(minutes=30)

# PLAN.md section 4.
TOOL_ALLOWLIST: dict[str, set[str]] = {
    "triage":   {"read_message", "read_claimant_summary"},
    "payment":  {"read_message", "read_claimant_summary", "read_statements", "calculate_award"},
    "change":   {"read_message", "read_claimant_summary", "calculate_award", "propose_change"},
    "health":   {"read_message", "read_claimant_summary", "propose_change"},
    "guidance": {"search_guidance"},
    "reviewer": {"read_message", "calculate_award", "save_draft"},
}

# Fields each agent may propose a change to. Everything else is refused for every agent.
CHANGE_FIELDS: dict[str, str] = {"housing_costs": "change", "work_capability": "health"}
SERVER_SET_FIELDS = {"health_declared_on"}  # set by the server, never by an agent


@dataclass(frozen=True)
class Case:
    token: str
    message_id: int
    claimant_id: int
    agent: str


class Refused(Exception):
    """Raised by a guard. `str(exc)` is safe to show to the agent; `code` goes in the audit log."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


# ------------------------------------------------------------------ tokens
def issue_case_token(conn: sqlite3.Connection, message_id: int, agent: str,
                     ttl: timedelta = TOKEN_TTL) -> str:
    """Create a token for one agent and one message. Used by the graph (day 2) and the tests."""
    if agent not in AGENTS:
        raise ValueError(f"unknown agent {agent!r}")
    row = conn.execute("SELECT claimant_id FROM journal_messages WHERE id = ?", (message_id,)).fetchone()
    if row is None:
        raise ValueError(f"message {message_id} not found")
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    conn.execute(
        "INSERT INTO case_tokens (token, message_id, claimant_id, agent, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (token, message_id, row["claimant_id"], agent, _iso(now), _iso(now + ttl)),
    )
    conn.commit()
    return token


def case_from_headers(conn: sqlite3.Connection, headers: dict[str, str]) -> Case:
    """Steps 1-2: read the token from the headers and look up its message, claimant and agent."""
    token = {k.lower(): v for k, v in (headers or {}).items()}.get(TOKEN_HEADER, "").strip()
    if not token:
        raise Refused("no_token", "No case token. This tool can only be used inside a case.")
    row = conn.execute(
        "SELECT token, message_id, claimant_id, agent, expires_at FROM case_tokens WHERE token = ?", (token,)
    ).fetchone()
    if row is None:
        raise Refused("unknown_token", "Case token not recognised.")
    if row["expires_at"] <= _iso(_utcnow()):
        raise Refused("expired_token", "Case token has expired.")
    return Case(token=row["token"], message_id=row["message_id"], claimant_id=row["claimant_id"], agent=row["agent"])


# ------------------------------------------------------------------ scope
def require_tool(case: Case, tool: str) -> None:
    """Step 3: the tool must be on this agent's allowlist."""
    if tool not in TOOL_ALLOWLIST.get(case.agent, set()):
        raise Refused("tool_not_allowed", f"Tool '{tool}' is not available to the {case.agent} agent.")


def require_id(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise Refused("invalid_input", f"{name} must be a positive whole number.")
    return value


def require_claimant(case: Case, claimant_id) -> None:
    """Step 4: the claimant must be the one in this case. Same message whether or not they exist."""
    if require_id(claimant_id, "claimant_id") != case.claimant_id:
        raise Refused("wrong_claimant", "Claimant not in this case.")


def require_message(case: Case, message_id) -> None:
    if require_id(message_id, "message_id") != case.message_id:
        raise Refused("wrong_message", "Message not in this case.")


def require_pence(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Refused("invalid_input", f"{name} must be a whole number of pence, 0 or more.")
    return value


# ------------------------------------------------------------------ changes
@dataclass(frozen=True)
class CheckedChange:
    """What propose_change will write: one pending row, plus any rows the server adds itself."""

    field: str
    old_value: str | None
    new_value: str
    evidence_required: str | None
    server_rows: tuple[tuple[str, str | None, str], ...] = ()  # (field, old_value, new_value)


def check_change(case: Case, claimant: dict, field: str, new_value, evidence: str | None,
                 message_date: str, rent_evidence_threshold: int) -> CheckedChange:
    """Field rules: rent for the change agent; none -> assessment_pending for the health agent."""
    if field in SERVER_SET_FIELDS:
        raise Refused("field_not_allowed", f"'{field}' is set by the server, not by an agent.")
    owner = CHANGE_FIELDS.get(field)
    if owner is None:
        raise Refused("field_not_allowed", f"'{field}' cannot be changed by this assistant. "
                                           "A case manager must handle it.")
    if owner != case.agent:
        raise Refused("field_not_allowed", f"The {case.agent} agent cannot propose changes to '{field}'.")
    evidence = (evidence or "").strip() or None

    if field == "housing_costs":
        try:
            new_rent = int(new_value)
        except (TypeError, ValueError):
            raise Refused("invalid_input", "housing_costs must be a whole number of pence.") from None
        if str(new_value).strip() != str(new_rent) or new_rent <= 0:
            raise Refused("invalid_input", "housing_costs must be a positive whole number of pence.")
        old_rent = claimant["housing_costs"]
        if new_rent == old_rent:
            raise Refused("no_change", "That is already the recorded rent.")
        if new_rent - old_rent > rent_evidence_threshold and not evidence:
            raise Refused("evidence_required",
                          f"A rent increase of more than £{rent_evidence_threshold / 100:.2f} a month needs "
                          "evidence (for example a tenancy agreement or rent letter). Say what evidence is needed.")
        return CheckedChange(field, str(old_rent), str(new_rent), evidence)

    # field == "work_capability" (health agent)
    if new_value != "assessment_pending":
        raise Refused("field_not_allowed", "The only health change allowed is 'none' to 'assessment_pending'. "
                                           "LCW and LCWRA come from an assessment decision.")
    if claimant["work_capability"] != "none":
        raise Refused("wrong_current_value", "A health status is already recorded for this claimant; "
                                             "no change can be proposed.")
    return CheckedChange(
        field, "none", "assessment_pending", evidence,
        server_rows=(("health_declared_on", claimant["health_declared_on"], message_date),),
    )
