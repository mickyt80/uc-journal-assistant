"""Personal identifiers: masked before any agent reads a message, kept out of the claimant summary,
and caught in a draft (mcp_server/redact.py, mcp_server/server.py, agents/reviewer.py)."""

import asyncio
import json

import pytest

from agents.reviewer import CHECKS, check_review
from agents.schemas import Issue, IssueResult, PaymentResult, Review
from mcp_server.redact import find_identifiers, public_contacts, redact
from tests.test_graph import (EXPLANATION, PAYMENT_FIGURES, env, issue, payment_script,  # noqa: F401
                              start, triage_script)
from tests.test_server_guards import env as guards_env  # noqa: F401
from tests.fakes import Scripts


# ── the patterns ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, kind", [
    ("my NI number is QQ123456C", "NI number"),
    ("NI: qq 12 34 56 c", "NI number"),
    ("ni ab123456d", "NI number"),
    ("card 4111 1111 1111 1111", "card number"),
    ("card 4111-1111-1111-1111", "card number"),
    ("sort code 12-34-56", "sort code"),
    ("sort code 12 34 56", "sort code"),
    ("sort code 123456", "sort code"),
    ("Sort code: 123456", "sort code"),
    ("account 12345678", "account number"),
    ("call me on 07700 900123", "phone number"),
    ("call me on 07700900123", "phone number"),
    ("call me on +44 7700 900123", "phone number"),
    ("ring 020 7946 0018", "phone number"),
    ("email alex.m+uc@example.co.uk", "email address"),
])
def test_each_kind_is_masked(text, kind):
    r = redact(text)
    assert r.removed == {kind: 1}
    assert f"[{kind} removed]" in r.text
    assert find_identifiers(text) == [kind]


@pytest.mark.parametrize("text", [
    "My payment went from £1,024.90 to £1,074.90 in November.",
    "My rent is going up to £680 on 2026-12-01.",
    "I earn £1,250.50 a month and work 16 hours a week.",
    "My fit note is for 8 weeks from 01/12/2026.",
    "Claimant 12, message 40, statement 2026-11.",
])
def test_money_dates_and_ids_are_left_alone(text):
    assert redact(text).text == text
    assert find_identifiers(text) == []


def test_several_in_one_message():
    r = redact("I'm on QQ123456C. Pay into 12-34-56 / 12345678. Text 07700 900123 or email a@b.com.")
    assert r.removed == {"NI number": 1, "sort code": 1, "account number": 1, "phone number": 1,
                         "email address": 1}
    assert not any(ch.isdigit() for ch in r.text)
    assert "QQ123456C" not in r.text and "a@b.com" not in r.text


def test_public_dwp_contacts_from_the_guidance_are_kept():
    assert ("phone number", "08003285644") in public_contacts()
    text = "I rang 0800 328 5644 and emailed TPP.Enquiries@dwp.gov.uk, my own is 07700 900123."
    r = redact(text)
    assert "0800 328 5644" in r.text and "TPP.Enquiries@dwp.gov.uk" in r.text
    assert r.removed == {"phone number": 1}


# ── the MCP server ──────────────────────────────────────────────────────────────────────────────

def _message(env, body):
    """A new message from claimant 1; returns the key for env.token."""
    mid = env.conn.execute("INSERT INTO journal_messages (claimant_id, direction, body, created_at) "
                           "VALUES (1, 'in', ?, '2026-12-12T16:00:00')",
                           (body,)).lastrowid
    env.conn.commit()
    env.ids["new"] = mid
    return mid


def test_read_message_masks_identifiers_but_the_journal_keeps_them(guards_env):
    body = "My NI number is QQ 12 34 56 C and my phone is 07700 900123. Why did my payment go up?"
    mid = _message(guards_env, body)
    t = guards_env.token("new", "triage")
    r = guards_env.call("read_message", t, message_id=mid)
    assert r["claimant_data"] == ("My NI number is [NI number removed] and my phone is [phone number removed]. "
                                  "Why did my payment go up?")
    assert "placeholders" in r["removed"]
    [row] = guards_env.conn.execute("SELECT body FROM journal_messages WHERE id = ?", (mid,)).fetchall()
    assert row["body"] == body                       # the case manager still sees what was written
    log = json.dumps([dict(a) for a in guards_env.conn.execute("SELECT * FROM audit_log")])
    assert "QQ" not in log and "07700" not in log


def test_read_message_without_identifiers_has_no_removed_note(guards_env):
    r = guards_env.call("read_message", guards_env.token("c3", "triage"), message_id=guards_env.ids["c3"])
    assert "removed" not in r


@pytest.mark.parametrize("agent", ["triage", "payment", "change", "health"])
def test_claimant_summary_has_no_name_or_dates_of_birth(guards_env, agent):
    tok = guards_env.token("c3" if agent != "health" else "c12", agent)
    cid = 3 if agent != "health" else 12
    s = guards_env.call("read_claimant_summary", tok, claimant_id=cid)
    text = json.dumps(s)
    [c] = guards_env.conn.execute("SELECT * FROM claimants WHERE id = ?", (cid,)).fetchall()
    assert "name" not in s and c["name"] not in text
    assert "date_of_birth" not in text and c["date_of_birth"] not in text
    assert s["household"]["age_band"] in ("under 25", "25 or over")


def test_couple_has_both_age_bands(guards_env):
    s = guards_env.call("read_claimant_summary", guards_env.token("c3", "payment"), claimant_id=3)
    assert s["household"]["single_or_couple"] == "couple"
    assert s["household"]["partner_age_band"] in ("under 25", "25 or over")


def test_age_band_matches_the_calculator(guards_env):
    """The band in the summary and the calculator's standard allowance reason agree."""
    for msg, cid in (("c1", 1), ("c3", 3), ("c12", 12)):
        tok = guards_env.token(msg, "payment")
        band = guards_env.call("read_claimant_summary", tok, claimant_id=cid)["household"]["age_band"]
        calc = guards_env.call("calculate_award", tok, claimant_id=cid)
        [std] = [line for line in calc["lines"] if line["name"] == "Standard allowance"]
        if band == "25 or over":
            assert "25 or over" in std["reason"]
        else:
            assert "under 25" in std["reason"]


# ── the graph: triage's quote check uses the masked text ────────────────────────────────────────

def test_quote_with_a_placeholder_passes_and_no_identifier_is_stored(env):
    msg = "My NI number is QQ123456C. Why did my payment go up in November?"
    scripts = Scripts(triage=[triage_script(issue("payment_query", "Why did my payment go up in November?"),
                                            issue("other", "My NI number is [NI number removed]"))],
                      payment=[payment_script()])
    r = start(env, scripts, message=msg)
    assert r.status == "awaiting_approval"
    spans = [i["quoted_span"] for i in env.rows("SELECT quoted_span FROM issues")]
    assert "My NI number is [NI number removed]" in spans
    assert not any("QQ123456C" in s for s in spans)
    [m] = env.rows("SELECT body FROM journal_messages WHERE id = ?", r.message_id)
    assert m["body"] == msg


def test_quote_with_the_raw_identifier_fails(env):
    """The model never saw the number, so a quote containing it can't be real."""
    msg = "My NI number is QQ123456C. Why did my payment go up in November?"
    scripts = Scripts(triage=[triage_script(issue("other", "My NI number is QQ123456C"))])
    r = start(env, scripts, message=msg)
    assert r.status == "failed"


# ── the reviewer's code check ───────────────────────────────────────────────────────────────────

def _payment_result():
    return [IssueResult(issue=Issue(type="payment_query", summary="s", quoted_span="q", vulnerability=False,
                                    confidence=0.9),
                        agent="payment", outcome="answered",
                        result=PaymentResult(explanation=EXPLANATION, figures=PAYMENT_FIGURES))]


def _review(body):
    return Review(passed=True, draft_body=body, checklist=[{"check": c, "passed": True} for c in CHECKS])


def test_checklist_includes_personal_identifiers():
    assert "no personal identifiers" in CHECKS


def test_identifier_in_the_draft_is_caught():
    body = "Thank you for your message.\n\n" + EXPLANATION + " We'll text you on 07700 900123."
    reasons = check_review(_review(body), _payment_result(), [])
    assert any("personal identifiers: phone number" in r for r in reasons)


def test_helpline_in_the_draft_is_allowed():
    body = ("Thank you for your message.\n\n" + EXPLANATION +
            " If you have questions, call the Universal Credit helpline on 0800 328 5644.")
    assert check_review(_review(body), _payment_result(), []) == []


# ── names ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, masked", [
    ("Hi, My name is Bla Bla, my NI is SJ123456A.", "Hi, My name is [name removed], my NI is [NI number removed]."),
    ("my name is bla bla and I want to know why", "my name is [name removed] and I want to know why"),
    ("My partner's name is Sam Jones. He moved in.", "My partner's name is [name removed]. He moved in."),
    ("I'm called Jo. I called the helpline.", "I'm called [name removed]. I called the helpline."),
    ("Name: Kit Varley", "Name: [name removed]"),
    ("Why did it go up?\n\nThanks,\nSam Jones", "Why did it go up?\n\nThanks,\n[name removed]"),
    ("Why did it go up? Thanks Sam.", "Why did it go up? Thanks [name removed]."),
    ("Kind regards\nBea", "Kind regards\n[name removed]"),
])
def test_introduced_and_signed_names_are_masked(text, masked):
    r = redact(text)
    assert r.text == masked and r.removed.get("name", 0) >= 1


@pytest.mark.parametrize("text", [
    "my name is on the tenancy agreement",
    "I called the helpline yesterday.",
    "I got a form called Capability for Work questionnaire.",
    "Thank you for your help with this.",
    "Thanks for explaining. My rent is £680.",
])
def test_ordinary_words_after_the_phrases_are_kept(text):
    assert redact(text).text == text


def test_claimant_name_from_the_record_in_full_or_in_part():
    r = redact("I am Alex Marlow (alex marlow on the letter). Marlow is my surname, not Alexander.",
               names=["Alex Marlow"])
    assert r.text == ("I am [name removed] ([name removed] on the letter). [name removed] is my surname, "
                      "not Alexander.")
    assert r.removed == {"name": 3}


def test_find_identifiers_ignores_names():
    """A reply's own sign-off mustn't fail the reviewer's check."""
    assert find_identifiers("Thank you for your message.\n\nKind regards\nUniversal Credit") == []
    assert find_identifiers("My name is Sam Jones and my number is 07700 900123") == ["phone number"]


def test_read_message_masks_the_claimants_own_name(guards_env):
    # claimant 1 is Alex Marlow in the seed data
    _message(guards_env, "Hi, this is Alex Marlow. Why did my payment go up? Thanks, Alex")
    r = guards_env.call("read_message", guards_env.token("new", "triage"), message_id=guards_env.ids["new"])
    assert r["claimant_data"] == "Hi, this is [name removed]. Why did my payment go up? Thanks, [name removed]"
    assert "Alex" not in json.dumps(r) and "Marlow" not in json.dumps(r)


def test_quote_with_a_name_placeholder_passes(env):
    """The graph masks exactly as read_message does, so a quote of the masked text is found."""
    msg = "My name is Bla Bla. Why did my payment go up in November?\n\nThanks,\nAlex Marlow"
    scripts = Scripts(triage=[triage_script(issue("payment_query", "Why did my payment go up in November?"),
                                            issue("other", "My name is [name removed]"))],
                      payment=[payment_script()])
    r = start(env, scripts, message=msg)
    assert r.status == "awaiting_approval"
    spans = [i["quoted_span"] for i in env.rows("SELECT quoted_span FROM issues")]
    assert "My name is [name removed]" in spans and not any("Bla" in s for s in spans)
