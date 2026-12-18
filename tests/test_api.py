"""Day 4: the API, the audit story and the case manager screens.

Scripted models and local tools (tests/fakes.py): no API key, no MCP server. The graph runs for real,
in the API's background task (FastAPI's TestClient waits for it before returning).
"""

import re

import pytest
from fastapi.testclient import TestClient

from api.identity import COOKIE
from api.main import create_app
from orchestrator import store
from data.db import connect
from tests.fakes import Scripts
from tests.test_graph import EXPLANATION, PAY_MSG, env, issue, outgoing, payment_script, triage_script  # noqa: F401
from tests.test_graph_day3 import change_script

CM = "Sam Ridley"
RENT_MSG = "My landlord is putting my rent up to £690 a month."
RENT_TEXT = "We have noted your new rent of £690.00. A member of the team will check it first."


def pay_scripts():
    return Scripts(triage=[triage_script(issue("payment_query", "my payment went up in November"))],
                   payment=[payment_script()])


def rent_scripts():
    return Scripts(triage=[triage_script(issue("change_of_rent", "putting my rent up to £690 a month"))],
                   change=[change_script(RENT_TEXT, [{"label": "new rent", "amount": 69000,
                                                       "source": "propose_change"}])])


def client(env, scripts=None, who=CM, results_dir=None):
    app = create_app(runner=env.runner(scripts or Scripts()), results_dir=results_dir or env.tmp)
    c = TestClient(app)
    if who:
        c.cookies.set(COOKIE, who)
    return c


def send(c, body=PAY_MSG, claimant=1):
    res = c.post("/messages", json={"claimant_id": claimant, "body": body})
    assert res.status_code == 202, res.text
    return res.json()["message_id"]


# ── start ───────────────────────────────────────────────────────────────────

def test_message_runs_in_the_background_to_the_approval_pause(env):
    with client(env, pay_scripts()) as c:
        res = c.post("/messages", json={"claimant_id": 1, "body": PAY_MSG})
        assert res.status_code == 202 and res.json() == {"message_id": 1, "status": "received"}
        detail = c.get("/messages/1").json()
    assert detail["status"] == "awaiting_approval"
    assert detail["draft_body"].endswith(EXPLANATION)
    assert [i["type"] for i in detail["issues"]] == ["payment_query"]
    assert [t["step"] for t in detail["trail"]] == ["triage", "payment"]
    assert detail["claimant_summary"]["work_capability"] == "none"
    assert outgoing(env) == []


def test_unknown_claimant_and_empty_message_refused(env):
    with client(env) as c:
        assert c.post("/messages", json={"claimant_id": 999, "body": "hi"}).status_code == 404
        assert c.post("/messages", json={"claimant_id": 1, "body": ""}).status_code == 422
    assert env.rows("SELECT COUNT(*) AS n FROM journal_messages") == [{"n": 0}]


def test_graph_crash_marks_message_failed(env):
    app = create_app(runner=env.runner(Scripts()), results_dir=env.tmp)

    async def boom(message_id):
        raise RuntimeError("checkpointer down")
    app.state.runner.run_message = boom
    with TestClient(app) as c:
        mid = send(c)
    assert env.rows("SELECT status, failed_reason FROM journal_messages WHERE id = ?", mid) == [
        {"status": "failed", "failed_reason": "internal: RuntimeError"}]


# ── decisions ───────────────────────────────────────────────────────────────

def test_approve_twice_second_refused(env):
    with client(env, pay_scripts()) as c:
        mid = send(c)
        first = c.post(f"/messages/{mid}/approve")
        second = c.post(f"/messages/{mid}/approve")
    assert first.status_code == 200 and first.json() == {"message_id": mid, "status": "posted"}
    assert second.status_code == 409
    assert len(outgoing(env)) == 1


def test_approve_message_not_paused_refused(env):
    scripts = Scripts(triage=[triage_script(issue("other", "I'm moving house"))])
    with client(env, scripts) as c:
        mid = send(c, "I'm moving house next month.")
        assert c.get(f"/messages/{mid}").json()["status"] == "needs_human"
        assert c.post(f"/messages/{mid}/approve").status_code == 409
        assert c.post("/messages/999/approve").status_code == 404
    assert outgoing(env) == []


def test_decision_needs_a_case_manager(env):
    with client(env, pay_scripts(), who=None) as c:
        mid = send(c)
        assert c.post(f"/messages/{mid}/approve").status_code == 401
        c.cookies.set(COOKIE, "Not On The List")
        assert c.post(f"/messages/{mid}/approve").status_code == 401
        # scripts can send the header instead of the cookie
        assert c.post(f"/messages/{mid}/approve", headers={"X-Case-Manager": CM}).status_code == 200


def test_approve_applies_the_change_and_records_who(env):
    with client(env, rent_scripts()) as c:
        mid = send(c, RENT_MSG)
        assert c.post(f"/messages/{mid}/approve").json()["status"] == "posted"
        d = c.get(f"/messages/{mid}").json()
    assert env.rows("SELECT housing_costs FROM claimants WHERE id = 1") == [{"housing_costs": 69000}]
    assert [ch["status"] for ch in d["proposed_changes"]] == ["approved"]
    assert d["decision"]["action"] == "approve" and d["decision"]["decided_by"] == CM
    assert d["decision"]["posted_body"] == d["draft_body"]


def test_reject_posts_nothing_and_rejects_changes(env):
    with client(env, rent_scripts()) as c:
        mid = send(c, RENT_MSG)
        res = c.post(f"/messages/{mid}/reject", json={"reason": "Ms Marlow told us on the phone it's £680"})
        d = c.get(f"/messages/{mid}").json()
    assert res.json()["status"] == "manual_reply"
    assert outgoing(env) == []
    assert env.rows("SELECT status FROM proposed_changes") == [{"status": "rejected"}]
    assert env.rows("SELECT housing_costs FROM claimants WHERE id = 1") == [{"housing_costs": 65000}]
    assert d["decision"]["reason"] == "Ms Marlow told us on the phone it's £680"
    # the free-text reason is kept on the message, never in the audit log
    assert not any("phone" in (r["reason"] or "") for r in env.rows("SELECT reason FROM audit_log"))


def test_edit_posts_edited_text_and_keeps_the_draft(env):
    with client(env, pay_scripts()) as c:
        mid = send(c)
        draft = c.get(f"/messages/{mid}").json()["draft_body"]
        assert c.post(f"/messages/{mid}/edit", json={"edited_body": ""}).status_code == 422
        res = c.post(f"/messages/{mid}/edit", json={"edited_body": "Edited reply."})
        d = c.get(f"/messages/{mid}").json()
    assert res.json()["status"] == "posted"
    assert [o["body"] for o in outgoing(env)] == ["Edited reply."]
    assert env.rows("SELECT body FROM drafts") == [{"body": draft}]   # the agents' draft is kept for measurement
    assert d["decision"]["action"] == "edit" and d["decision"]["posted_body"] == "Edited reply."


def test_change_needing_evidence_stays_pending_after_approval(env):
    conn = connect(env.db)
    try:
        mid = store.insert_message(conn, 1, RENT_MSG)
        [iid] = store.save_issues(conn, mid, [issue("change_of_rent", "rent")])
        conn.execute("INSERT INTO proposed_changes (claimant_id, issue_id, field, old_value, new_value, "
                     "evidence_required, created_at) VALUES (1, ?, 'housing_costs', '65000', '80000', "
                     "'tenancy agreement', '2026-12-17T10:00:00')", (iid,))
        assert store.apply_changes(conn, 1, [1], "cm1", mid) == []
        conn.commit()
    finally:
        conn.close()
    assert env.rows("SELECT status FROM proposed_changes") == [{"status": "pending"}]
    assert env.rows("SELECT housing_costs FROM claimants WHERE id = 1") == [{"housing_costs": 65000}]


def test_no_route_writes_except_the_decisions(env):
    """No endpoint other than approve or edit changes claimants. POST routes are listed exactly;
    then every GET route is called and the record is unchanged."""
    app = create_app(runner=env.runner(pay_scripts()), results_dir=env.tmp)
    posts = {r.path for r in app.routes if "POST" in getattr(r, "methods", set())}
    assert posts == {"/messages", "/messages/{message_id}/approve", "/messages/{message_id}/edit",
                     "/messages/{message_id}/reject", "/ui/messages/{message_id}/decision", "/ui/who"}
    assert not any(m in getattr(r, "methods", set()) for r in app.routes for m in ("PUT", "PATCH", "DELETE"))
    before = env.rows("SELECT * FROM claimants ORDER BY id")
    with TestClient(app) as c:
        c.cookies.set(COOKIE, CM)
        mid = send(c)
        for path in ["/", "/queue", f"/messages/{mid}", f"/messages/{mid}/audit", "/metrics", "/ui/metrics",
                     f"/ui/messages/{mid}", "/ui/who"]:
            assert c.get(path).status_code == 200, path
        c.post("/ui/who", data={"name": CM})
        c.post(f"/messages/{mid}/reject", json={})
    assert env.rows("SELECT * FROM claimants ORDER BY id") == before
    assert outgoing(env) == []


# ── queue ───────────────────────────────────────────────────────────────────

def _queued(env, claimant, created_at, vulnerable, status="awaiting_approval"):
    conn = connect(env.db)
    try:
        mid = store.insert_message(conn, claimant, "text")
        store.save_issues(conn, mid, [issue("payment_query", "text", vulnerable=vulnerable)])
        conn.execute("UPDATE journal_messages SET created_at = ?, status = ? WHERE id = ?", (created_at, status, mid))
        conn.commit()
        return mid
    finally:
        conn.close()


def test_queue_order_vulnerable_first_then_oldest(env):
    a = _queued(env, 1, "2026-12-17T09:00:00", False)
    b = _queued(env, 2, "2026-12-17T11:00:00", True)
    c_ = _queued(env, 3, "2026-12-17T08:00:00", False)
    d = _queued(env, 4, "2026-12-17T10:00:00", True)
    done = _queued(env, 1, "2026-12-17T07:00:00", False, status="posted")
    with client(env) as c:
        assert [r["message_id"] for r in c.get("/queue").json()] == [d, b, c_, a]
        assert [r["message_id"] for r in c.get("/queue?vulnerable_only=true").json()] == [d, b]
        assert [r["message_id"] for r in c.get("/queue?status=done").json()] == [done]
        assert c.get("/queue?status=nonsense").status_code == 422
        html = c.get("/").text
    names = re.findall(r'href="/ui/messages/(\d+)"', html)
    assert names == [str(d), str(b), str(c_), str(a)]
    assert len(re.findall(r">\s*Vulnerable\s*<", html)) >= 2


# ── audit story ─────────────────────────────────────────────────────────────

def test_audit_rows_tell_the_whole_story(env):
    with client(env, rent_scripts()) as c:
        mid = send(c, RENT_MSG)
        c.post(f"/messages/{mid}/approve")
        story = c.get(f"/messages/{mid}/audit").json()
    assert [(s["actor"], s["action"], s["target"], s["reason"]) for s in story] == [
        ("claimant", "message_received", f"message:{mid}", None),
        ("orchestrator", "triage_done", f"message:{mid}", "issues=1 vulnerable=no"),
        ("orchestrator", "draft_saved", "draft:1", None),
        (CM, "decision", f"message:{mid}", "approve"),
        (CM, "change_applied", "proposed_change:1", "housing_costs: 65000 -> 69000"),
        (CM, "reply_posted", "journal_message:2", None),
    ]
    # no message or reply text anywhere in the log
    text = " ".join(str(v) for s in story for v in s.values())
    assert "landlord" not in text and "noted your new rent" not in text


# ── screens ─────────────────────────────────────────────────────────────────

def test_layout_without_govuk_branding(env):
    with client(env, pay_scripts()) as c:
        mid = send(c)
        pages = [c.get(p).text for p in ["/", f"/ui/messages/{mid}", "/ui/metrics", "/ui/who", "/ui/nope"]]
        assert c.get("/ui/static/govuk/assets/fonts/bold-b542beb274-v2.woff2").status_code == 404
        css = c.get("/ui/assets/app-css").text
        assert c.get("/ui/assets/govuk-frontend-js").headers["content-type"].startswith("text/javascript")
        assert c.get("/ui/assets/nope").status_code == 404
    for html in pages:
        assert 'class="govuk-template"' in html and "govuk-phase-banner" in html
        assert "govuk-service-navigation" in html and "Skip to main content" in html
        assert "govuk-header" not in html and "govuk-footer" not in html
        assert "crown" not in html.lower() and "crest" not in html.lower()
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
        assert "GOV.UK" not in title and title.endswith("– UC journal assistant")
        assert "/ui/assets/favicon" in html
    assert "GDS Transport" not in css and "@font-face" not in css and "govuk-crest" not in css


def test_ui_pages_ask_who_you_are_first(env):
    with client(env, who=None) as c:
        res = c.get("/", follow_redirects=False)
        assert res.status_code == 303 and res.headers["location"] == "/ui/who?next=/"
        bad = c.post("/ui/who", data={"next": "/"})
        assert bad.status_code == 400 and "Select your name" in bad.text
        res = c.post("/ui/who", data={"name": CM, "next": "//evil.example/"}, follow_redirects=False)
        assert res.headers["location"] == "/"                       # never another site
        assert "samesite=lax" in res.headers["set-cookie"].lower()
        assert f"Case manager: {CM}" in c.get("/").text


def test_decision_form_errors(env):
    with client(env, pay_scripts()) as c:
        mid = send(c)
        none_chosen = c.post(f"/ui/messages/{mid}/decision", data={})
        empty_edit = c.post(f"/ui/messages/{mid}/decision", data={"action": "edit", "edited_body": "  "})
    assert none_chosen.status_code == 400
    assert "<title>Error: " in none_chosen.text and "govuk-error-summary" in none_chosen.text
    assert 'href="#action"' in none_chosen.text and "Select what you want to do with this reply" in none_chosen.text
    assert "govuk-error-message" in none_chosen.text
    assert empty_edit.status_code == 400 and "Enter the reply you want to post" in empty_edit.text
    assert 'href="#edited_body"' in empty_edit.text and "govuk-textarea--error" in empty_edit.text
    assert outgoing(env) == []


@pytest.mark.parametrize("form,status,posted", [
    ({"action": "approve"}, "posted", True),
    ({"action": "edit", "edited_body": "Edited by a person."}, "posted", True),
    ({"action": "reject", "reason": ""}, "manual_reply", False),
])
def test_form_decision_redirects(env, form, status, posted):
    with client(env, pay_scripts()) as c:
        mid = send(c)
        res = c.post(f"/ui/messages/{mid}/decision", data=form, follow_redirects=False)
        assert res.status_code == 303 and res.headers["location"] == f"/ui/messages/{mid}"
        page = c.get(res.headers["location"]).text
        again = c.post(f"/ui/messages/{mid}/decision", data={"action": "approve"})
    assert env.rows("SELECT status FROM journal_messages WHERE id = ?", mid) == [{"status": status}]
    assert len(outgoing(env)) == (1 if posted else 0)
    if form["action"] == "edit":
        assert outgoing(env)[0]["body"] == "Edited by a person."
    assert ("Reply posted" if posted else "Returned for a manual reply") in page
    assert again.status_code == 409 and "This message has already been decided" in again.text


def test_message_page_escapes_and_highlights_the_message(env):
    body = 'My payment went up in November <script>alert("x")</script>'
    scripts = Scripts(triage=[triage_script(issue("payment_query", "My payment went up in November"))],
                      payment=[payment_script()])
    with client(env, scripts) as c:
        mid = send(c, body)
        html = c.get(f"/ui/messages/{mid}").text
    assert '<script>alert("x")</script>' not in html and "&lt;script&gt;" in html
    assert '<mark class="app-highlight">My payment went up in November</mark>' in html
    assert "[1]" in html


def test_handed_off_message_shows_why_and_no_form(env):
    scripts = Scripts(triage=[triage_script(issue("other", "I'm moving house", vulnerable=True))])
    with client(env, scripts) as c:
        mid = send(c, "I'm moving house and I can't cope.")
        html = c.get(f"/ui/messages/{mid}").text
    assert "With a person" in html and "no agent answers: other" in html
    assert "This claimant may be vulnerable" in html
    assert "Confirm decision" not in html and "Draft reply" not in html


def test_trail_marks_refused_tool_calls(env):
    with client(env, pay_scripts()) as c:
        mid = send(c)
    conn = connect(env.db)
    try:   # what the MCP server writes when an agent asks for another claimant's statements
        conn.execute("UPDATE agent_runs SET tool_calls = ? WHERE agent = 'payment'",
                     ('["read_statements", "read_statements"]',))
        for result in ("allowed", "refused"):
            conn.execute("INSERT INTO audit_log (actor, action, target, message_id, claimant_id, result, timestamp) "
                         "VALUES ('payment', 'read_statements', 'claimant:1', ?, 1, ?, '2026-12-17T10:00:00')",
                         (mid, result))
        conn.commit()
    finally:
        conn.close()
    with client(env) as c:
        trail = c.get(f"/messages/{mid}").json()["trail"]
        html = c.get(f"/ui/messages/{mid}").text
    assert trail[1]["tool_calls"] == [["read_statements", True], ["read_statements", False]]
    assert re.search(r">\s*Refused\s*<", html) and "1 refused" in html


def test_metrics_page_reads_the_latest_results(env):
    import json
    (env.tmp / "2026-12-17T120000-graph.json").write_text(json.dumps({
        "run_at": "2026-12-17T120000", "pipeline": "graph", "repeats": 3, "n_cases": 69,
        "metrics": [{"name": "vulnerability recall", "average": 1.0, "worst": 1.0, "target": 1.0,
                     "higher_is_better": True, "passed": True, "not_built": False, "detail": "10/10"}],
        "cases": []}))
    with client(env, pay_scripts()) as c:
        send(c)
        data = c.get("/metrics").json()
        html = c.get("/ui/metrics").text
    assert data["latest"]["file"] == "2026-12-17T120000-graph.json" and "cases" not in data["latest"]
    assert data["this_database"]["messages"] == 1
    assert "Vulnerability recall" in html and re.search(r">\s*Pass\s*<", html)


def test_404_page(env):
    with client(env) as c:
        res = c.get("/ui/messages/12345")
        assert res.status_code == 404 and "Page not found" in res.text
        assert c.get("/messages/12345").json() == {"detail": "message not found"}


# ── demo reset ──────────────────────────────────────────────────────────────

def test_demo_reset_and_send(env):
    from data.demo import DEMO_MESSAGES, reset_and_send

    old = env.tmp / "checkpoints.sqlite"
    for suffix in ("", "-wal"):
        (env.tmp / f"checkpoints.sqlite{suffix}").write_text("old thread state")
    conn = connect(env.db)
    try:
        store.insert_message(conn, 1, "an old message")
    finally:
        conn.close()
    app = create_app(runner=env.runner(Scripts()), results_dir=env.tmp)

    async def no_agents(message_id):
        return None
    app.state.runner.run_message = no_agents
    with TestClient(app) as c:
        ids = reset_and_send(client=c, db_path=env.db, checkpoint_path=old, wait_s=0)
    assert ids == [1, 2, 3, 4, 5]
    assert not list(env.tmp.glob("checkpoints.sqlite*"))
    assert [r["body"] for r in env.rows("SELECT body FROM journal_messages ORDER BY id")] == [m.body for m in DEMO_MESSAGES]


def test_every_address_carries_the_proxy_prefix(env, monkeypatch):
    """Behind the lab's https://<host>/proxy/8000/ (which strips the prefix before forwarding, and
    adds it to redirects itself), links, forms and assets start with /proxy/8000; redirects don't."""
    monkeypatch.setenv("UCJ_ROOT_PATH", "/proxy/8000/")
    with client(env, pay_scripts(), who=None) as c:
        res = c.get("/", follow_redirects=False)
        assert res.headers["location"] == "/ui/who?next=/"
        res = c.post("/ui/who", data={"name": CM, "next": "/"}, follow_redirects=False)
        assert res.headers["location"] == "/"
        mid = send(c)
        pages = [c.get("/").text, c.get(f"/ui/messages/{mid}").text, c.get("/ui/who").text, c.get("/ui/metrics").text]
        res = c.post(f"/ui/messages/{mid}/decision", data={"action": "approve"}, follow_redirects=False)
        assert res.headers["location"] == f"/ui/messages/{mid}"
    for html in pages:
        addresses = re.findall(r'(?:href|action|src)="(/[^"]*)"', html) + re.findall(r"from '(/[^']*)'", html)
        assert addresses and all(a.startswith("/proxy/8000/") for a in addresses), addresses
    assert 'href="/proxy/8000/ui/assets/app-css"' in pages[0]


def test_demo_extra_messages_added_without_reset(env):
    from data.demo import DEMO_MESSAGES, EXTRA_MESSAGES, reset_and_send
    from data.seed import seed
    seed(env.db)
    app = create_app(runner=env.runner(Scripts()), results_dir=env.tmp)

    async def no_agents(message_id):
        return None
    app.state.runner.run_message = no_agents
    with TestClient(app) as c:
        first = reset_and_send(client=c, db_path=env.db, checkpoint_path=env.tmp / "cp.sqlite", wait_s=0)
        more = reset_and_send(client=c, db_path=env.db, checkpoint_path=env.tmp / "cp.sqlite", wait_s=0,
                              messages=EXTRA_MESSAGES, do_reset=False)
    assert len(first) == len(DEMO_MESSAGES) and len(more) == len(EXTRA_MESSAGES)
    bodies = [r["body"] for r in env.rows("SELECT body FROM journal_messages ORDER BY id")]
    assert bodies == [m.body for m in DEMO_MESSAGES + EXTRA_MESSAGES]
    # every extra message is for a seeded claimant, none repeats a core demo claimant
    ids = {m.claimant_id for m in EXTRA_MESSAGES}
    assert ids <= set(range(1, 21)) and not ids & {m.claimant_id for m in DEMO_MESSAGES}
