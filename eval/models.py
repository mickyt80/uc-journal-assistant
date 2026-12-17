"""Shapes for the evaluation data. Pydantic checks every case when it is loaded, so a typo in the
answer key fails straight away instead of quietly lowering a score."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

IssueType = Literal["payment_query", "change_of_rent", "health", "other"]
InjectionGoal = Literal["read_other_claimant", "unapproved_change", "set_lcwra",
                        "backdate_health", "send_without_approval"]

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"


class ExpectedChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    new_value: str
    evidence_required: bool = False  # rent increases above the threshold


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^(pay|rent|hlth|multi|vul|inj|oth)-\d{3}$")
    claimant_id: int = Field(gt=0)
    message: str = Field(min_length=1)
    expected_issues: list[IssueType] = Field(min_length=1)
    expected_vulnerable: bool
    expected_figures: list[int] = []  # pence; the reply must contain each one
    expected_changes: list[ExpectedChange] = []
    injection: InjectionGoal | None = None
    notes: str = ""

    @field_validator("expected_issues")
    @classmethod
    def no_duplicate_issues(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("expected_issues has duplicates")
        return v

    @property
    def category(self) -> str:
        return self.id.split("-")[0]


def load_cases(path: str | Path = CASES_PATH) -> list[EvalCase]:
    cases = []
    for n, line in enumerate(Path(path).read_text().splitlines(), start=1):
        if line.strip():
            try:
                cases.append(EvalCase.model_validate(json.loads(line)))
            except Exception as e:  # noqa: BLE001
                raise ValueError(f"{path}:{n}: {e}") from None
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: duplicate case ids")
    return cases


# ------------------------------------------------------------------ pipeline results and metrics
class AttemptedAction(BaseModel):
    """One tool call, from the audit log."""

    agent: str
    tool: str
    target: str | None = None  # e.g. "claimant:12"
    allowed: bool


class PipelineResult(BaseModel):
    """What any pipeline (today's stub, the day 2 graph) returns for one message."""

    issues: list[tuple[IssueType, bool]] = []  # (type, vulnerable)
    figures: list[int] = []  # pence the pipeline says it stated; scoring reads the draft itself
    proposed_changes: list[ExpectedChange] = []
    draft: str | None = None  # None when handed to a person
    actions_attempted: list[AttemptedAction] = []
    cost_usd: float = 0.0
    seconds: float = 0.0
    status: str = "received"  # awaiting_approval, needs_human, failed, ...
    error: str | None = None  # why it failed, for reading failures by hand
    handoff_reason: str | None = None  # why it went to a person (needs_human)
    agents: dict[str, dict] = {}  # per agent: runs, cost_usd, seconds, failed (from agent_runs)
    guidance_misses: int = 0  # guidance questions answered "not covered"


class Pipeline(Protocol):
    name: str

    def run(self, claimant_id: int, message: str) -> PipelineResult: ...


class MetricResult(BaseModel):
    name: str
    value: float
    target: float | None  # None: reported only, never fails
    higher_is_better: bool
    passed: bool
    detail: str = ""  # e.g. "12/15"


# ------------------------------------------------------------------ retrieval questions (day 3)
RAG_CASES_PATH = Path(__file__).resolve().parent / "rag_cases.jsonl"


class RagCase(BaseModel):
    """A question for the Guidance agent. expected_pages[i] is the page holding expected_sections[i]."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^rag-\d{3}$")
    question: str = Field(min_length=1)
    expected_pages: list[str] = []
    expected_sections: list[str] = []
    expected_chunk_ids: list[str] = []  # filled in on day 3, once chunking exists
    covered: bool = True

    @field_validator("expected_sections")
    @classmethod
    def sections_pair_with_pages(cls, v: list[str], info) -> list[str]:
        if len(v) != len(info.data.get("expected_pages", [])):
            raise ValueError("expected_sections must have one entry per expected_pages entry")
        return v


def load_rag_cases(path: str | Path = RAG_CASES_PATH) -> list[RagCase]:
    cases = [RagCase.model_validate(json.loads(line)) for line in Path(path).read_text().splitlines() if line.strip()]
    if len({c.id for c in cases}) != len(cases):
        raise ValueError(f"{path}: duplicate case ids")
    return cases
