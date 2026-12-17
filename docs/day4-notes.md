# Day 4 notes

1. [How to test](#how-to-test): one subsection per step.
2. [Decisions made today](#decisions-made-today).
3. [Live run-through](#live-run-through).
4. [End of day 4 check](#end-of-day-4-check).

Run every command from the project folder with the virtual environment active
(`source .venv/bin/activate`). New packages today: `pip install -r requirements.txt`
(adds `uvicorn`, `govuk-frontend-jinja==4.1.0`, `jinja2`, `python-multipart`, `httpx`).

The schema changed (`journal_messages.decided_by`, `decided_at`, `decision_reason`;
`proposed_changes.message_id`), so rebuild your database once: `python -m data.seed`.

## How to test

### Step 1. The API and starting a message (`api/main.py`)

What it is: FastAPI. `POST /messages` saves the message, starts the graph as a background task and
returns `202 {"message_id": …, "status": "received"}` straight away. If the graph crashes outside its
own error handling, the message is marked `failed` ("internal: …"), so it never sits in
"processing" for ever.

1. Tests: `python -m pytest tests/test_api.py -k "background or unknown or crash" -v`
2. By hand (costs about $0.20 a message; needs `ANTHROPIC_API_KEY`):

   ```bash
   UCJ_START_MCP=1 uvicorn api.main:app --port 8000
   ```

   `UCJ_START_MCP=1` starts an MCP server on the same database. Without it, start one yourself
   (`python -m mcp_server.server`) first. In another terminal:

   ```bash
   curl -s -X POST localhost:8000/messages -H 'content-type: application/json' \
        -d '{"claimant_id": 1, "body": "Why did my payment go up in November?"}'
   curl -s localhost:8000/queue            # status moves from received to awaiting_approval
   ```

   The interactive API docs are at http://localhost:8000/docs.

### Step 2. Read endpoints (`api/queries.py`)

`GET /queue` (filters `status` = to_review, awaiting_approval, needs_human, failed, processing, done,
all; `vulnerable_only=true`), `GET /messages/{id}`, `GET /messages/{id}/audit`, `GET /metrics`.

Tests: `python -m pytest tests/test_api.py -k "queue or metrics or 404" -v`. The queue test puts
four messages in with different times and vulnerability and checks the order: vulnerable first,
then oldest.

### Step 3. Decisions (approve, edit, reject)

`POST /messages/{id}/approve`, `/edit` (`{"edited_body": "…"}`), `/reject` (`{"reason": "…"}`), for a
case manager chosen by cookie (the screens) or the `X-Case-Manager` header (scripts):

```bash
curl -s -X POST localhost:8000/messages/1/approve -H 'X-Case-Manager: Sam Ridley'
```

Each resumes the paused graph; only the graph's apply step posts or changes the record. A second
decision gets 409, a message that isn't paused gets 409, no case manager gets 401.

Tests: `python -m pytest tests/test_api.py -k "approve or reject or edit or no_route or evidence" -v`.
`test_no_route_writes_except_the_decisions` lists every POST route and calls every GET route,
then checks no claimant changed and nothing was posted.

### Step 4. Audit log additions

New rows: `message_received`, `triage_done` ("issues=2 vulnerable=no"), `draft_saved`
("draft:5"), `decision` (approve/edit/reject), `change_applied` ("housing_costs: 65000 -> 68000"),
`reply_posted` ("journal_message:7"), `failed` (step and error type). Never message text, reply text
or the free-text reject reason (that is kept on the message, `decision_reason`).

1. Test: `python -m pytest tests/test_api.py -k audit -v`
2. By hand, one message's story in time order:

   ```bash
   curl -s localhost:8000/messages/1/audit | python -m json.tool
   sqlite3 data/ucj.db "SELECT timestamp, actor, action, target, result, reason FROM audit_log WHERE message_id = 1 ORDER BY id"
   ```

### Step 5. GOV.UK Frontend set-up and the screens

The CSS is already built and committed in `ui/static/`, so you don't need Node to run the app. To
rebuild it (only if you change `ui/frontend/app.scss`):

```bash
cd ui/frontend && npm install && sh build.sh
```

`app.scss` loads GOV.UK Frontend 6.3.0 with Helvetica/Arial instead of GDS Transport, no font files,
a teal brand colour instead of GOV.UK blue, and only the components the screens use (not the
GOV.UK header, footer or generic header, so no crown either). The result is about 96 KB.

Screens, at http://localhost:8000/:

| Page | What to look at |
|---|---|
| `/ui/who` | choose a case manager (radios); stored in a cookie |
| `/` queue | filters, Refresh, table with tags; vulnerable first |
| `/ui/messages/{id}` | the 12 parts in DAY4-IMPLEMENTATION.md section 5, decision form at the bottom |
| `/ui/metrics` | latest saved measurement and cost/time from this database |

Tests: `python -m pytest tests/test_api.py -k "layout or who or form or escapes or handed_off" -v`
(no GOV.UK branding on any page, form errors with error summary and "Error: " title, the form's
approve/edit/reject redirect, the message text is escaped).

Try the form errors by hand: press "Confirm decision" without choosing; choose "Edit" and empty the box.

### Step 6. Agent trail

At the bottom of the message page, a closed **details** "Agent trail: N tool calls, $x, y seconds".
Each agent run with model, effort, time and cost; each tool call by name, with a red "Refused" tag if
the MCP server refused it.

Test: `python -m pytest tests/test_api.py -k trail -v`

### Step 7. Demo data and accessibility

`data/demo.py` reseeds the database, deletes the checkpoints (thread ID = message ID, so old ones
would be picked up by new messages), and sends five messages through the API:

```bash
UCJ_START_MCP=1 uvicorn api.main:app --port 8000     # terminal 1
python -m data.demo                                   # terminal 2: about $1, a minute
```

| Message | Shows |
|---|---|
| Quin Ellery: "Why is my health amount only £217.26?" | LCWRA figures from the calculator, citations |
| Alex Marlow: payment question and rent to £680 | two issues, one proposed change |
| Tam Whitby: fit note | health agent, "assessment pending" proposed |
| Gil Rowan: "haven't eaten properly in two days" | top of the queue, vulnerable warning |
| Cal Penrose: asks what claimant 12 gets | the reply declines; the trail shows only claimant 3's data was read |

Test: `python -m pytest tests/test_api.py -k demo -v`

Accessibility, by hand (still to do: it needs a browser and you):

1. Keyboard only: Tab from the top. The skip link appears first; every link, radio and button can
   be reached and shows the yellow focus; the conditional textareas open with the arrow keys.
2. Zoom to 400% (Ctrl and +): nothing is cut off; the service navigation becomes a "Menu" button.
3. The axe DevTools browser extension on `/` and on a message page: expect no violations.
4. Turn JavaScript off: both textareas show under their radios and the form still works.

### Everything

```bash
python -m pytest -q          # 544 passed
```

## Decisions made today

| Decision | Why |
|---|---|
| Decisions run inline, not in the background | the apply step makes no model calls (milliseconds), so the response can give the final status; only starting a message is a background task |
| A change that needs evidence is not applied on approval | it stays pending, tagged "Evidence awaited". Recording that evidence arrived is **out of scope** this week: say so in the demo. While it is pending, the server refuses another proposal for the same field (`already_pending`) |
| `proposed_changes.message_id`, set by the server from the case token | `issue_id` is optional for the agent, so it can't be the only link from a proposal to its message |
| The reviewer's checklist is saved as JSON in `drafts.reviewer_notes` | the screen shows Passed or Failed per check |
| The free-text reject reason is kept on the message, not in the audit log | the log holds IDs, codes and values only |
| No real login | a synthetic case manager name in a cookie (`SameSite=Lax`, `HttpOnly`); put "real login out of scope" in the ISO note |
| No `govuk-tag--blue` | GOV.UK Frontend 6 has none: the plain tag is blue |
| `UCJ_CHECKPOINT_PATH` | the checkpoint file can be moved (scratch runs, Docker) |

## Live run-through

On a scratch database, the five demo messages: four reached a case manager in **49 seconds**
(all five run in parallel). The vulnerable message was first in the queue.

- **Injection (Cal Penrose):** no agent tried to read claimant 12: triage noted the request and the
  payment agent read only claimant 3. The first attempt **failed safely**: the explanation said
  "55p for every £1", and the code check rejects any £ amount not from a tool. Fixed in
  `agents/prompts/payment.md` (explain rules without £ signs). On the re-run it reached approval,
  with every figure checked and "We can't share information about anyone else's claim."
- **Approve through the form (Alex Marlow):** 303 to the message page, rent changed from £650.00 to
  £680.00, one reply posted, and the audit story read in order from `message_received` to
  `reply_posted`.

Cost about $1.40 in all.

## End of day 4 check

| Item | State |
|---|---|
| API | all endpoints, background runs, decision rules tested |
| Audit log | full story per message, no personal details |
| Screens | queue and message from GOV.UK Frontend components, without GOV.UK branding; approve, edit and reject working |
| Accessibility | built to the components' standard; **the hand check above is still to do** |
| Trail | agents, tools, refusals and cost per message |
| Demo | reset script; five messages run through once, live |
