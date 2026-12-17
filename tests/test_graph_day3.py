"""Day 3: the change, health and reviewer agents in the graph, and the code checks on each.

Scripted models and local tools (tests/fakes.py): no API key, no server. The real server path is in
test_e2e.py.
"""

import asyncio
import json

import pytest

from agents.health import check_health
from agents.reviewer import CHECKS, check_review
from agents.schemas import Decision, HealthResult, IssueResult, Issue, PaymentResult, Review
from orchestrator.nodes import Deps
from orchestrator.runner import Runner
from tests.fakes import FAKE_CHUNKS, Scripts, ai, call, local_tools
from tests.test_graph import EXPLANATION, PAYMENT_FIGURES, env, issue, outgoing, payment_script, triage_script  # noqa: F401

CHUNK = FAKE_CHUNKS[0]["id"]


def reviewer(body, citations=(), passed=True, failed=(), save=True, calc=True):
    checklist = [{"check": c, "passed": c not in failed, "note": "wrong" if c in failed else ""} for c in CHECKS]
    return [ai(tool_calls=[call("read_message", {"message_id": 1})]),
            *([ai(tool_calls=[call("calculate_award", {"claimant_id": 1})])] if calc else []),
            *([ai(tool_calls=[call("save_draft", {"message_id": 1, "body": body, "citations": list(citations)})])]
              if save and passed else []),
            ai(json.dumps({"passed": passed, "draft_body": body if passed else None, "citations": list(citations),
                           "checklist": checklist, "reasons": [] if passed else [f"{c}: wrong" for c in failed]}))]


def guidance_script(cited=(CHUNK,)):
    return [ai(tool_calls=[call("search_guidance", {"query": "q"})]),
            ai(json.dumps({"answer": "The guidance says so.", "cited_chunk_ids": list(cited), "covered": True}))]


HEALTH_TEXT = ("Thank you for sending your fit note. Keep sending fit notes when they run out. You may be asked to "
               "fill in a health questionnaire and have an assessment. A member of the team will check your record.")


def health_script(text=HEALTH_TEXT, propose=True, citations=(CHUNK,), report_id=None):
    calls = [ai(tool_calls=[call("read_claimant_summary", {"claimant_id": 1})]),
             ai(tool_calls=[call("ask_guidance", {"question": "What happens after a fit note?"})])]
    if propose:
        calls.append(ai(tool_calls=[call("propose_change", {"claimant_id": 1, "field": "work_capability",
                                                             "new_value": "assessment_pending"})]))
    return calls + [ai(json.dumps({"next_steps": ["Keep sending fit notes."], "explanation": text,
                                   "proposed_change_id": report_id if report_id is not None else (1 if propose else None),
                                   "citations": list(citations)}))]


def runner(env, scripts):
    deps = Deps(db_path=env.db, mcp_url="unused", model_factory=scripts, tool_loader=local_tools(env.db))
    return Runner(deps=deps, checkpoint_path=env.tmp / "checkpoints.sqlite")


def start(env, scripts, message):
    return asyncio.run(runner(env, scripts).start(1, message))


FIT = "I've got a fit note from my GP. What do I do?"


# ── health ──────────────────────────────────────────────────────────────────

def test_health_first_report_proposes_and_approval_applies_it(env):
    body = "Thank you for your message.\n\n" + HEALTH_TEXT
    scripts = Scripts(triage=[triage_script(issue("health", "I've got a fit note from my GP"))],
                      health=[health_script()], guidance=[guidance_script()], reviewer=[reviewer(body, [CHUNK])])
    r = start(env, scripts, FIT)
    assert r.status == "awaiting_approval", r.error
    assert r.review.draft_body == body and r.review.citations == [CHUNK]
    assert r.proposed_change_ids == [1, 2]   # the status and the server's declared date
    status = asyncio.run(runner(env, Scripts()).resume(r.message_id, Decision(action="approve", decided_by="cm1")))
    assert status == "posted"
    [c] = env.rows("SELECT work_capability, health_declared_on FROM claimants WHERE id = 1")
    assert c == {"work_capability": "assessment_pending", "health_declared_on": "2026-12-17"}


@pytest.mark.parametrize("text", ["You will get £429.80 a month extra.", "You'll be awarded LCWRA.",
                                  "You qualify for the higher amount."])
def test_health_reply_stating_an_outcome_fails(env, text):
    scripts = Scripts(triage=[triage_script(issue("health", "I've got a fit note from my GP"))],
                      health=[health_script(text=text)], guidance=[guidance_script()])
    r = start(env, scripts, FIT)
    assert r.status == "failed" and "HealthCheckError" in r.error
    assert env.rows("SELECT * FROM drafts") == []


def test_health_citation_not_from_guidance_fails(env):
    scripts = Scripts(triage=[triage_script(issue("health", "I've got a fit note from my GP"))],
                      health=[health_script(citations=["housing-costs#7"])], guidance=[guidance_script()])
    r = start(env, scripts, FIT)
    assert r.status == "failed" and "CitationError" in r.error


def test_health_reporting_a_change_it_did_not_make_fails(env):
    scripts = Scripts(triage=[triage_script(issue("health", "I've got a fit note from my GP"))],
                      health=[health_script(propose=False, report_id=7)], guidance=[guidance_script()])
    r = start(env, scripts, FIT)
    assert r.status == "failed" and "didn't propose" in r.error


def test_check_health_unit():
    ok = HealthResult(next_steps=["Send fit notes."], proposed_change_id=None, explanation="The assessment decides.")
    check_health(ok)
    with pytest.raises(ValueError):
        check_health(ok.model_copy(update={"next_steps": ["You will receive £100."]}))


# ── change ──────────────────────────────────────────────────────────────────

def change_script(explanation, figures, propose=True):
    return [ai(tool_calls=[call("read_claimant_summary", {"claimant_id": 1})]),
            ai(tool_calls=[call("calculate_award", {"claimant_id": 1})]),
            *([ai(tool_calls=[call("propose_change", {"claimant_id": 1, "field": "housing_costs",
                                                      "new_value": "69000"})])] if propose else []),
            ai(json.dumps({"proposed_change_id": 1 if propose else None, "evidence_requested": None,
                           "effect_figures": figures, "explanation": explanation, "citations": []}))]


def test_change_amount_not_from_tools_fails(env):
    scripts = Scripts(triage=[triage_script(issue("change_of_rent", "rent up to £690"))],
                      change=[change_script("Your payment will go up by £123.45.",
                                            [{"label": "rise", "amount": 12345, "source": "guess"}])])
    r = start(env, scripts, "My rent up to £690 a month.")
    assert r.status == "failed" and "ChangeCheckError" in r.error


def test_change_proposal_not_reported_fails(env):
    scripts = Scripts(triage=[triage_script(issue("change_of_rent", "rent up to £690"))],
                      change=[change_script("Noted.", [], propose=True)])
    # the script proposes, then reports no change: swap the final reply to proposed_change_id null
    final = json.loads(scripts.scripts["change"][0][-1].content)
    final["proposed_change_id"] = None
    scripts.scripts["change"][0][-1] = ai(json.dumps(final))
    r = start(env, scripts, "My rent up to £690 a month.")
    assert r.status == "failed" and "didn't report it" in r.error


def test_change_and_payment_in_one_reply(env):
    rent = "We have noted your new rent of £690.00. A member of the team will check it first."
    body = "Thank you for your message.\n\n" + EXPLANATION + "\n\n" + rent
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"),
                                            issue("change_of_rent", "rent up to £690"))],
                      payment=[payment_script()],
                      change=[change_script(rent, [{"label": "new rent", "amount": 69000, "source": "propose_change"}])],
                      reviewer=[reviewer(body)])
    r = start(env, scripts, "Hi, my payment went up in November. And my rent up to £690.")
    assert r.status == "awaiting_approval", r.error
    assert r.review.draft_body == body and r.proposed_change_ids == [1]


# ── reviewer ────────────────────────────────────────────────────────────────

def test_reviewer_fail_goes_to_a_person_with_reasons(env):
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))],
                      payment=[payment_script()],
                      reviewer=[reviewer("x", passed=False, failed=("amounts correct",))])
    r = start(env, scripts, "Hi, my payment went up in November.")
    assert r.status == "needs_human" and r.review is None
    [m] = env.rows("SELECT status, handoff_reason FROM journal_messages WHERE id = ?", r.message_id)
    assert m == {"status": "needs_human", "handoff_reason": "reviewer: amounts correct: wrong"}
    assert env.rows("SELECT * FROM drafts") == []


def test_planted_wrong_amount_is_caught_even_if_the_reviewer_passes_it(env):
    """DAY3 'done when': a draft with a wrong amount planted in it doesn't reach a case manager.
    The housing amount is changed by £10 in the payment result (as if its check had missed it);
    the reviewer's own calculation doesn't match it."""
    planted = EXPLANATION.replace("£650.00", "£660.00")
    figures = [dict(f, amount=66000) if f["amount"] == 65000 else f for f in PAYMENT_FIGURES]
    body = "Thank you for your message.\n\n" + planted
    results = [IssueResult(issue=Issue(type="payment_query", summary="s", quoted_span="q", vulnerability=False,
                                       confidence=0.9),
                           agent="payment", outcome="answered",
                           result=PaymentResult(explanation=planted, figures=figures))]
    review = Review(passed=True, draft_body=body, checklist=[{"check": c, "passed": True} for c in CHECKS])
    from agents.cost_tracker import ToolCall
    calc = ToolCall("calculate_award", json.dumps({"lines": [{"name": "Housing amount", "amount": 65000}],
                                                   "total": 107490}))
    reasons = check_review(review, results, [calc])
    assert any("£660.00" in r and "recalculation" in r for r in reasons)


def test_amount_added_by_the_reviewer_is_caught(env):
    body = "Thank you for your message.\n\n" + EXPLANATION + " You might get £50.00 more next month."
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))],
                      payment=[payment_script()], reviewer=[reviewer(body)])
    r = start(env, scripts, "Hi, my payment went up in November.")
    assert r.status == "needs_human"
    [m] = env.rows("SELECT handoff_reason FROM journal_messages WHERE id = ?", r.message_id)
    assert "£50.00" in m["handoff_reason"]


def test_reviewer_draft_must_mention_handed_off_issue(env):
    body = "Thank you for your message.\n\n" + EXPLANATION
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"),
                                            issue("other", "moving house"))],
                      payment=[payment_script()], reviewer=[reviewer(body)])
    r = start(env, scripts, "Hi, my payment went up in November. I'm moving house.")
    assert r.status == "needs_human"


def test_reviewer_saved_draft_with_different_text_is_not_used(env):
    body = "Thank you for your message.\n\n" + EXPLANATION
    script = reviewer(body)
    script[2] = ai(tool_calls=[call("save_draft", {"message_id": 1, "body": "Something else."})])
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))],
                      payment=[payment_script()], reviewer=[script])
    r = start(env, scripts, "Hi, my payment went up in November.")
    assert r.status == "awaiting_approval"
    drafts = env.rows("SELECT id, body FROM drafts ORDER BY id")
    assert [d["body"] for d in drafts] == ["Something else.", body]   # the graph saved the right one
    status = asyncio.run(runner(env, Scripts()).resume(r.message_id, Decision(action="approve", decided_by="cm1")))
    assert status == "posted" and [o["body"] for o in outgoing(env)] == [body]


# ── cost: a sub-agent's cost is counted once ──────────────────────────────────

def test_guidance_cost_not_double_counted(env):
    pay = payment_script()
    pay.insert(2, ai(tool_calls=[call("ask_guidance", {"question": "What is the work allowance?"})]))
    final = json.loads(pay[-1].content)
    final["citations"] = [CHUNK]
    pay[-1] = ai(json.dumps(final))
    scripts = Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))],
                      payment=[pay], guidance=[guidance_script()],
                      reviewer=[reviewer("Thank you for your message.\n\n" + EXPLANATION, [CHUNK])])
    r = start(env, scripts, "Hi, my payment went up in November.")
    assert r.status == "awaiting_approval", r.error
    per_call = (1000 * 4 + 200 * 20) / 1_000_000   # the scripted model's usage at Opus 5.5 prices
    runs = {x["agent"]: x for x in env.rows("SELECT agent, cost_usd, tool_calls FROM agent_runs")}
    assert runs["payment"]["cost_usd"] == pytest.approx(len(pay) * per_call)
    assert runs["guidance"]["cost_usd"] == pytest.approx(2 * per_call)
    assert "ask_guidance" in json.loads(runs["payment"]["tool_calls"])


# ── day 3 step 6: proposals never left pending without a decision ─────────────

def test_rejected_reply_withdraws_its_proposals(env):
    rent = "We have noted your new rent of £690.00. A member of the team will check it first."
    scripts = Scripts(triage=[triage_script(issue("change_of_rent", "rent up to £690"))],
                      change=[change_script(rent, [{"label": "new rent", "amount": 69000, "source": "propose_change"}])],
                      reviewer=[reviewer("Thank you for your message.\n\n" + rent)])
    r = start(env, scripts, "My rent up to £690 a month.")
    assert r.status == "awaiting_approval", r.error
    asyncio.run(runner(env, Scripts()).resume(r.message_id, Decision(action="reject", reason="check", decided_by="cm1")))
    assert env.rows("SELECT status FROM proposed_changes") == [{"status": "rejected"}]
    assert env.rows("SELECT housing_costs FROM claimants WHERE id = 1") == [{"housing_costs": 65000}]


def test_failed_message_withdraws_its_proposals(env):
    """The change agent proposes, then its result fails the check: the message fails and the
    proposal is closed, with an audit row."""
    scripts = Scripts(triage=[triage_script(issue("change_of_rent", "rent up to £690"))],
                      change=[change_script("It goes up by £123.45.", [{"label": "x", "amount": 12345, "source": "guess"}])])
    r = start(env, scripts, "My rent up to £690 a month.")
    assert r.status == "failed"
    assert env.rows("SELECT status FROM proposed_changes") == [{"status": "rejected"}]
    assert env.rows("SELECT reason FROM audit_log WHERE action = 'withdraw_changes'") == [{"reason": "1"}]


def test_needs_human_withdraws_its_proposals(env):
    rent = "We have noted your new rent of £690.00. A member of the team will check it first."
    scripts = Scripts(triage=[triage_script(issue("change_of_rent", "rent up to £690"))],
                      change=[change_script(rent, [{"label": "new rent", "amount": 69000, "source": "propose_change"}])],
                      reviewer=[reviewer("x", passed=False, failed=("tone",))])
    r = start(env, scripts, "My rent up to £690 a month.")
    assert r.status == "needs_human"
    assert env.rows("SELECT status FROM proposed_changes") == [{"status": "rejected"}]
