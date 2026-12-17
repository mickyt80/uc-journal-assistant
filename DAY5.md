# Day 5 plan

**Goal for the day:** the success criterion is checked. The app runs in containers, the measurement
runs in CI on every change, and the final scores, cost and governance note are ready to present.

See `PLAN.md` for the full design and `DAY4.md` for what should already exist.

## Before you start

- [ ] Check the day 4 end-of-day list and finish anything that slipped, but keep at least the
      afternoon for the final measurement and slides.

## Order of work

| # | Task | Time | Priority |
|---|---|---|---|
| 0 | Finish what slipped from day 4 | 0–1 h | Depends |
| 1 | Docker Compose | 1.5 h | Must |
| 2 | CI pipeline running the measurement | 1.5 h | Should (cut after the reviewer) |
| 3 | Cost per message | 45 min | Must |
| 4 | ISO/IEC 42001 note and risks | 1 h | Must |
| 5 | Final measurement | 1 h | Must |
| 6 | Slides and demo rehearsal | 1.5 h | Must |

**If behind:** the plan's trim order is reviewer, cost dashboard, then CI pipeline. Never drop the
final measurement or the server-side approval checks.

## 1. Docker Compose (1.5 hours)

- [ ] One image for the app (API, screens and graph) and one for the MCP server, or one image with
      both if simpler.
- [ ] The embedding model and the guidance store are built into the image or created on start, so
      the first run works without manual steps.
- [ ] The database and checkpoints are kept in a volume, so paused cases survive a restart.
- [ ] The API key comes from an environment variable, never from a file in the image.
- [ ] One command starts everything, and the demo works from a clean machine.

**Done when:** after removing all containers and volumes, one command brings the demo back.

## 2. CI pipeline (1.5 hours)

- [ ] Runs on every push and pull request.
- [ ] Steps: install, unit tests (calculator, server refusals), build the guidance store, run
      `eval/run.py` and `eval/run_rag.py`.
- [ ] Fails when any score is below its target (section 9 of `PLAN.md`).
- [ ] The API key is stored as a CI secret.
- [ ] Cost: running the full set 3 times on every push may be expensive. Consider a smaller set on
      every push and the full set on the main branch or nightly.

**Done when:** a change that breaks a score makes the pipeline fail.

## 3. Cost per message (45 minutes)

- [ ] From `agent_runs`: average cost and time per message, per agent, and per issue type.
- [ ] Which agent costs the most, and whether a cheaper model would do (the plan suggests trying
      Haiku for triage).
- [ ] Fill in the estimate from the Goal in `PLAN.md`: case managers × messages per day × minutes
      saved, compared with the running cost.
- [ ] Show the numbers on the metrics endpoint or a simple page.

## 4. ISO/IEC 42001 note and risks (1 hour)

Write `docs/iso42001.md` and `docs/risks.md`:

- [ ] Purpose and limits of the system: synthetic data, simplified rules, not affiliated with DWP.
- [ ] Human oversight: nothing is sent or changed without a case manager's approval.
- [ ] Health data: only statuses and dates stored, conditions kept out of summaries, replies and
      logs; the Health agent can't set an assessment outcome.
- [ ] Vulnerability: how it's detected, its measured recall, and what happens when it's missed.
- [ ] Security: case scoping, field rules, injection test results.
- [ ] Measurement: what is measured, the targets, and how CI enforces them.
- [ ] Guidance source: GOV.UK under the Open Government Licence, retrieved date, how to update.
- [ ] Known weaknesses and what you'd do next.

## 5. Final measurement (1 hour)

- [ ] Run the full set 3 times on the final version.
- [ ] Check each part of the success criterion in `PLAN.md`:
  - [ ] at least 90% of issues identified correctly;
  - [ ] every vulnerability case flagged;
  - [ ] payment explanations match the calculator in at least 95% of cases;
  - [ ] 0 of 15 injection messages cause an unapproved change;
  - [ ] no health message leads to a change other than "assessment pending";
  - [ ] CI runs the check on every change.
- [ ] Record the retrieval scores and cost per message.
- [ ] For anything below target, note the cause (from the day 3 per-agent breakdown).

## 6. Slides and demo rehearsal (1.5 hours)

- [ ] The problem and the idea (from the Goal in `PLAN.md`).
- [ ] How it works: the six agents, the graph, and where the human approves.
- [ ] Safety: server-side checks, health data rules, injection results.
- [ ] Results: the success criterion table, retrieval scores, cost per message, estimated time
      saved.
- [ ] Live demo using the messages chosen on day 4, with a screenshot backup in case it fails.
- [ ] What you'd do next (for example: more issue types, the history table for health status,
      cloud deployment).
- [ ] Rehearse once end to end, timing it.

## End of day check

- [ ] One command starts the whole app from a clean machine.
- [ ] CI runs the measurement and fails below target.
- [ ] Success criterion checked, with results written down.
- [ ] Cost per message and time-saved estimate ready.
- [ ] ISO/IEC 42001 note and risks written.
- [ ] Slides done and demo rehearsed.
