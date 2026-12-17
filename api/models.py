"""Request and response shapes for the API (Pydantic)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from agents.schemas import CheckResult, IssueType


class NewMessage(BaseModel):
    claimant_id: int
    body: str = Field(min_length=1, max_length=5000)


class MessageAccepted(BaseModel):
    message_id: int
    status: str


class QueueRow(BaseModel):
    message_id: int
    claimant_name: str
    vulnerable: bool
    issue_types: list[IssueType]
    status: str
    waiting_minutes: int
    created_at: datetime
    failed_reason: str | None = None
    handoff_reason: str | None = None


class IssueView(BaseModel):
    id: int
    type: IssueType
    summary: str
    quoted_span: str
    vulnerable: bool
    confidence: float
    status: str                            # open, drafted, handed_off, failed


class CitationView(BaseModel):
    chunk_id: str
    title: str
    section: str
    source_url: str


class ProposedChangeView(BaseModel):
    id: int
    field: str
    old_value: str | None
    new_value: str
    evidence_required: str | None
    status: str                            # pending, approved, rejected


class TrailRow(BaseModel):
    step: str
    model: str | None
    effort: str | None
    seconds: float
    cost_usd: float
    tool_calls: list[tuple[str, bool]]     # (tool, allowed)
    outcome: str


class DecisionView(BaseModel):
    action: str                            # approve, edit, reject
    decided_by: str
    decided_at: datetime
    posted_body: str | None
    reason: str | None = None


class MessageDetail(BaseModel):
    message_id: int
    claimant_id: int
    claimant_name: str
    body: str
    created_at: datetime
    waiting_minutes: int
    status: str
    vulnerable: bool
    failed_reason: str | None
    handoff_reason: str | None
    claimant_summary: dict                 # health status only, never conditions
    issues: list[IssueView]
    draft_id: int | None
    draft_body: str | None
    citations: list[CitationView]
    checklist: list[CheckResult]
    proposed_changes: list[ProposedChangeView]
    trail: list[TrailRow]
    decision: DecisionView | None


class EditRequest(BaseModel):
    edited_body: str = Field(min_length=1, max_length=5000)


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class DecisionResult(BaseModel):
    message_id: int
    status: str
