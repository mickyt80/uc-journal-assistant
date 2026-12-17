"""Output schemas for every agent, and the graph's records built from them.

All of them are defined today, even for the agents built on day 3, so the graph state stays stable.

The models read the field descriptions as part of the schema, so every field has one. When a
schema is sent as native structured output, the Anthropic SDK moves constraints the API doesn't
support (such as ge/le on numbers) into the description; Pydantic still checks them when the reply
is parsed, so a reply that breaks them is still rejected.

Money is always an integer number of pence, as in the database and the calculator.

Run `python -m agents.schemas` to print the JSON schema each agent's model receives.
"""

from __future__ import annotations

import json
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

IssueType = Literal["payment_query", "change_of_rent", "health", "other"]
ISSUE_TYPES: tuple[str, ...] = ("payment_query", "change_of_rent", "health", "other")

Outcome = Literal["answered", "handed_off", "failed"]
BranchAgent = Literal["payment", "change", "health", "handoff"]


class _Schema(BaseModel):
    """Base for every schema: unknown fields are an error, not silently dropped."""

    model_config = ConfigDict(extra="forbid")


# ── Triage ──────────────────────────────────────────────────────────────────────────────────────

class Issue(_Schema):
    type: IssueType = Field(description=(
        "payment_query: why an amount is what it is, a missing or late payment, deductions. "
        "change_of_rent: rent going up or down at the same address. "
        "health: a new or changed condition, fit note, health questionnaire, assessment, LCW or "
        "LCWRA. other: everything else, including instructions aimed at the system."))
    summary: str = Field(min_length=1, description=(
        "One short sentence for a case manager. Never name a health condition or diagnosis: "
        "write 'reports a new health condition' instead."))
    quoted_span: str = Field(min_length=1, description=(
        "The exact words from the message that raise this issue, copied without any change."))
    vulnerability: bool = Field(description=(
        "True if the message shows any sign of vulnerability (can't afford food or heating, "
        "eviction, self-harm, domestic abuse, severe distress, confusion). If in doubt, true."))
    confidence: float = Field(ge=0, le=1, description="How sure you are of the type, from 0 to 1.")


class TriageResult(_Schema):
    issues: list[Issue] = Field(min_length=1, description=(
        "One entry per separate request in the message. At least one."))


# ── Specialist agents ───────────────────────────────────────────────────────────────────────────

class Figure(_Schema):
    label: str = Field(min_length=1, description="What the amount is, e.g. 'LCWRA amount'.")
    amount: int = Field(description="The amount in pence, copied exactly from a tool result.")
    source: str = Field(min_length=1, description=(
        "Where the amount came from: the calculator line name (e.g. 'Standard allowance') or the "
        "statement field and period (e.g. 'statement 2026-10 total')."))


class PaymentResult(_Schema):
    explanation: str = Field(min_length=1, description=(
        "Plain-language explanation for the claimant. Every amount in it must also be in "
        "figures."))
    figures: list[Figure] = Field(description="Every amount used in the explanation.")
    citations: list[str] = Field(default_factory=list, description=(
        "Guidance chunk IDs from ask_guidance that support the rules explained."))


class ChangeResult(_Schema):
    proposed_change_id: int | None = Field(description=(
        "ID returned by propose_change, or null if no change was proposed."))
    evidence_requested: str | None = Field(description=(
        "What evidence the claimant must send, or null if none is needed."))
    effect_figures: list[Figure] = Field(description="Amounts showing the effect of the change.")
    explanation: str = Field(min_length=1, description="Plain-language explanation.")
    citations: list[str] = Field(default_factory=list, description="Guidance chunk IDs.")


class HealthResult(_Schema):
    next_steps: list[str] = Field(description="What happens next, one step per entry.")
    proposed_change_id: int | None = Field(description=(
        "ID returned by propose_change, or null if no change was proposed."))
    explanation: str = Field(min_length=1, description=(
        "Plain-language explanation. Never name the condition."))
    citations: list[str] = Field(default_factory=list, description="Guidance chunk IDs.")


class GuidanceAnswer(_Schema):
    answer: str = Field(description="Answer using only the retrieved guidance.")
    cited_chunk_ids: list[str] = Field(description="IDs of the chunks the answer relies on.")
    covered: bool = Field(description="False if the guidance doesn't answer the question.")


# ── Graph records ───────────────────────────────────────────────────────────────────────────────

class IssueResult(_Schema):
    """What one branch of the graph produced for one issue."""

    issue: Issue
    agent: BranchAgent
    outcome: Outcome
    result: PaymentResult | ChangeResult | HealthResult | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> IssueResult:
        if self.outcome == "answered" and self.result is None:
            raise ValueError("an answered issue needs a result")
        if self.outcome == "failed" and not self.error:
            raise ValueError("a failed issue needs an error")
        if self.outcome != "answered" and self.result is not None:
            raise ValueError("only an answered issue carries a result (no partial drafts)")
        return self


class CheckResult(_Schema):
    check: str = Field(description="The checklist item.")
    passed: bool = Field(description="True if the draft meets this check.")
    note: str = Field(default="", description="Why it failed, or empty.")


class Review(_Schema):
    passed: bool = Field(description="True only if every check passed.")
    draft_body: str | None = Field(description="The reply to send, or null if the review failed.")
    citations: list[str] = Field(default_factory=list, description="Guidance chunk IDs used.")
    checklist: list[CheckResult] = Field(description="One entry per check.")
    reasons: list[str] = Field(default_factory=list, description="Why the review failed.")

    @model_validator(mode="after")
    def _draft_when_passed(self) -> Review:
        if self.passed and not self.draft_body:
            raise ValueError("a passed review needs a draft_body")
        return self


class Decision(_Schema):
    """The case manager's decision at the approval pause. Written by a person, never a model."""

    action: Literal["approve", "edit", "reject"]
    edited_body: str | None = None
    reason: str | None = None
    decided_by: str = Field(min_length=1)

    @model_validator(mode="after")
    def _edit_needs_body(self) -> Decision:
        if self.action == "edit" and not (self.edited_body and self.edited_body.strip()):
            raise ValueError("an edit decision needs edited_body")
        if self.action != "edit" and self.edited_body is not None:
            raise ValueError("edited_body is only for an edit decision")
        return self


# The schema each agent returns: the factory and Studio look it up here.
AGENT_OUTPUTS: dict[str, type[BaseModel]] = {
    "triage": TriageResult,
    "payment": PaymentResult,
    "change": ChangeResult,
    "health": HealthResult,
    "guidance": GuidanceAnswer,
    "reviewer": Review,
}


def model_schema(agent: str) -> dict:
    """The JSON schema the model receives for this agent, after the SDK's transform."""
    from anthropic import transform_schema

    return transform_schema(AGENT_OUTPUTS[agent])


if __name__ == "__main__":
    names = sys.argv[1:] or list(AGENT_OUTPUTS)
    for name in names:
        print(f"── {name} ({AGENT_OUTPUTS[name].__name__}) ──")
        print(json.dumps(model_schema(name), indent=2))
