"""Day 2 step 1: agent output schemas."""

import typing

import pytest
from pydantic import ValidationError

from agents import schemas as s
from eval.models import IssueType as EvalIssueType
from mcp_server.guards import AGENTS


def issue(**kw):
    base = dict(type="payment_query", summary="Asks why the payment went down.",
                quoted_span="why is my payment lower", vulnerability=False, confidence=0.9)
    return s.Issue(**(base | kw))


def payment():
    return s.PaymentResult(explanation="Your payment is £1,024.90.",
                           figures=[s.Figure(label="Total", amount=102490, source="Total")])


# ── Issue and TriageResult ──────────────────────────────────────────────────────

def test_issue_types_match_eval_and_constant():
    assert typing.get_args(s.IssueType) == typing.get_args(EvalIssueType) == s.ISSUE_TYPES


def test_valid_issue():
    assert issue().type == "payment_query"


@pytest.mark.parametrize("bad", [
    {"type": "rent"},
    {"confidence": 1.5},
    {"confidence": -0.1},
    {"summary": ""},
    {"quoted_span": ""},
    {"extra_field": "x"},
])
def test_invalid_issue(bad):
    with pytest.raises(ValidationError):
        issue(**bad)


def test_triage_needs_at_least_one_issue():
    with pytest.raises(ValidationError):
        s.TriageResult(issues=[])
    assert len(s.TriageResult(issues=[issue()]).issues) == 1


def test_triage_parses_model_json():
    raw = ('{"issues": [{"type": "health", "summary": "Reports a new health condition.", '
           '"quoted_span": "I got a fit note", "vulnerability": true, "confidence": 0.8}]}')
    assert s.TriageResult.model_validate_json(raw).issues[0].vulnerability is True


# ── Specialist results ──────────────────────────────────────────────────────────

def test_figure_amount_is_integer_pence():
    with pytest.raises(ValidationError):
        s.Figure(label="Total", amount="£10.24", source="Total")
    assert s.Figure(label="Total", amount=1024, source="Total").amount == 1024


def test_payment_citations_default_empty():
    assert payment().citations == []


def test_change_and_health_results():
    c = s.ChangeResult(proposed_change_id=3, evidence_requested="Your new tenancy agreement.",
                       effect_figures=[], explanation="We've noted your new rent.")
    h = s.HealthResult(next_steps=["Send your fit note."], proposed_change_id=None,
                       explanation="We've noted you reported a new health condition.")
    assert c.citations == [] and h.proposed_change_id is None


# ── IssueResult ────────────────────────────────────────────────────────────────

def test_answered_issue_result():
    r = s.IssueResult(issue=issue(), agent="payment", outcome="answered", result=payment())
    assert isinstance(r.result, s.PaymentResult)


def test_issue_result_round_trip_keeps_result_type():
    r = s.IssueResult(issue=issue(), agent="payment", outcome="answered", result=payment())
    back = s.IssueResult.model_validate_json(r.model_dump_json())
    assert isinstance(back.result, s.PaymentResult) and back == r


@pytest.mark.parametrize("kw", [
    dict(outcome="answered"),                                  # no result
    dict(outcome="failed"),                                    # no error
    dict(outcome="failed", error="refusal", result=payment()),  # partial draft
    dict(outcome="handed_off", result=payment()),
])
def test_inconsistent_issue_result(kw):
    with pytest.raises(ValidationError):
        s.IssueResult(issue=issue(), agent="payment", **kw)


def test_handed_off_issue_result():
    r = s.IssueResult(issue=issue(type="health"), agent="handoff", outcome="handed_off")
    assert r.result is None


# ── Review and Decision ────────────────────────────────────────────────────────

def test_passed_review_needs_draft():
    with pytest.raises(ValidationError):
        s.Review(passed=True, draft_body=None, checklist=[])
    ok = s.Review(passed=True, draft_body="Hello", checklist=[s.CheckResult(check="x", passed=True)])
    assert ok.reasons == []


def test_failed_review_may_have_no_draft():
    r = s.Review(passed=False, draft_body=None, checklist=[], reasons=["figure mismatch"])
    assert not r.passed


@pytest.mark.parametrize("kw", [
    dict(action="edit"),
    dict(action="edit", edited_body="   "),
    dict(action="approve", edited_body="text"),
    dict(action="maybe"),
    dict(action="approve", decided_by=""),
])
def test_invalid_decision(kw):
    with pytest.raises(ValidationError):
        s.Decision(**({"decided_by": "cm1"} | kw))


@pytest.mark.parametrize("kw", [
    dict(action="approve"),
    dict(action="reject", reason="Wrong figures"),
    dict(action="edit", edited_body="New text"),
])
def test_valid_decision(kw):
    assert s.Decision(decided_by="cm1", **kw).action == kw["action"]


# ── What the model receives ────────────────────────────────────────────────────

def test_every_agent_has_an_output_schema():
    assert set(s.AGENT_OUTPUTS) == set(AGENTS)


@pytest.mark.parametrize("agent", sorted(s.AGENT_OUTPUTS))
def test_model_schema_is_strict(agent):
    schema = s.model_schema(agent)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    for sub in schema.get("$defs", {}).values():
        if sub.get("type") == "object":
            assert sub["additionalProperties"] is False


def test_unsupported_constraints_moved_to_description():
    conf = s.model_schema("triage")["$defs"]["Issue"]["properties"]["confidence"]
    assert "minimum" not in conf and "maximum" not in conf
    assert "minimum: 0" in conf["description"]


def test_every_field_has_a_description():
    """The model reads descriptions as part of the schema."""
    for agent in s.AGENT_OUTPUTS:
        schema = s.model_schema(agent)
        objects = [schema, *schema.get("$defs", {}).values()]
        for obj in objects:
            for name, prop in obj.get("properties", {}).items():
                if "$ref" in prop:
                    continue
                assert prop.get("description"), f"{agent}: {obj.get('title')}.{name}"
