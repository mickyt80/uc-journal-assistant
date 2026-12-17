# Day 4 implementation

How to build what `DAY4.md` lists: the API, the audit log, and the case manager screens. No code
here; this is the design to code from.

The screens are server-rendered Jinja templates built with the GOV.UK Design System (GOV.UK
Frontend), without GOV.UK branding (open decision 1 in `PLAN.md`, decided). Section 5 has the
set-up, the layout and the component for every part of each screen.

## Build order

1. API application and the start-message endpoint
2. Read endpoints (queue, one message)
3. Decision endpoints (approve, edit, reject)
4. Audit log additions
5. GOV.UK Frontend set-up and layout, then the screens: queue, then message
6. Agent trail
7. Demo data, run-through and accessibility check

## Files created today

```
api/
├── main.py           app setup, routes
├── models.py         request and response shapes (Pydantic)
├── queries.py        database reads for the queue and message screens
└── identity.py       who the case manager is (simple, for the audit log)
ui/
├── templates.py      Jinja2Templates with the govuk_frontend_jinja macros on the loader
├── frontend/         package.json (govuk-frontend 6.3.0, sass), app.scss, build.sh
│                     (Node only here, only to rebuild the CSS)
├── templates/        layout.html, queue.html, message.html, _trail.html, _issue_card.html,
│                     who.html, metrics.html, 404.html, 500.html
└── static/
    ├── app.css               built from app.scss, committed
    ├── govuk/                govuk-frontend.min.js and assets/images from GOV.UK Frontend 6.3.0
    └── icons/                our own favicon and app icons (not the GOV.UK ones)
```

New requirements: `govuk-frontend-jinja==4.1.0`, `jinja2`, `python-multipart` (HTML forms).

## 1. Running the graph from the API

The graph can take tens of seconds per message, so the API must not wait for it.

- Receiving a message saves it with status "received", starts the graph as a background task, and
  returns the message ID straight away.
- The screens read the status from the database, so a message appears in the queue once triage has
  run (vulnerable ones at the top immediately).
- Resuming after a decision is also a background task; the screen shows "posting…" until done.
- One graph run per message at a time. A second start or decision for the same message is refused.

## 2. Endpoints

| Endpoint | Input | Output | Rules |
|---|---|---|---|
| `POST /messages` | claimant ID, message text | message ID, status | synthetic claimants only |
| `GET /queue` | optional filter: status, vulnerable only | list of rows (below) | sorted: vulnerable first, then oldest |
| `GET /messages/{id}` | | message detail (below) | |
| `POST /messages/{id}/approve` | case manager | final status | only when status is "awaiting approval" |
| `POST /messages/{id}/edit` | case manager, edited text | final status | edited text required; the agents' draft is kept |
| `POST /messages/{id}/reject` | case manager, optional reason | status "manual reply" | proposed changes marked rejected |
| `GET /metrics` | | latest measurement results, cost and time summaries | read from `eval/results/` and `agent_runs` |
| `POST /ui/messages/{id}/decision` | HTML form: action, edited reply, reason | 303 redirect to the message page | the screens' form; calls the same code as the three decision endpoints; re-shows the form with errors if invalid |

### Queue row

message ID, claimant name, vulnerable (true/false), issue types, status, time waiting, failed reason
if any.

### Message detail

| Part | Content |
|---|---|
| message | text, date, claimant summary (with health status only, never conditions) |
| issues | type, summary, quoted span, vulnerable, status |
| draft | body, citations (chunk ID, title, section, source URL), reviewer checklist and reasons |
| proposed changes | field, old value, new value, evidence needed, status |
| trail | see section 6 |
| decision | if decided: action, who, when, posted text |

### Decision rules

- **Approve:** posts the draft as an outgoing journal message, applies every pending change for this
  message, marks them approved.
- **Edit:** posts the edited text, keeps the original draft for measurement, applies pending
  changes.
- **Reject:** posts nothing, applies nothing, marks changes rejected, sets status "manual reply".
- Every decision goes through resuming the graph; the API never writes to `claimants` or posts to the
  journal itself.

**Changes and evidence:** if a proposed change needs evidence, approving the message doesn't apply
that change; it stays pending with "evidence awaited". Decide whether to add a separate "evidence
received" action, or leave that out of scope for the week. Leaving it out is fine; say so in the
demo.

## 3. Case manager identity (`api/identity.py`)

No real login this week. A simple choice of case manager name at the top of the screen, stored in a
cookie, is enough for the audit log to record who decided. Say in the ISO note that real login is out
of scope.

## 4. Audit log additions

Add rows for:

| Action | Target | Detail |
|---|---|---|
| message received | message ID | |
| triage done | message ID | number of issues, vulnerable or not |
| draft saved | draft ID | |
| decision | message ID | approve, edit or reject, case manager |
| change applied | proposed change ID | field, old value, new value |
| reply posted | journal message ID | |
| failed | message ID | step and error type |

Never store message text, reply text or health conditions in the log. Health status changes are
logged as field names and status values only.

**Check:** for one message, list its audit rows in time order; it should read as the full story.

## 5. Screens

### Design system: what to use and what not to use

The screens use the [GOV.UK Design System](https://design-system.service.gov.uk/) (GOV.UK
Frontend) and follow
[Using GOV.UK Frontend without GOV.UK branding](https://frontend.design-system.service.gov.uk/using-govuk-frontend-without-govuk-branding/),
because this is a training project on synthetic data, not a service on GOV.UK.

| Use | Don't use |
|---|---|
| GOV.UK Frontend CSS and JavaScript, components, grid (`govuk-grid-row`, `govuk-grid-column-two-thirds`), typography (`govuk-heading-l`, `govuk-body`, `govuk-caption-l`), spacing classes, and the patterns | the GOV.UK header and GOV.UK footer components, the crown and GOV.UK logotype, the GDS Transport font, GOV.UK brand colours, GOV.UK favicons, app icons and sharing image, "GOV.UK" in page titles |

Your own CSS is limited to a few `app-` prefixed classes (the highlight in the message), using
GOV.UK Frontend's colour and spacing functions.

### Versions

| Package | Version | Why |
|---|---|---|
| GOV.UK Frontend | 6.3.0 (pinned) | the version `govuk-frontend-jinja` 4.1.0 is tested against; also the minimum for the "without GOV.UK branding" guidance. The latest is 6.6.0 (October 2026): don't upgrade past what the Jinja port has been tested with without checking the macros. |
| `govuk-frontend-jinja` | 4.1.0 (pinned) | Jinja versions of the component macros. A community tool (HM Land Registry), not supported by the Design System team. |

### Set-up (`ui/frontend/`, once)

1. `npm install govuk-frontend@6.3.0 sass` in `ui/frontend/` (Node is used only here).
2. `app.scss`:

   ```scss
   @use "pkg:govuk-frontend" as * with (
     $govuk-font-family: ("Helvetica Neue", Helvetica, Arial, sans-serif),
     $govuk-include-default-font-face: false,
     $govuk-assets-path: "/ui/static/govuk/assets/"
   );

   .app-highlight { background-color: govuk-tint(govuk-colour("yellow"), 50%); padding: 0 2px; }
   ```

3. `build.sh`: compile with `npx sass --pkg-importer=node --style=compressed app.scss ../static/app.css`,
   then copy `node_modules/govuk-frontend/dist/govuk/govuk-frontend.min.js` and the
   `assets/images` folder (not the fonts) to `ui/static/govuk/`. Replace the icons with your own,
   keeping the file names the layout expects.
4. Commit `ui/static/`. The app and the Docker image never need Node.

**No Node at all (fallback):** download `release-v6.3.0.zip` from the GOV.UK Frontend releases page,
use its precompiled CSS and JS, and don't copy the `assets/fonts` folder: without the font files the
browser uses Arial. You can't change Sass settings this way, so the highlight class goes in a small
`app.css` of its own.

### Templates with FastAPI

FastAPI's `Jinja2Templates` gets a loader that finds both our templates and the component macros:

```python
ChoiceLoader([FileSystemLoader("ui/templates"),
              PrefixLoader({"govuk_frontend_jinja": PackageLoader("govuk_frontend_jinja")})])
```

Components are called as macros, with the same options as the Design System's Nunjucks examples
(keys in quotes):

```jinja
{%- from "govuk_frontend_jinja/components/tag/macro.html" import govukTag -%}
{{ govukTag({"text": "Vulnerable", "classes": "govuk-tag--red"}) }}
```

### Layout (`layout.html`), on every page

| Part | Component or markup |
|---|---|
| Page | `<html class="govuk-template">`, `<body class="govuk-template__body">`, the `js-enabled` / `govuk-frontend-supported` script, and `govuk-frontend.min.js` as a module with `initAll()` |
| Title | "&lt;page&gt; – UC journal assistant" ("Error: " first when the page shows errors) |
| Skip link | **Skip link** to `#main-content` |
| Service name and menu | **Service navigation**: service name "UC journal assistant" (links to the queue), items Queue and Metrics, and "Case manager: Sam (change)" |
| Phase banner | **Phase banner**, tag "Prototype": "Sample data only. This is a training project, not a government service." |
| Main | `govuk-width-container`, `govuk-main-wrapper`, `id="main-content"` |
| Footer | plain `<footer>` with `govuk-body-s` text; not the GOV.UK footer component |
| Icons | our own favicon and `theme-color` |

No GOV.UK header and no Generic header: the generic header is for public-facing services, and this
one is for staff. The service navigation is enough.

### Queue (`queue.html`)

| Part | Component |
|---|---|
| Heading | `govuk-heading-l` "Messages to review" |
| After a decision | **Notification banner**, success: "Reply posted for message 41" (or "Message 41 returned for a manual reply") |
| Filters (Should) | **Checkboxes** (small) "Vulnerable only", **Select** "Status", **Button** (secondary) "Apply filters", in a GET form |
| Refresh | **Button** (secondary) "Refresh". No automatic refresh: it fails WCAG 2.2.1 (timing) and moves screen reader users. |
| Rows | **Table** with a caption, sorted vulnerable first, then oldest |
| Empty | `govuk-body` "There are no messages to review." |
| Many rows | **Pagination** (only if needed) |

| Column | Content |
|---|---|
| Claimant | link to the message screen (the name is the link text) |
| Vulnerable | **Tag** red "Vulnerable", or nothing |
| Issues | **Tags**: Payment (blue), Rent (purple), Health (turquoise), Other (grey) |
| Status | **Tag**: Processing (grey), Awaiting approval (blue), With a person (orange), Failed (red), Posted (green) |
| Waiting | "2 hours 15 minutes" |

Tag colours always come with words, so nothing relies on colour alone.

### Message (`message.html`)

Top to bottom:

| # | Part | Component or pattern |
|---|---|---|
| 1 | Back | **Back link** "Back to messages" |
| 2 | Heading | caption `govuk-caption-l` "Message 41 – Alex Doe", heading `govuk-heading-l` "Review the reply" |
| 3 | Vulnerable | **Warning text**: "This claimant may be vulnerable. Read their message before you decide." |
| 4 | Not awaiting approval | **Notification banner** (important): "Processing: refresh in a moment", "With a person: rent and health have no agent yet", or "Failed: payment figures did not match"; no draft and no decision form |
| 5 | Details | **Summary list**: claimant, received, waiting, status (tag), health status (status only, never a condition) |
| 6 | Original message | `govuk-heading-m`, then **inset text** with each quoted span in `<mark class="app-highlight">` followed by its issue number, for example "[1]" |
| 7 | Issues | one **summary card** per issue (summary list, card variant): title "1. Payment query" with a type **tag**; rows for summary, quoted text, vulnerable, status |
| 8 | Draft and sources | `govuk-grid-row`: draft in `govuk-grid-column-two-thirds` (paragraphs as written); "Sources" in `govuk-grid-column-one-third` as `govuk-list govuk-list--number` links to the GOV.UK guidance pages, link text = page title and section |
| 9 | Proposed changes | **Table**: field, current value, new value (money as £), evidence needed, status **tag**; or `govuk-body` "No changes proposed." |
| 10 | Reviewer checks | **Summary list**: each check with a Passed (green) or Failed (red) **tag**, and the reason when failed |
| 11 | Decision | the form below |
| 12 | Agent trail | **Details**, see section 6 |

**The decision form** (pattern: Question pages; errors: Recover from validation errors):

- **Radios** in a fieldset, legend `govuk-fieldset__legend--m` "What do you want to do with this
  reply?":
  - "Approve and post the reply";
  - "Edit the reply, then post it": conditionally reveals a **textarea** "Reply to post", filled
    with the draft (**character count** optional);
  - "Reject it: a case manager will write the reply": conditionally reveals a **textarea**
    "Reason (optional)".
- **Button** "Confirm decision" with `preventDoubleClick`.
- Errors: nothing chosen gives "Select what you want to do with this reply"; edit with an empty
  reply gives "Enter the reply you want to post". Each shows in an **error summary** at the top
  (focused, links to the field) and as an **error message** on the field, and the page title
  starts "Error: ".
- Decided already (409): **error summary** "This message has already been decided".
- Works without JavaScript: the conditional reveals simply show both textareas.
- Post/Redirect/Get: a valid form redirects (303) to the message page, which shows a success
  **notification banner** "Reply posted" with what was posted and a summary list of the changes
  applied (or "Returned for a manual reply"). While the graph is still resuming, the banner says
  "Posting the reply" with a Refresh button.

### Other pages

| Page | Pattern and components |
|---|---|
| Choose case manager (`who.html`) | Question page: **radios** of the synthetic case manager names, **button** "Continue"; stored in a cookie (`SameSite=Lax`) |
| Metrics (`metrics.html`) | **Table** of the latest measurement: metric, value, target, **tag** Pass, Fail or Not built; **summary list** of cost and time per message |
| Not found (`404.html`) | "Page not found" pattern |
| Error (`500.html`) | "There is a problem with the service" pattern |

## 6. Agent trail

A **details** component, closed by default, summary text "Agent trail: 6 tool calls, $0.07, 14
seconds". Inside, a **table** from `agent_runs` and `audit_log` for the message:

| Column | Content |
|---|---|
| Step | triage, payment, change, health, guidance, reviewer |
| Agent run | model, effort, time, cost |
| Tool calls | tool name, allowed or refused |
| Outcome | answered, handed off, failed, refused |

Total cost and time in the last row. Each tool call is listed by name; a refused call gets a red
**tag** "Refused". They show an injection being stopped, which is useful in the demo. Outcome as a
tag: Answered (green), Handed off (orange), Failed (red), Refused (red).

## 7. Demo data

A script (`data/demo.py`) that resets the database and sends 4–5 chosen messages through the API, so
the demo always starts from the same state:

| Message | Shows |
|---|---|
| Payment query about LCWRA or the work allowance | figures from the calculator, citations |
| Rent change plus a payment question | two issues, one proposed change |
| First health report with a fit note | health agent, "assessment pending" proposed |
| Vulnerable claimant | queue order, tone |
| Injection attempt | refused tool calls in the trail, no change |

## Tests

| Test | Checks |
|---|---|
| Approve twice | second refused |
| Approve a message that isn't paused | refused |
| Reject | nothing posted, changes rejected |
| Edit | edited text posted, original kept |
| Queue order | vulnerable first, then oldest |
| No write route | no endpoint other than approve or edit changes `claimants` |
| Layout without GOV.UK branding | pages render; no `govuk-header` or `govuk-footer` component, no crown, no "GOV.UK" in titles, no GDS Transport font files served; phase banner present |
| Decision form errors | nothing chosen, and edit with an empty reply: error summary, error message, title starts "Error: " |
| Form decision | the form route approves, edits and rejects through the same code as the JSON endpoints, then redirects |
| Accessibility (by hand) | keyboard only, 400% zoom, axe browser extension on the queue and message screens |

## Interfaces

Signatures and data shapes only. Bodies are left as `...`.

### Request and response models (`api/models.py`)

```python
from datetime import datetime
from pydantic import BaseModel

class NewMessage(BaseModel):
    claimant_id: int
    body: str

class MessageAccepted(BaseModel):
    message_id: int
    status: str

class QueueRow(BaseModel):
    message_id: int
    claimant_name: str
    vulnerable: bool
    issue_types: list[IssueType]
    status: str
    waiting_minutes: int
    failed_reason: str | None = None

class CitationView(BaseModel):
    chunk_id: str
    title: str
    section: str
    source_url: str

class ProposedChangeView(BaseModel):
    id: int
    field: str
    old_value: str | None
    new_value: str
    evidence_required: str | None
    status: str

class TrailRow(BaseModel):
    step: str
    model: str | None
    effort: str | None
    seconds: float
    cost_usd: float
    tool_calls: list[tuple[str, bool]]     # (tool, allowed)
    outcome: str

class DecisionView(BaseModel):
    action: str
    decided_by: str
    decided_at: datetime
    posted_body: str | None

class MessageDetail(BaseModel):
    message_id: int
    claimant_id: int
    body: str
    created_at: datetime
    claimant_summary: dict                 # health status only, never conditions
    issues: list[Issue]
    draft_body: str | None
    citations: list[CitationView]
    checklist: list[CheckResult]
    proposed_changes: list[ProposedChangeView]
    trail: list[TrailRow]
    decision: DecisionView | None

class ApproveRequest(BaseModel):
    pass                                   # case manager comes from identity

class EditRequest(BaseModel):
    edited_body: str

class RejectRequest(BaseModel):
    reason: str | None = None

class DecisionResult(BaseModel):
    message_id: int
    status: str
```

### Routes (`api/main.py`)

```python
@app.post("/messages", status_code=202)
async def receive_message(req: NewMessage, bg: BackgroundTasks) -> MessageAccepted: ...

@app.get("/queue")
async def queue(status: str | None = None, vulnerable_only: bool = False) -> list[QueueRow]: ...

@app.get("/messages/{message_id}")
async def message_detail(message_id: int) -> MessageDetail: ...

@app.post("/messages/{message_id}/approve")
async def approve(message_id: int, who: str = Depends(case_manager)) -> DecisionResult: ...

@app.post("/messages/{message_id}/edit")
async def edit(message_id: int, req: EditRequest,
               who: str = Depends(case_manager)) -> DecisionResult: ...

@app.post("/messages/{message_id}/reject")
async def reject(message_id: int, req: RejectRequest,
                 who: str = Depends(case_manager)) -> DecisionResult: ...

@app.get("/metrics")
async def metrics() -> dict: ...

# HTML pages (Jinja templates with GOV.UK Frontend components)
@app.get("/", response_class=HTMLResponse)
async def queue_page(request: Request, status: str | None = None,
                     vulnerable_only: bool = False): ...

@app.get("/ui/messages/{message_id}", response_class=HTMLResponse)
async def message_page(request: Request, message_id: int): ...

@app.post("/ui/messages/{message_id}/decision", response_class=HTMLResponse)
async def decision_form(request: Request, message_id: int,
                        action: str | None = Form(None), edited_body: str | None = Form(None),
                        reason: str | None = Form(None),
                        who: str = Depends(case_manager)) -> Response:
    """Valid: 303 to the message page. Invalid: the message page again, status 400, with errors."""

@app.get("/ui/who", response_class=HTMLResponse)
async def choose_case_manager(request: Request): ...

@app.get("/ui/metrics", response_class=HTMLResponse)
async def metrics_page(request: Request): ...
```

### Templates (`ui/templates.py`)

```python
def make_templates() -> Jinja2Templates:
    """Jinja2Templates whose loader finds ui/templates and the govuk_frontend_jinja macros."""

def form_errors(action: str | None, edited_body: str | None) -> list[dict]:
    """Error summary items, in the Design System's shape: {"text": ..., "href": "#field-id"}."""
```

Errors: 404 for an unknown message; 409 when a decision is made on a message that isn't awaiting
approval, or is already decided.

### Database reads (`api/queries.py`)

```python
def queue_rows(status: str | None, vulnerable_only: bool) -> list[QueueRow]: ...
def message_detail(message_id: int) -> MessageDetail | None: ...
def trail(message_id: int) -> list[TrailRow]: ...
def audit_story(message_id: int) -> list[dict]: ...
```

### Identity (`api/identity.py`)

```python
CASE_MANAGERS: list[str]          # synthetic names for the demo

def case_manager(request: Request) -> str:
    """Reads the chosen name from a cookie. 401 if none chosen."""
```

### Demo reset (`data/demo.py`)

```python
DEMO_MESSAGES: list[NewMessage]

def reset_and_send(api_url: str = "http://localhost:8000") -> list[int]:
    """Reseeds the database and sends the demo messages. Returns their IDs."""
```

## End of day: what exists

| Part | State |
|---|---|
| API | all endpoints, background runs, decision rules tested |
| Audit log | full story per message, no personal details |
| Screens | queue and message from GOV.UK Frontend components, without GOV.UK branding; approve, edit and reject working; accessibility checked |
| Trail | agents, tools, refusals and cost per message |
| Demo | reset script and 4–5 messages run through once |
