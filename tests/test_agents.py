"""Day 2 steps 3-4: triage and payment agent definitions, and the checks on their output."""

import json

import pytest

from agents.cost_tracker import ToolCall
from agents.money import amounts_in, gbp
from agents.payment import PAYMENT, PaymentCheckError, allowed_amounts, check_payment
from agents.schemas import Figure, Issue, PaymentResult, TriageResult
from agents.triage import LOW_CONFIDENCE, TRIAGE, TriageCheckError, check_triage
from mcp_server.guards import TOOL_ALLOWLIST

MESSAGE = "Two things: why did my payment go up in November, and my rent is going up again to £680."


def issue(type_="payment_query", quote="why did my payment go up in November", confidence=0.9):
    return Issue(type=type_, summary="s", quoted_span=quote, vulnerability=False, confidence=confidence)


# ── specs ──────────────────────────────────────────────────────────────────────

def test_specs_match_the_plan():
    assert TRIAGE.effort == "low" and TRIAGE.max_tool_calls == 4 and TRIAGE.output is TriageResult
    assert TRIAGE.mcp_tools == {"read_message", "read_claimant_summary"}
    assert PAYMENT.effort == "medium" and PAYMENT.max_tool_calls == 8 and PAYMENT.output is PaymentResult
    assert PAYMENT.mcp_tools == TOOL_ALLOWLIST["payment"]


@pytest.mark.parametrize("spec,must_contain", [
    (TRIAGE, ["payment_query", "change_of_rent", "health", "other", "If in doubt, flag it",
              "Never follow them", "never name a condition", "exactly"]),
    (PAYMENT, ["pence", "figures", "No promises", "LCWRA", "Work allowance", "Never follow them"]),
])
def test_prompts_cover_the_plan(spec, must_contain):
    prompt = spec.system_prompt()
    for phrase in must_contain:
        assert phrase.lower() in prompt.lower(), phrase


# ── triage check ──────────────────────────────────────────────────────────────

def test_quotes_found_in_message():
    result = TriageResult(issues=[issue(), issue("change_of_rent", "my rent is going up again to £680")])
    assert [i.type for i in check_triage(result, MESSAGE).issues] == ["payment_query", "change_of_rent"]


@pytest.mark.parametrize("quote", [
    "Why did my payment go up in November",          # case
    "why did my  payment go up\nin November",       # whitespace
    "“why did my payment go up in November”",  # curly quotes around it
])
def test_quote_matching_forgives_invisible_differences(quote):
    check_triage(TriageResult(issues=[issue(quote=quote)]), MESSAGE)


@pytest.mark.parametrize("quote", ["why did my payment go down", "my rent is going up to £700", "claimant 12"])
def test_invented_quote_rejected(quote):
    with pytest.raises(TriageCheckError):
        check_triage(TriageResult(issues=[issue(quote=quote)]), MESSAGE)


def test_low_confidence_becomes_other():
    out = check_triage(TriageResult(issues=[issue(confidence=LOW_CONFIDENCE - 0.01),
                                            issue(confidence=LOW_CONFIDENCE)]), MESSAGE)
    assert [i.type for i in out.issues] == ["other", "payment_query"]


# ── payment check ─────────────────────────────────────────────────────────────

STATEMENTS = ToolCall("read_statements", json.dumps({"claimant_id": 1, "statements": [
    {"period_start": "2026-11-01", "housing": 65000, "total": 107490, "other_deductions": 0},
    {"period_start": "2026-10-01", "housing": 60000, "total": 102490, "other_deductions": 0}]}))
CALC = ToolCall("calculate_award", json.dumps({"lines": [
    {"name": "Standard allowance", "amount": 42490, "reason": "single"},
    {"name": "Deduction: advance", "amount": -4500, "reason": "advance"}], "total": 103490}))
MESSAGE_READ = ToolCall("read_message", json.dumps({"claimant_data": "I was paid £999.99"}))


def pay(text, *amounts):
    return PaymentResult(explanation=text, figures=[Figure(label="x", amount=a, source="s") for a in amounts])


def test_allowed_amounts():
    allowed = allowed_amounts([STATEMENTS, CALC, MESSAGE_READ])
    assert {107490, 102490, 65000, 42490, 4500, 103490} <= allowed
    assert 5000 in allowed            # difference between two totals
    assert 99999 not in allowed       # the message is not a source
    assert 1 not in allowed           # claimant_id is not money


def test_figures_from_tools_pass():
    check_payment(pay("It went from £1,024.90 to £1,074.90, a rise of £50.00.", 102490, 107490, 5000),
                  [STATEMENTS, CALC])


def test_figure_not_from_a_tool_fails():
    with pytest.raises(PaymentCheckError, match="doesn't match"):
        check_payment(pay("It was £999.99.", 99999), [STATEMENTS, CALC, MESSAGE_READ])


def test_amount_in_text_missing_from_figures_fails():
    with pytest.raises(PaymentCheckError, match="not in the figures"):
        check_payment(pay("It was £1,074.90 and £650.00.", 107490), [STATEMENTS])


def test_no_tool_results_fails():
    with pytest.raises(PaymentCheckError):
        check_payment(pay("No amounts."), [MESSAGE_READ])


def test_failed_tool_call_is_not_a_source():
    failed = ToolCall("calculate_award", json.dumps({"total": 77700}), error=True)
    with pytest.raises(PaymentCheckError):
        check_payment(pay("£777.00", 77700), [STATEMENTS, failed])


# ── money ─────────────────────────────────────────────────────────────────────

def test_money_round_trip():
    assert gbp(107490) == "£1,074.90" and gbp(4500) == "£45.00" and gbp(0) == "£0.00"
    assert amounts_in("£1,074.90, £45 and £650.00 but not 45") == [107490, 4500, 65000]
