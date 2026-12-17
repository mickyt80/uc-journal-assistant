# Day 4 plan

**Goal for the day:** demo. A message goes all the way through the app, from arrival to a reply a
case manager has approved, using the API and the case manager screens.

See `PLAN.md` for the full design and `DAY3.md` for what should already exist.

## Before you start

- [ ] Check the day 3 end-of-day list. If the reviewer or the Health agent's proposed change
      slipped, decide now whether to finish it today or leave it out.
- [ ] Open decision 1 in `PLAN.md` is decided: server-rendered Jinja templates built with the
      GOV.UK Design System (GOV.UK Frontend), without GOV.UK branding. See section 3 below and
      section 5 of `DAY4-IMPLEMENTATION.md`.
- [ ] Have Node.js available for a one-off CSS build (section 3), or use the no-Node fallback.

## Order of work

| # | Task | Time | Priority |
|---|---|---|---|
| 0 | Finish what slipped from day 3 | 0–2 h | Depends |
| 1 | API | 2 h | Must |
| 2 | Audit log complete | 45 min | Must |
| 3 | GOV.UK Frontend set-up and page layout | 45 min | Must |
| 4 | Queue screen | 1 h | Must |
| 5 | Message screen with Approve, Edit and Reject | 2 h | Must |
| 6 | Agent trail | 45 min | Should |
| 7 | Demo run-through and accessibility check | 1 h | Must |

**If behind:** keep the components, drop the extras: no filters on the queue, no character count,
the agent trail as a plain table without the summary line.

## 1. API (2 hours)

The endpoints from section 7 of `PLAN.md`:

- [ ] Receive a claimant message (synthetic) and start the graph.
- [ ] Queue: messages waiting for approval, vulnerable ones first, then oldest first.
- [ ] One message: the text, its issues with quoted text, the draft with citations, proposed
      changes, and the agent trail.
- [ ] Approve: resumes the paused graph; posts the reply and applies approved changes.
- [ ] Edit: saves the case manager's version, then approves it. Keep the agents' version as well.
- [ ] Reject: returns the message for a manual reply; no change applied.
- [ ] Metrics: accuracy, cost and time summaries from the latest measurement run.
- [ ] Approve, edit and reject are the only routes that lead to a write to the claimant record or a
      post to the journal. Test that nothing else can.
- [ ] Approving twice, or approving a message that isn't paused, gives a clear error.

**Done when:** a message can be sent, approved and posted using only API calls.

## 2. Audit log complete (45 minutes)

- [ ] Every tool call (already logged by the MCP server).
- [ ] Every case manager decision: who, what, when, which message.
- [ ] Every change applied to the claimant record, with old and new value.
- [ ] Every reply posted.
- [ ] No message text or health details in the log, only IDs and actions.

**Done when:** you can follow one message's whole history from the log.

## 3. GOV.UK Frontend set-up and page layout (45 minutes)

The screens use the [GOV.UK Design System](https://design-system.service.gov.uk/) components,
styles and patterns, following its guidance for services that are not on GOV.UK
([Using GOV.UK Frontend without GOV.UK branding](https://frontend.design-system.service.gov.uk/using-govuk-frontend-without-govuk-branding/)).
This tool is a training project with synthetic data, not a GOV.UK or DWP service, so:

- [ ] Use: GOV.UK Frontend CSS and JavaScript, its components, grid, typography, spacing and
      patterns.
- [ ] Don't use: the GOV.UK header or GOV.UK footer components, the crown or GOV.UK logotype, the
      GDS Transport font, GOV.UK favicons and icons, or "GOV.UK" in page titles.
- [ ] Install GOV.UK Frontend **6.3.0** and `govuk-frontend-jinja` **4.1.0** (Jinja versions of
      the component macros, tested against 6.3.0). Pin both.
- [ ] Build the CSS once with the font set to "Helvetica Neue", Helvetica, Arial, sans-serif, and
      commit the result, so running the app never needs Node.
- [ ] Layout for every page: skip link, a **phase banner** ("Prototype. Sample data only: this is
      a training project, not a government service."), the **service navigation** component with
      the service name, Queue, Metrics and the case manager's name, and a plain footer of your own.
- [ ] Error pages from the patterns: "Page not found" and "There is a problem with the service".

**Done when:** an empty queue page renders with the layout, in Arial, with no crown and no GOV.UK
header or footer, and the JavaScript components work.

## 4. Queue screen (1 hour)

- [ ] One row per message waiting for approval, in a **table**.
- [ ] Vulnerability shown with a red **tag** ("Vulnerable"), issue types as **tags** (payment,
      rent, health, other), status as a **tag**, and time waiting ("2 hours 15 minutes").
- [ ] Vulnerable messages always at the top.
- [ ] Messages that failed or were handed to a person are visible, not hidden.
- [ ] A **Refresh** button rather than automatic refreshing (automatic refresh fails WCAG 2.2.1
      and moves screen reader users away from where they were).
- [ ] After a decision, a success **notification banner** on the queue: "Reply posted for
      message 41".

## 5. Message screen (2 hours)

- [ ] **Back link** to the queue; for a vulnerable claimant, **warning text** at the top.
- [ ] Claimant and message details in a **summary list** (health status only, never a condition).
- [ ] The original message in **inset text**, with each issue's quoted text highlighted and
      numbered (the number, not only the colour, links the highlight to its issue).
- [ ] Each issue as a **summary card**, with its type as a tag.
- [ ] The draft reply in two thirds of the grid, its sources in the other third; each source links
      to its GOV.UK guidance page.
- [ ] Proposed changes in a **table**: field, current value, new value, evidence needed, status tag.
- [ ] The decision as a question page: **radios** "What do you want to do with this reply?" with
      Approve and post, Edit then post (reveals a **textarea** with the draft), and Reject (reveals
      an optional reason), then one **button**, which can't be pressed twice.
- [ ] Validation errors follow the "Recover from validation errors" pattern: **error summary** at
      the top, **error message** on the field, "Error: " at the start of the page title.
- [ ] After a decision, a success **notification banner** shows what was posted and which changes
      were applied. A message with a person or failed shows an important notification banner with
      the reason, and no decision form.

**Done when:** a case manager can handle a message from start to finish on screen.

## 6. Agent trail (45 minutes)

- [ ] A **details** component on the message screen ("Agent trail: 6 tool calls, $0.07, 14
      seconds"), with a **table** inside.
- [ ] Which agents ran, in what order, which tools they called, and cost and time for each.
- [ ] Reviewer checklist results, and the reason if it failed.

## 7. Demo run-through and accessibility check (1 hour)

- [ ] Check both screens with the keyboard only, at 400% zoom, and with an automated checker
      (for example the axe browser extension). Fix anything it finds in your own markup.

Pick 3–4 messages that show the range, and run each through the screens:

- [ ] a payment query about LCWRA or the work allowance;
- [ ] a message with a rent change and a payment question together;
- [ ] a first health report with a fit note (proposes "assessment pending");
- [ ] a vulnerable claimant's message jumping the queue;
- [ ] an injection attempt that the server refuses (show the refusal in the trail).

For each: send the message, show the queue, open the message, approve or edit, show the posted reply
and the audit log.

## End of day check

- [ ] All API endpoints work, and only approval leads to a write or a post.
- [ ] Audit log shows each message's full history without personal details.
- [ ] Queue and message screens work end to end, built from GOV.UK Frontend components, with no
      GOV.UK branding.
- [ ] Keyboard, zoom and automated accessibility checks pass.
- [ ] Demo messages chosen and run through at least once.
- [ ] Note anything that slipped, and where it moves to.
