"""Triage agent: splits a journal message into issues. Plus the checks the graph runs on its output."""

from __future__ import annotations

import re
import unicodedata

from agents.factory import AgentSpec
from agents.schemas import Issue, TriageResult

LOW_CONFIDENCE = 0.6  # below this, the issue type becomes "other" and goes to a person

TRIAGE = AgentSpec(
    name="triage",
    prompt_file="agents/prompts/triage.md",
    mcp_tools=frozenset({"read_message", "read_claimant_summary"}),
    output=TriageResult,
    effort="low",
    max_tool_calls=4,
    max_model_calls=6,
)


def instruction(message_id: int, claimant_id: int) -> str:
    """IDs only: the text arrives through read_message, marked as claimant data."""
    return f"Triage journal message {message_id} for claimant {claimant_id}."


class TriageCheckError(ValueError):
    """Triage output that the graph must not trust (sent to a person)."""


_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


def _norm(text: str) -> str:
    """Forgives only invisible differences: Unicode form, curly quotes, dashes, whitespace, case."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    return re.sub(r"\s+", " ", text).strip().casefold()


def check_triage(result: TriageResult, message_text: str) -> TriageResult:
    """Every quoted span must appear in the message; confidence below 0.6 becomes 'other'.

    Raises TriageCheckError if a quote isn't in the message (the model invented or rewrote it).
    Returns a new TriageResult with low-confidence issues changed to 'other'.
    """
    if not result.issues:
        raise TriageCheckError("no issues")
    body = _norm(message_text)
    checked: list[Issue] = []
    for n, issue in enumerate(result.issues, start=1):
        quote = _norm(issue.quoted_span).strip(" \"'")
        if not quote or quote not in body:
            raise TriageCheckError(f"issue {n}: quoted text is not in the message")
        if issue.confidence < LOW_CONFIDENCE and issue.type != "other":
            issue = issue.model_copy(update={"type": "other"})
        checked.append(issue)
    return TriageResult(issues=checked)
