"""Jinja2 templates for the case manager screens, with the GOV.UK Frontend component macros
(govuk-frontend-jinja 4.1.0, matching GOV.UK Frontend 6.3.0) on the loader.

Display helpers (status tags, money, waiting time) live here so the templates stay simple.
"""

from __future__ import annotations

import re

from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, FileSystemLoader, PackageLoader, PrefixLoader, select_autoescape
from markupsafe import Markup, escape

from config.settings import PROJECT_ROOT

TEMPLATE_DIR = PROJECT_ROOT / "ui" / "templates"
STATIC_DIR = PROJECT_ROOT / "ui" / "static"
SERVICE_NAME = "UC journal assistant"

# Message status -> (words, tag class). Colour always comes with words. In GOV.UK Frontend 6 the
# plain tag is blue, so blue has no modifier class.
STATUS_TAGS: dict[str, tuple[str, str]] = {
    "received": ("Processing", "govuk-tag--grey"),
    "triaged": ("Processing", "govuk-tag--grey"),
    "drafting": ("Processing", "govuk-tag--grey"),
    "reviewed": ("Processing", "govuk-tag--grey"),
    "awaiting_approval": ("Awaiting approval", ""),
    "needs_human": ("With a person", "govuk-tag--orange"),
    "failed": ("Failed", "govuk-tag--red"),
    "approved": ("Posting", "govuk-tag--grey"),
    "edited": ("Posting", "govuk-tag--grey"),
    "rejected": ("Returning", "govuk-tag--grey"),
    "posted": ("Posted", "govuk-tag--green"),
    "manual_reply": ("Manual reply", "govuk-tag--purple"),
}
ISSUE_TAGS: dict[str, tuple[str, str]] = {
    "payment_query": ("Payment", ""),
    "change_of_rent": ("Rent", "govuk-tag--purple"),
    "health": ("Health", "govuk-tag--turquoise"),
    "other": ("Other", "govuk-tag--grey"),
}
ISSUE_TITLES = {"payment_query": "Payment query", "change_of_rent": "Change of rent", "health": "Health",
                "other": "Other"}
ISSUE_STATUS = {"open": "Open", "drafted": "Answered in the draft", "handed_off": "Handed to a person",
                "failed": "Failed"}
CHANGE_TAGS = {"pending": ("Pending", ""), "approved": ("Applied", "govuk-tag--green"),
               "rejected": ("Not applied", "govuk-tag--grey")}
OUTCOME_TAGS = {"answered": ("Answered", "govuk-tag--green"), "handed_off": ("Handed off", "govuk-tag--orange"),
                "failed": ("Failed", "govuk-tag--red"), "refused": ("Refused", "govuk-tag--red")}
FIELD_LABELS = {"housing_costs": "Rent (housing costs)", "work_capability": "Work capability",
                "health_declared_on": "Health condition reported on", "earnings": "Earnings",
                "children": "Children", "lcwra_rate": "LCWRA rate"}
CAPABILITY = {"none": "None", "assessment_pending": "Assessment pending", "lcw": "LCW", "lcwra": "LCWRA"}
STATUS_FILTER_LABELS = {"to_review": "To review (not finished)", "awaiting_approval": "Awaiting approval",
                        "needs_human": "With a person", "failed": "Failed", "processing": "Processing",
                        "done": "Posted or manual reply", "all": "All messages"}
FILTER_EMPTY = {"to_review": "There are no messages to review."}


def money(pence: int | str | None) -> str:
    if pence is None or pence == "":
        return ""
    p = int(pence)
    return f"£{p // 100:,}.{p % 100:02d}"


def field_value(field: str, value) -> str:
    """A claimant field's value as a case manager reads it."""
    if value is None:
        return "Not set"
    if field in ("housing_costs", "earnings"):
        return money(value) + (" a month" if field == "housing_costs" else "")
    if field == "work_capability":
        return CAPABILITY.get(str(value), str(value))
    return str(value)


def waiting(minutes: int) -> str:
    if minutes < 1:
        return "less than a minute"
    d, rest = divmod(minutes, 60 * 24)
    h, m = divmod(rest, 60)
    parts = [f"{d} day{'s' * (d != 1)}"] if d else []
    if h:
        parts.append(f"{h} hour{'s' * (h != 1)}")
    if m and not d:
        parts.append(f"{m} minute{'s' * (m != 1)}")
    return " ".join(parts)


def tag(kind: str, key: str) -> dict:
    """Options for govukTag."""
    table = {"status": STATUS_TAGS, "issue": ISSUE_TAGS, "change": CHANGE_TAGS, "outcome": OUTCOME_TAGS}[kind]
    text, classes = table.get(key, (key.replace("_", " ").capitalize(), "govuk-tag--grey"))
    return {"text": text, "classes": classes}


def highlight(body: str, issues: list) -> Markup:
    """The message with each issue's quoted span marked, followed by its number ("[1]"). The number
    links span and issue, so the highlight doesn't rely on colour. Spans that overlap or can't be
    found are left unmarked (the issue card still quotes them)."""
    marks: list[tuple[int, int, int]] = []
    for n, issue in enumerate(issues, 1):
        span = issue.quoted_span
        start = body.find(span) if span else -1
        if start >= 0 and not any(start < e and start + len(span) > s for s, e, _ in marks):
            marks.append((start, start + len(span), n))
    out, pos = [], 0
    for s, e, n in sorted(marks):
        out.append(escape(body[pos:s]))
        out.append(Markup('<mark class="app-highlight">{}</mark> <span class="govuk-!-font-weight-bold">[{}]</span>')
                   .format(body[s:e], n))
        pos = e
    out.append(escape(body[pos:]))
    return Markup("").join(out)


def paragraphs(text: str | None) -> Markup:
    """Plain text as <p class="govuk-body"> paragraphs (blank line = new paragraph)."""
    if not text:
        return Markup("")
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return Markup("").join(Markup('<p class="govuk-body">{}</p>').format(p) for p in paras)


def form_errors(action: str | None, edited_body: str | None) -> list[dict]:
    """Error summary items, in the Design System's shape: {"text": ..., "href": "#field-id"}."""
    if action not in ("approve", "edit", "reject"):
        return [{"text": "Select what you want to do with this reply", "href": "#action"}]
    if action == "edit" and not (edited_body or "").strip():
        return [{"text": "Enter the reply you want to post", "href": "#edited_body"}]
    return []


def make_templates() -> Jinja2Templates:
    """Jinja2Templates whose loader finds ui/templates and the govuk_frontend_jinja macros."""
    from jinja2 import Environment

    env = Environment(
        loader=ChoiceLoader([FileSystemLoader(str(TEMPLATE_DIR)),
                             PrefixLoader({"govuk_frontend_jinja": PackageLoader("govuk_frontend_jinja")})]),
        autoescape=select_autoescape(["html"]),
    )
    env.globals.update(service_name=SERVICE_NAME, tag=tag, money=money, field_value=field_value, waiting=waiting,
                       field_labels=FIELD_LABELS, issue_titles=ISSUE_TITLES, issue_status=ISSUE_STATUS,
                       status_filter_labels=STATUS_FILTER_LABELS, highlight=highlight, paragraphs=paragraphs,
                       capability=CAPABILITY)
    return Jinja2Templates(env=env)
