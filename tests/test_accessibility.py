"""Automated accessibility checks on every case manager screen (WCAG 2.2 AA, PLAN.md section 8).

The pages are rendered once, in every state a case manager can see (empty queue, a draft waiting,
a handed-off message, a failed one, a posted one, form errors, metrics, 404), and each rule runs on
each page. Parsing uses the standard library only.

What this can't check (do these by hand, see docs/accessibility-notes.md): colour contrast, focus
order and visibility, 400% zoom, and how it sounds in a screen reader.
"""

from __future__ import annotations

import json
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from api.identity import COOKIE
from api.main import create_app
from data.seed import seed
from orchestrator.nodes import Deps
from orchestrator.runner import Runner
from tests.fakes import Scripts, local_tools
from tests.test_graph import PAY_MSG, issue, payment_script, triage_script
from tests.test_graph_day3 import change_script

CM = "Sam Ridley"
RENT_MSG = "My landlord is putting my rent up to £690 a month."
RENT_TEXT = "We have noted your new rent of £690.00. A member of the team will check it first."
HANDOFF_MSG = "I'm moving house and I can't cope."


# ── a small DOM ─────────────────────────────────────────────────────────────

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Node:
    def __init__(self, tag: str, attrs: dict, parent: Node | None):
        self.tag, self.attrs, self.parent, self.children = tag, attrs, parent, []

    def iter(self):
        for c in self.children:
            if isinstance(c, Node):
                yield c
                yield from c.iter()

    def find_all(self, *tags: str) -> list[Node]:
        return [n for n in self.iter() if n.tag in tags]

    def text(self) -> str:
        return " ".join("".join(c if isinstance(c, str) else c.text() for c in self.children).split())

    def ancestors(self):
        p = self.parent
        while p is not None:
            yield p
            p = p.parent

    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def __repr__(self):
        a = " ".join(f'{k}="{v}"' for k, v in self.attrs.items() if k in ("id", "name", "href", "type", "class"))
        return f"<{self.tag} {a}>"


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, {k: (v or "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse(html: str) -> Node:
    b = _Builder()
    b.feed(html)
    b.close()
    return b.root


# ── the pages ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def pages(tmp_path_factory) -> dict[str, tuple[int, str]]:
    tmp = tmp_path_factory.mktemp("a11y")
    db = seed(tmp / "a11y.db")
    scripts = Scripts(
        triage=[triage_script(issue("payment_query", "my payment went up in November")),
                triage_script(issue("change_of_rent", "putting my rent up to £690 a month")),
                triage_script(issue("other", "I'm moving house", vulnerable=True))],   # a 4th message fails
        payment=[payment_script()],
        change=[change_script(RENT_TEXT, [{"label": "new rent", "amount": 69000, "source": "propose_change"}])])
    deps = Deps(db_path=db, mcp_url="unused", model_factory=scripts, tool_loader=local_tools(db), use_reviewer=False)
    (tmp / "2026-12-17T120000-graph.json").write_text(json.dumps({
        "run_at": "2026-12-17T120000", "pipeline": "graph", "repeats": 1, "n_cases": 1,
        "metrics": [{"name": "vulnerability recall", "average": 1.0, "worst": 1.0, "target": 1.0,
                     "higher_is_better": True, "passed": True, "not_built": False, "detail": "1/1"}],
        "cases": []}))
    app = create_app(runner=Runner(deps=deps, checkpoint_path=tmp / "checkpoints.sqlite"), results_dir=tmp)

    out: dict[str, tuple[int, str]] = {}

    def keep(name, res):
        out[name] = (res.status_code, res.text)

    with TestClient(app) as c:
        keep("who", c.get("/ui/who"))
        keep("who: error", c.post("/ui/who", data={"next": "/"}))
        c.cookies.set(COOKIE, CM)
        keep("queue: empty", c.get("/"))
        ids = [c.post("/messages", json={"claimant_id": 1, "body": body}).json()["message_id"]
               for body in (PAY_MSG, RENT_MSG, HANDOFF_MSG, "Hello?")]
        pay, rent, handoff, failed = ids
        keep("queue", c.get("/"))
        keep("queue: all", c.get("/?status=all&vulnerable_only=true"))
        keep("message: payment draft", c.get(f"/ui/messages/{pay}"))
        keep("message: rent change", c.get(f"/ui/messages/{rent}"))
        keep("message: handed off", c.get(f"/ui/messages/{handoff}"))
        keep("message: failed", c.get(f"/ui/messages/{failed}"))
        keep("message: no choice error", c.post(f"/ui/messages/{pay}/decision", data={}))
        keep("message: empty edit error", c.post(f"/ui/messages/{pay}/decision",
                                                  data={"action": "edit", "edited_body": " "}))
        c.post(f"/ui/messages/{pay}/decision", data={"action": "approve"})
        keep("message: posted", c.get(f"/ui/messages/{pay}"))
        keep("message: already decided", c.post(f"/ui/messages/{pay}/decision", data={"action": "approve"}))
        keep("queue: after decision", c.get(f"/?done={pay}&outcome=posted"))
        keep("metrics", c.get("/ui/metrics"))
        keep("not found", c.get("/ui/messages/99999"))
    return out


PAGE_NAMES = ["who", "who: error", "queue: empty", "queue", "queue: all", "message: payment draft",
              "message: rent change", "message: handed off", "message: failed", "message: no choice error",
              "message: empty edit error", "message: posted", "message: already decided",
              "queue: after decision", "metrics", "not found"]
ERROR_PAGES = ["who: error", "message: no choice error", "message: empty edit error", "message: already decided"]


def test_every_page_rendered_in_the_expected_state(pages):
    assert sorted(pages) == sorted(PAGE_NAMES)
    status = {name: code for name, (code, _) in pages.items()}
    assert status["who: error"] == 400 and status["message: no choice error"] == 400
    assert status["message: already decided"] == 409 and status["not found"] == 404
    html = {name: text for name, (_, text) in pages.items()}
    assert "Awaiting approval" in html["message: payment draft"]
    assert "With a person" in html["message: handed off"]
    assert "Failed" in html["message: failed"]
    assert "Posted" in html["message: posted"]


@pytest.fixture(params=PAGE_NAMES)
def page(request, pages) -> tuple[str, Node]:
    _, html = pages[request.param]
    return request.param, parse(html)


# ── rules ───────────────────────────────────────────────────────────────────

FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary"}
CONTROLS = {"input", "select", "textarea"}
VAGUE_LINKS = {"click here", "here", "more", "read more", "link", "this link"}


def ids(doc: Node) -> dict[str, Node]:
    return {n.attrs["id"]: n for n in doc.iter() if "id" in n.attrs}


def is_focusable(n: Node) -> bool:
    if n.attrs.get("tabindex", "").lstrip("-").isdigit():
        return int(n.attrs["tabindex"]) >= 0
    if n.tag == "a":
        return "href" in n.attrs
    if n.tag == "input":
        return n.attrs.get("type") != "hidden"
    return n.tag in FOCUSABLE


def accessible_name(n: Node, by_id: dict[str, Node]) -> str:
    if n.attrs.get("aria-label", "").strip():
        return n.attrs["aria-label"].strip()
    if n.attrs.get("aria-labelledby"):
        return " ".join(by_id[i].text() for i in n.attrs["aria-labelledby"].split() if i in by_id).strip()
    imgs = " ".join(i.attrs.get("alt", "") for i in n.find_all("img"))
    return (n.text() + " " + imgs).strip()


def test_language_is_set(page):
    _, doc = page
    [html] = doc.find_all("html")
    assert html.attrs.get("lang") == "en"


def test_one_meaningful_title(page):
    name, doc = page
    titles = doc.find_all("title")
    assert len(titles) == 1
    title = titles[0].text()
    assert title.endswith("– UC journal assistant") and len(title) > len("– UC journal assistant") + 2
    has_errors = any("govuk-error-summary" in n.classes() for n in doc.iter())
    assert title.startswith("Error: ") == has_errors, title     # WCAG 3.3.1: errors announced on load


def test_titles_differ_between_screens(pages):
    def title(name):
        return parse(pages[name][1]).find_all("title")[0].text()
    screens = ["who", "queue", "message: payment draft", "metrics", "not found"]
    assert len({title(s) for s in screens}) == len(screens)


def test_skip_link_first_and_main_landmark(page):
    _, doc = page
    by_id = ids(doc)
    [body] = doc.find_all("body")
    first = next(n for n in body.iter() if is_focusable(n))
    assert first.tag == "a" and first.attrs["href"] == "#main-content" and "govuk-skip-link" in first.classes()
    mains = doc.find_all("main")
    assert len(mains) == 1 and mains[0].attrs.get("id") == "main-content" and by_id["main-content"] is mains[0]


# GOV.UK puts the error summary and notification banner above the h1, each with an h2 title.
ABOVE_H1 = {"govuk-error-summary", "govuk-notification-banner"}


def test_headings_one_h1_and_no_skipped_levels(page):
    _, doc = page
    heads = [n for n in doc.iter() if n.tag in ("h1", "h2", "h3", "h4", "h5", "h6")
             and not any(a.classes() & ABOVE_H1 for a in n.ancestors())]
    h1s = [h for h in heads if h.tag == "h1"]
    assert len(h1s) == 1 and h1s[0].text(), heads
    assert any(a.tag == "main" for a in h1s[0].ancestors()), "the h1 is outside <main>"
    levels = [int(h.tag[1]) for h in heads]
    assert levels[0] == 1, f"first heading is {heads[0]}"
    for prev, (cur, h) in zip(levels, zip(levels[1:], heads[1:])):
        assert cur <= prev + 1, f"{h} ({h.text()!r}) skips from h{prev}"
    assert all(h.text() for h in heads), "empty heading"


def test_ids_are_unique(page):
    _, doc = page
    seen = [n.attrs["id"] for n in doc.iter() if "id" in n.attrs]
    assert len(seen) == len(set(seen)), sorted({i for i in seen if seen.count(i) > 1})


def test_id_references_point_somewhere(page):
    _, doc = page
    by_id = ids(doc)
    for n in doc.iter():
        refs = []
        if n.tag == "label" and n.attrs.get("for"):
            refs.append(n.attrs["for"])
        for attr in ("aria-describedby", "aria-labelledby", "aria-controls"):
            refs += n.attrs.get(attr, "").split()
        if n.tag == "a" and n.attrs.get("href", "").startswith("#") and len(n.attrs["href"]) > 1:
            refs.append(n.attrs["href"][1:])
        missing = [r for r in refs if r not in by_id]
        assert not missing, f"{n} points to missing id(s) {missing}"


def test_form_controls_have_labels(page):
    _, doc = page
    by_id = ids(doc)
    labelled = {lab.attrs["for"] for lab in doc.find_all("label") if lab.attrs.get("for") and lab.text()}
    for n in doc.find_all(*CONTROLS):
        if n.tag == "input" and n.attrs.get("type") in ("hidden", "submit", "button"):
            continue
        ok = (n.attrs.get("id") in labelled or accessible_name(n, by_id) if n.tag != "input" else
              n.attrs.get("id") in labelled or n.attrs.get("aria-label") or n.attrs.get("aria-labelledby")
              or any(a.tag == "label" and a.text() for a in n.ancestors()))
        assert ok, f"{n} has no label"


def test_radio_and_checkbox_groups_have_a_legend(page):
    _, doc = page
    for n in doc.find_all("input"):
        if n.attrs.get("type") not in ("radio", "checkbox"):
            continue
        fieldset = next((a for a in n.ancestors() if a.tag == "fieldset"), None)
        assert fieldset is not None, f"{n} isn't in a fieldset"
        legend = next((c for c in fieldset.children if isinstance(c, Node) and c.tag == "legend"), None)
        assert legend is not None and legend.text(), f"the fieldset around {n} has no legend"


def test_links_and_buttons_have_clear_names(page):
    _, doc = page
    by_id = ids(doc)
    for n in doc.find_all("a", "button"):
        if n.tag == "a" and "href" not in n.attrs:
            continue
        name = accessible_name(n, by_id)
        assert name, f"{n} has no accessible name"
        assert name.lower() not in VAGUE_LINKS, f"{n} says only {name!r}"


def test_links_opening_elsewhere_say_so(page):
    _, doc = page
    for a in doc.find_all("a"):
        if a.attrs.get("target") == "_blank":
            assert "new tab" in a.text().lower() or "new window" in a.text().lower(), f"{a} opens a new tab silently"


def test_images_have_alt_and_decorative_svgs_are_hidden(page):
    _, doc = page
    for img in doc.find_all("img"):
        assert "alt" in img.attrs, f"{img} has no alt"
    for svg in doc.find_all("svg"):
        decorative = svg.attrs.get("aria-hidden") == "true"
        named = svg.attrs.get("aria-label") or svg.attrs.get("aria-labelledby") or any(
            c.tag == "title" for c in svg.iter())
        assert decorative or (svg.attrs.get("role") == "img" and named), f"{svg} is neither hidden nor named"


def test_tables_have_captions_and_header_scopes(page):
    _, doc = page
    for table in doc.find_all("table"):
        caption = next((c for c in table.children if isinstance(c, Node) and c.tag == "caption"), None)
        assert (caption is not None and caption.text()) or table.attrs.get("aria-label"), f"{table} has no caption"
        ths = table.find_all("th")
        assert ths, f"{table} has no header cells"
        for th in ths:
            in_head = any(a.tag == "thead" for a in th.ancestors())
            assert th.attrs.get("scope") == ("col" if in_head else "row"), f"{th} ({th.text()!r}) needs a scope"
            assert th.text() or th.attrs.get("aria-label"), f"empty header cell in {table}"


def test_nothing_hidden_can_take_focus(page):
    _, doc = page
    for n in doc.iter():
        if n.attrs.get("aria-hidden") == "true":
            inside = [c for c in n.iter() if is_focusable(c)]
            assert not inside, f"{n} is aria-hidden but holds focusable {inside}"


def test_no_positive_tabindex(page):
    _, doc = page
    for n in doc.iter():
        t = n.attrs.get("tabindex", "")
        assert not (t.isdigit() and int(t) > 0), f"{n} has tabindex={t}"


def test_zoom_not_blocked_and_no_auto_refresh(page):
    _, doc = page
    for m in doc.find_all("meta"):
        content = m.attrs.get("content", "").replace(" ", "").lower()
        if m.attrs.get("name") == "viewport":
            assert "user-scalable=no" not in content and "maximum-scale" not in content     # WCAG 1.4.4
        assert m.attrs.get("http-equiv", "").lower() != "refresh"                          # WCAG 2.2.1


def test_status_tags_use_words_not_only_colour(page):
    _, doc = page
    for n in doc.iter():
        if "govuk-tag" in n.classes():
            assert n.text(), f"{n} is an empty coloured tag"


@pytest.mark.parametrize("name", ERROR_PAGES)
def test_error_summary_links_to_the_field_with_its_message(pages, name):
    doc = parse(pages[name][1])
    by_id = ids(doc)
    [summary] = [n for n in doc.iter() if "govuk-error-summary" in n.classes()]
    assert any(a.tag == "main" for a in summary.ancestors())
    assert summary.attrs.get("data-module") == "govuk-error-summary"       # moves focus to the summary on load
    links = [a for a in summary.find_all("a") if a.attrs.get("href", "").startswith("#")]
    assert links, "the error summary has no links"
    for a in links:
        target = by_id[a.attrs["href"][1:]]
        if target.tag == "main":
            continue                                                       # a page-level error, not a field
        assert target.tag in CONTROLS, f"{a.text()!r} links to {target}, not a field"
        holder = target if target.attrs.get("aria-describedby") else next(
            (p for p in target.ancestors() if p.tag == "fieldset" and p.attrs.get("aria-describedby")), None)
        assert holder is not None, f"{target} isn't described by its error"
        described = [by_id[i] for i in holder.attrs["aria-describedby"].split()]
        msgs = [d for d in described if "govuk-error-message" in d.classes()]
        assert msgs and a.text() in msgs[0].text(), f"{target}'s error message doesn't match {a.text()!r}"


# ── the rules catch what they should ────────────────────────────────────────

GOOD = ('<html lang="en"><head><title>Queue – UC journal assistant</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"></head><body>'
        '<a href="#main-content" class="govuk-skip-link">Skip to main content</a>'
        '<main id="main-content"><h1>Queue</h1>{}</main></body></html>')

BROKEN = [
    (test_language_is_set, GOOD.replace(' lang="en"', "")),
    (test_one_meaningful_title, GOOD.replace("Queue – ", "")),
    (test_skip_link_first_and_main_landmark, GOOD.replace('<a href="#main-content"', '<a href="/"')),
    (test_headings_one_h1_and_no_skipped_levels, GOOD.format("<h3>Skipped h2</h3>")),
    (test_headings_one_h1_and_no_skipped_levels, GOOD.format("<h1>Second h1</h1>")),
    (test_ids_are_unique, GOOD.format('<p id="x">a</p><p id="x">b</p>')),
    (test_id_references_point_somewhere, GOOD.format('<input id="a" aria-describedby="gone">')),
    (test_form_controls_have_labels, GOOD.format('<input id="a" name="a" type="text">')),
    (test_radio_and_checkbox_groups_have_a_legend,
     GOOD.format('<label for="r">Yes</label><input id="r" type="radio" name="r">')),
    (test_links_and_buttons_have_clear_names, GOOD.format('<a href="/x">click here</a>')),
    (test_links_and_buttons_have_clear_names, GOOD.format("<button></button>")),
    (test_links_opening_elsewhere_say_so, GOOD.format('<a href="/x" target="_blank">Guidance</a>')),
    (test_images_have_alt_and_decorative_svgs_are_hidden, GOOD.format('<img src="x.png">')),
    (test_images_have_alt_and_decorative_svgs_are_hidden, GOOD.format("<svg><path/></svg>")),
    (test_tables_have_captions_and_header_scopes,
     GOOD.format("<table><thead><tr><th>Name</th></tr></thead></table>")),
    (test_tables_have_captions_and_header_scopes,
     GOOD.format('<table><caption>People</caption><thead><tr><th>Name</th></tr></thead></table>')),
    (test_nothing_hidden_can_take_focus, GOOD.format('<div aria-hidden="true"><a href="/x">Hidden</a></div>')),
    (test_no_positive_tabindex, GOOD.format('<p tabindex="3">x</p>')),
    (test_zoom_not_blocked_and_no_auto_refresh, GOOD.replace("initial-scale=1", "initial-scale=1, user-scalable=no")),
    (test_zoom_not_blocked_and_no_auto_refresh, GOOD.replace("</head>", '<meta http-equiv="refresh" content="30"></head>')),
    (test_status_tags_use_words_not_only_colour, GOOD.format('<strong class="govuk-tag govuk-tag--red"></strong>')),
]


def test_a_correct_page_passes_every_rule():
    doc = parse(GOOD.format('<table><caption>People</caption><thead><tr><th scope="col">Name</th></tr></thead>'
                            '<tbody><tr><td>Ann</td></tr></tbody></table>'))
    for rule in {r for r, _ in BROKEN}:
        rule(("good", doc))


@pytest.mark.parametrize("rule,html", BROKEN, ids=[f"{r.__name__}-{i}" for i, (r, _) in enumerate(BROKEN)])
def test_each_rule_catches_a_broken_page(rule, html):
    with pytest.raises((AssertionError, StopIteration, ValueError)):
        rule(("broken", parse(html)))
