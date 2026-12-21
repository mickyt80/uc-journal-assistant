"""Graph state.

The state holds plain dicts and lists (the schemas' `model_dump()`), not Pydantic objects, so the
SQLite checkpointer can save and reload it without registering classes. Nodes validate with the
schemas when they read it (`Issue.model_validate(...)`).
"""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict


def merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


class CaseState(TypedDict, total=False):
    message_id: int
    claimant_id: int
    message_text: str                                  # masked (mcp_server.redact), for the triage quote check; never logged
    issues: list[dict]                                 # Issue dicts, each with its issues-table "id"
    vulnerable: bool
    results: Annotated[list[dict], operator.add]       # IssueResult dicts; parallel branches add to it
    proposed_change_ids: Annotated[list[int], operator.add]
    sources: Annotated[dict, merge]                    # chunk id -> title, section, source_url (cited guidance)
    review: dict | None                                # Review
    draft_id: int | None
    decision: dict | None                              # Decision
    status: str                                        # lifecycle state, PLAN.md section 2
    error: str | None                                  # "<step>: <kind>: <detail>" when failed
    handoff_reason: str | None                         # why it needs a person, shown to the case manager
    guidance_misses: Annotated[int, operator.add]      # guidance answers that were "not covered" (measurement)


class BranchInput(TypedDict):
    """What one fan-out branch receives: one issue."""

    message_id: int
    claimant_id: int
    issue: dict
