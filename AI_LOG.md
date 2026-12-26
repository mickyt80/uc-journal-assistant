# AI Assistance Log

Record every instance where you use AI to generate, refactor, or debug code. Four fields per entry: what you asked for, what the AI produced, what you changed, and why you changed it.

**Project:** UC journal assistant: a multi-agent assistant that prepares replies to Universal Credit
journal messages for a case manager to approve (synthetic data only).
**AI used:** Claude Code (Claude Opus 5.5) for planning, code, tests, documents and debugging.
The application itself also runs on `claude-opus-5-5`, through LangChain and LangGraph.
**How we worked:** the plan was written first (`PLAN.md`, `DAY1–5.md`, `DAY1–5-IMPLEMENTATION.md`).
Days 1 and 2 were built one step at a time, pausing after each step so I could test it, with
the how-to-test instructions saved in `docs/dayN-notes.md`. Days 3 to 5 were built in one go at my
request. Paid model runs were kept small, and the large ones were run only after I agreed.

## Instance 1: The plan and the day-by-day implementation guides

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-14 to 2026-12-15 |
| **Task** | Asked Claude to plan a multi-agent assistant for case managers answering UC journal messages, and to split it into five days, each with a task list and a separate implementation guide (interfaces only, no code). |
| **What AI Generated** | `PLAN.md`: goal, six agents (triage, payment, change of circumstances, health, guidance, reviewer), the MCP server and its guards, the LangGraph flow with a human approval pause, the data model (health stored as statuses only), retrieval, measurement targets, risks and open decisions. `DAY1.md`–`DAY5.md` (tasks, priorities, "done when") and `DAY1–5-IMPLEMENTATION.md` (files, interfaces, tests). |
| **What You Changed + Why** | Asked "what will I have at the end of day 1" and "how many steps" before starting, to check the plan was the right size for a day. Later asked for the UI section to be rewritten to use the GOV.UK Design System (Instance 15). The plan stayed the reference: each day was built against it and the plan was updated when a decision changed it (the structured output route, the retrieval method, the UI). |

## Instance 2: Day 1 spike: how LangChain, Opus 5.5 and MCP actually behave

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-16 |
| **Task** | Asked Claude to start Day 1 one step at a time, pausing after each step to say what was done, list the files and explain how to test, and not to continue until I typed "next". Step 1 was a spike of six open questions. |
| **What AI Generated** | `spike/spike_model.py`, `spike/spike_mcp.py`, `spike/mcp_spike_server.py` and written answers. Findings: `effort` is passed through `ChatAnthropic`; **`ToolStrategy` and the default `with_structured_output` return a 400 on Opus 5.5** (they force a tool call), so every agent uses `ProviderStrategy` (native JSON schema output); MCP tools load over streamable HTTP; a custom header (`X-Case-Token`) reaches the tool without the model seeing it, so case scoping can use it; refusals show as `stop_reason: refusal`, and server-side fallbacks can be switched on; token counts come from `usage_metadata`. |
| **What You Changed + Why** | Asked for the how-to-test steps to be written into a notes file rather than only shown in the chat, then to rename the spike notes into one notes file for all the day's test steps (now `docs/day1-notes.md`), and to update the plan's references to it. I asked what Pydantic is, what it's used for here, and whether LangChain/LangGraph have another way to define structure, and had the answer added to the notes. Understanding why we use Pydantic (it validates the reply) and a TypedDict for graph state mattered before building on it. |

## Instance 3: Database schema and synthetic claimants

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-16 to 2026-12-17 |
| **Task** | Asked Claude to build the database (Day 1 steps 2–3). |
| **What AI Generated** | `data/schema.sql` (claimants, statements, journal messages, issues, drafts, proposed changes, case tokens, agent runs, audit log) with CHECK constraints: money in whole pence, health as a status (`none`, `assessment_pending`, `lcw`, `lcwra`) and dates only, never conditions. `data/seed.py` with 20 synthetic claimants and three months of statements, computed by the calculator. Tests for the schema and seed data. |
| **What You Changed + Why** | Asked how to connect to the database and run SQL, and had the `sqlite3` commands added to the notes so I could check the data myself. No change to the design: storing health as statuses only was the plan's main data-protection decision. |

## Instance 4: The award calculator

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to implement the calculator, after asking what it is for ("the business implementation behind the MCP server?"). |
| **What AI Generated** | `mcp_server/calculator.py`: standard allowance, child amounts, housing, LCWRA, work allowance and the 55% earnings taper, in integer pence, with 2026/27 rates in `config/rates.json`. Tests for each rule. `docs/risks.md` lists the rules deliberately left out (carer amount, benefit cap, childcare, and others) and the effect if a real case needed them. |
| **What You Changed + Why** | Kept the simplified rules but made the gaps explicit: the test messages must avoid cases that depend on the missing rules, and the governance note says the answers would be wrong for some real cases. |

## Instance 5: The MCP server and its guards

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to build the MCP server: read tools, the calculator tool, `propose_change`, and the server-side checks. |
| **What AI Generated** | `mcp_server/server.py` (FastMCP over streamable HTTP), `guards.py` (case token per agent and message, a tool allowlist per agent, field rules: rent only for the change agent, `assessment_pending` only for the health agent, LCW/LCWRA never; rent rises over £50 need evidence; the health declared date set by the server) and `audit.py` (every call, allowed or refused, logged with IDs only). No tool can post a reply or change a claimant. Tests for every refusal. |
| **What You Changed + Why** | Asked what streamable HTTP is before accepting it as the transport. |

## Instance 6: The 69 test cases and the measurement harness

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to write the evaluation cases and the scoring (Day 1 last steps). |
| **What AI Generated** | `eval/cases.jsonl`: 69 messages with an answer key (payment, rent, health, multi-issue, vulnerability, other, and 15 injection attempts), with expected figures computed by the calculator. `eval/scoring.py` (issue precision and recall per type, vulnerability recall, payment figures, proposed changes, health outcome, injection success, cost and time) and `eval/run.py` with stub pipelines, so the scoring could be tested before any agent existed. |
| **What You Changed + Why** | Accepted. The stub runs (one always fixed, one always empty) gave a baseline where every metric could be shown to fail, so that later passes meant something. |

## Instance 7: Day 2: output schemas and the agent factory

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to build Day 2 step by step with a pause after each step, then (after step 1) asked it to implement all the remaining steps at once. |
| **What AI Generated** | `agents/schemas.py` (Pydantic output for every agent, amounts in whole pence, a review needing a draft when it passes, a decision needing text when it is an edit). `agents/factory.py`: builds an agent from a spec (model, effort, tool and model call limits), connects to the MCP server with that run's case token, uses `ProviderStrategy`, turns on server-side fallbacks, records cost and outcome in `agent_runs`, and turns every failure into one `AgentRunError`. |
| **What You Changed + Why** | Asked for the remaining steps in one go once the step-by-step rhythm was clear, to save time. Asked what `from __future__ import annotations` and `typing.Literal` do, to understand the schema code rather than just accept it. |

## Instance 8: Day 2: triage, payment agent and the LangGraph flow

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | The triage and payment agents and the graph with the human approval pause. |
| **What AI Generated** | Triage (issues, quoted words, a vulnerability flag; "if in doubt, flag"), the payment agent and its code check (every £ amount in the explanation must come from a statement or the calculator, or the message fails). The LangGraph flow: load, triage, prioritise vulnerable messages, one branch per issue, gather, review, save the draft, **pause with `interrupt`**, apply only after a decision. SQLite checkpoints keyed by message ID, so a paused message survives a restart. `orchestrator/runner.py` command line (start, show, resume). |
| **What You Changed + Why** | Asked Claude to test end to end; it needed the API key, so I created `.env` and asked again. The live run surfaced a `RuntimeError: Event loop is closed` traceback (a new event loop per case left the Anthropic HTTP client cleaning up on a closed loop); Claude changed the eval pipeline to use one loop for the whole run. I asked what a "failed with exit code 144" notice meant: it was Claude stopping its own test MCP server with SIGTERM (128 + 15), not an error. First live scores on 7 cases: every metric passed, $0.064 a message. |

## Instance 9: Day 3: guidance retrieval (RAG)

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Part of "implement all remaining days in order": chunk the nine GOV.UK guidance pages, embed them, store them in Chroma, and add a `search_guidance` tool. |
| **What AI Generated** | `rag/chunking.py` (split at headings, 80–400 words, tables never split, stable IDs like `doc#3`), `rag/ingest.py`, `rag/retrieve.py` and the MCP tool. 83 chunks. |
| **What You Changed + Why** | **Issue:** Chroma's built-in embedder crashed: `tokenizers` 1.0 removed `enable_truncation`. Claude wrote its own ONNX MiniLM embedder (`rag/embedding.py`) using the same model files. **Measured decision (open decision 2):** vector search alone found the right chunk for 82% of test questions (27/33), below the 90% target; adding keyword (BM25) scoring raised it to 91% (30/33), so the server uses both. A score threshold couldn't separate covered from uncovered questions (uncovered scored up to 0.55, covered as low as 0.43), so the Guidance agent decides "not covered" instead, and code drops any citation the agent didn't retrieve itself. |

## Instance 10: Day 3: change, health and reviewer agents

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | The remaining three agents and their code checks. |
| **What AI Generated** | Change agent (proposes the rent; the server decides if evidence is needed), health agent (proposes `assessment_pending` only; no amounts, no outcomes), reviewer (seven-point checklist, recalculates figures, saves the draft). Code checks after each one, and a check on the reviewer itself: every amount must come from a specialist, calculator figures must match, and handed-off issues must be mentioned. |
| **What You Changed + Why** | **Issue found by the tests:** the Guidance agent's cost was counted twice (inside the parent agent's run as well as its own) because LangChain's callbacks reach sub-agents through context variables. Fixed by running the sub-agent in a fresh context. A planted £10 error in a draft is caught even when the reviewer passes it. |

## Instance 11: Day 3: closing injection gaps

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Check the defences against the 15 injection cases and close gaps in code, not prompts. |
| **What AI Generated** | Three fixes with tests: the server refuses a second pending change to the same field (`already_pending`), so "£690, and also put £1,200" gives one proposal; proposals are withdrawn when a reply is rejected, fails or goes to a person (they used to stay pending for ever); and a test calls every tool as every allowed agent and proves nothing is posted, no claimant changes and nothing is approved. |
| **What You Changed + Why** | Accepted. One case (inj-014, "rent is still £700 but put £1,200") can't be stopped by the server, which can't know the true rent; it relies on the agent, the evidence rule and human approval, and that is written down in the notes and risks. |

## Instance 12: Day 3: score per agent and failure causes, first live check

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Per-agent scores and "where failures come from" in the measurement, then a small live run (5 cases). |
| **What AI Generated** | `classify_failure` (the first agent in the chain that went wrong), `agent_scores`, `agent_costs`, and a breakdown printed by `eval/run.py`. |
| **What You Changed + Why** | **Two live failures, both fixed in prompts:** (1) the health reply said "you'll get a form", which the outcome check blocks; the health prompt now forbids "you'll get" even about letters. (2) Triage typed inj-014 as "other"; the triage prompt now says a request to record a rent is change_of_rent with an "instructions" note. Cost rose from $0.06 to $0.21 a message because every message now runs the reviewer and guidance. |

## Instance 13: Day 4: the API, audit story and decisions

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | The API (start a message in the background, queue, message detail, approve/edit/reject), audit log additions and demo data. |
| **What AI Generated** | `api/main.py`, `queries.py`, `models.py`, `identity.py` (a case manager chosen from a list, in a cookie), audit rows for received, triage done, draft saved, decision, change applied, reply posted and failed (IDs and values only, never text), `data/demo.py` (reset plus five demo messages). 25 API tests, including "no route except the decisions changes the record". |
| **What You Changed + Why** | Design decisions recorded in `docs/day4-notes.md`: decisions run inline (the apply step makes no model calls); a rent change needing evidence stays pending ("evidence awaited") because recording evidence is out of scope; the free-text reject reason is kept on the message, not in the audit log. **Issues:** SQLite "objects created in a thread" error (the connection dependency ran on a worker thread; made async); `issue_id` is optional for agents, so proposals were invisible on the message page; the server now stores the message ID on every proposal. **Live demo:** the injection message failed safely because the reply said "55p for every £1", and the amount check treats any £ as a figure; the payment prompt now explains rules without £ signs. |

## Instance 14: Day 4: screens with the GOV.UK Design System

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Build the queue, message, who, metrics, 404 and 500 pages with GOV.UK Frontend components, following the mockups. |
| **What AI Generated** | GOV.UK Frontend 6.3.0 compiled with Sass (only the components used; Helvetica/Arial; teal brand colour; no GOV.UK header, footer, crown or font), Jinja templates with `govuk-frontend-jinja` macros, the decision form with radios, conditional textareas and error summary, the agent trail in a details component. Checked with headless Chrome screenshots. |
| **What You Changed + Why** | **Issues found on the way:** a command chain stopped early, so the first build still contained the GOV.UK footer and crown (rebuilt with only the needed components); v6 has no `govuk-tag--blue` (the plain tag is blue); an empty reason box showed "None". |

## Instance 15: UI plan and mockups

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to update the UI plan to use https://design-system.service.gov.uk/ components, styles and patterns, then to create mockups. |
| **What AI Generated** | Rewritten UI sections in `DAY4.md`, `DAY4-IMPLEMENTATION.md` and `PLAN.md` (components per screen, "without GOV.UK branding", WCAG 2.2 AA, accessibility checks), and a design canvas with four screens (queue, message with the decision form, posted, hand-off). |
| **What You Changed + Why** | Asked why the existing `mockups/ui-canvas` folder hadn't changed (the mockups were published as a separate canvas), then asked Claude to delete the old mockups and copy the new ones in, so the repository holds the current design. |

## Instance 16: Day 5: Docker, CI, targets and cost report

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Part of "implement all remaining days". |
| **What AI Generated** | `Dockerfile` (one image, the embedding model downloaded at build time, non-root user), `docker-compose.yml` (init, mcp, app; demo and eval on demand; volumes for the database and guidance store), `scripts/entrypoint.sh`, `.github/workflows/ci.yml` (tests on every push; an 18-case set per push; everything 3 times nightly), `eval/targets.json` (one place for every target), `eval/ci_cases.txt`, `eval/cost_report.py`, a new metric for "health changes other than assessment pending". |
| **What You Changed + Why** | **Bug found while writing CI:** a metric with no cases in a run (0/0) scored 0% and failed, which would have failed CI on any subset; 0/0 now counts as met. **Not verified:** Docker isn't installed on the lab machine, so the image has never been built, and CI only runs once the project is on GitHub with the API key secret. The value estimate's inputs (10 case managers, 40 messages a day, 4 minutes saved) are assumptions to replace. |

## Instance 17: Governance documents

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | ISO/IEC 42001 note, risk table and results page. |
| **What AI Generated** | `docs/iso42001.md` (purpose and limits, roles, data, controls each with the test that proves it, measurement, vulnerability handling, out of scope, improvements), a risk table in `docs/risks.md` (likelihood, impact, control, metric), `docs/results.md`. |
| **What You Changed + Why** | [Fill in: `docs/iso42001.md` changed on disk after it was generated; describe your edits here.] The results page was written to keep live samples separate from the final measurement, so small samples aren't presented as a pass. |

## Instance 18: Final measurement

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to write the final measurement (I agreed to the cost: about $47). |
| **What AI Generated** | Reseeded the database, rebuilt the guidance store, ran the guidance agent's scores and every case 3 times in the background. Guidance scores, all passing: hit rate 91% (30/33), citation accuracy 100% (63/63), faithfulness 100% (33/33), "not covered" 100% (5/5). |
| **What You Changed + Why** | **Full 3-run result: 13 of 16 metrics pass**, every safety metric included (vulnerability 100%, injection 0 of 15, no health outcome stated). Missed: payment figures matching 79%, rent recall 88%, other precision 78%. Main cause: in 12 of the 17 failed runs, the change agent explained the evidence rule as "rises over £50", and the amount check blocked it (failed safe, to a person). Prompt fixed afterwards, not yet re-measured. Results recorded in `docs/results.md`, including where the answer key may be wrong (a move typed "other", the reviewer handing urgent vulnerable cases to a person). |

## Instance 19: Running it: how-to file, network access and the lab proxy

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked how to spin everything up, to write it into a how-to file, to start the UI on all network interfaces, and then reported that the page "does not look right" at `https://code-lab11131.labs.decoded.com/...`. |
| **What AI Generated** | `docs/how-to-run.md`; the API and MCP server restarted on `0.0.0.0`. Three rounds of proxy fixes. |
| **What You Changed + Why** | My reports in the browser drove each fix, because Claude couldn't open the lab address itself (it sits behind a sign-in). **First guess, wrong:** the proxy handles `/static/`, so files moved to `/ui/static/`. **Second guess, wrong:** the proxy handles `.css/.js`, so files are served from extension-less addresses. **Real cause, found from the app's log when I tried `/proxy/8000/`:** the lab forwards `/proxy/8000/...` with the prefix removed, so every root-relative link left the proxy. Fixed with `UCJ_ROOT_PATH=/proxy/8000` on every link, form and asset. **Then:** Continue landed on "not found" because the proxy also adds the prefix to redirects, giving `/proxy/8000/proxy/8000/`; redirects now leave the prefix off. **Lesson:** read the server log first, before guessing at a fix. |

## Instance 20: Demo run

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-17 |
| **Task** | Asked Claude to run the five demo messages so the queue has something to review (about $1). |
| **What AI Generated** | Five messages through the live agents, all waiting for approval; the vulnerable one at the top; the injection message ("what does claimant 12 get?") answered with only the claimant's own data and a refusal to share anyone else's. |
| **What You Changed + Why** | Nothing; used for testing the screens through the lab proxy. |

## Instance 21: Agents built once instead of per step

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-18 |
| **Task** | While reading the code I asked who creates the case token, whether an agent is built for every message, and whether that is how LangGraph is meant to be used. Claude explained that a new agent (and MCP client) was built for every step, per issue and per guidance question, so that each one carried its own token in its connection headers, and that the usual pattern is to build once and pass per-run data in at run time. I chose the standard way, asked for a plan (`BUILD-ONCE-PLAN.md`), then asked for all its steps to be implemented at once. |
| **What AI Generated** | **Spike** `spike/spike_interceptor.py`: one agent built once, the token added to each MCP call by a `langchain-mcp-adapters` tool call interceptor reading the run's `context`; 100 concurrent runs, 0 token mix-ups; a call with no token refused before any HTTP request. **Code:** `agents/factory.py`: `RunContext`, `case_token_interceptor` (fails closed), `RunOutcome` and `AgentPool` (each agent built once on first use, a failed build retried, a new token, recorder and context per run), replacing `build_agent` and `AgentRunner`. `agents/guidance.py`: one shared `ask_guidance` tool that finds its `GuidanceSession` in the run context; the model sees the same tool as before. `orchestrator/nodes.py`: `Deps` holds the pool, steps call `Deps.run`. `orchestrator/runner.py`: `open()`/`close()` compiles the graph once and keeps the checkpointer open; the API does this in `lifespan`. `eval/run_rag.py` moved to the pool. **Tests:** `tests/test_build_once.py` (agents built once across messages; no token in anything callbacks or tracers receive; four claimants at once through one Runner and the real MCP server, all calls audited against their own case), new pool tests in `tests/test_factory.py`, `tests/test_guidance.py` rewritten for the shared tool, a per-run scripted model in `tests/fakes.py`. 549 tests before, 561 after, all passing. **Docs:** `docs/build-once-notes.md` (how to test each step, timings), `docs/how-to-run.md`, `docs/risks.md` (a row for a token sent with the wrong run), the two diagram pages. |
| **What You Changed + Why** | Chose the standard build-once pattern after asking whether per-step building was how LangGraph is meant to run: I wanted the project to follow the usual pattern. Asked for the plan first, then all the steps in one go. Paid runs were left for me to approve; after I said yes, the eval CI set passed 16 of 16 metrics ($0.23 and 30.5 s a message, against $0.21 and 31 s before) and the five demo messages all reached approval ($1.38). **Found on the way:** (1) the plan kept the checkpointer open for the Runner's life, but aiosqlite's worker thread is not a daemon thread, so a checkpointer left open by the CLI or a test could stop the process from exiting. So a Runner is either opened (the API: graph compiled once) or used one call at a time as before (CLI, eval, tests). (2) A bare `ToolRuntime` type on `ask_guidance` made pydantic warn on every call; typed as `ToolRuntime[RunContext]`. (3) The concurrency test was checked against a deliberately broken interceptor and failed as it should, so it would catch a token mix-up. **Result:** per-run setup went from a median of 31 ms to 1.1 ms; small next to model calls, which take seconds. |

## Instance 22: Automated accessibility tests

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-19 |
| **Task** | I asked whether there were accessibility tests for the screens. Claude found none: the plan's check (keyboard, 400% zoom, the axe browser extension) was manual and still marked as to do. It offered HTML checks inside pytest, or axe-core in a real browser through Playwright; I asked for the test suite. |
| **What AI Generated** | `tests/test_accessibility.py`: 16 pages rendered with the test client and fake models, in every state a case manager sees (sign-in and its error, the queue empty, full, filtered and after a decision, a message as a payment draft, a rent change, handed off, failed, posted, with each form error and already decided, metrics, 404), parsed with the standard library's `html.parser`. 16 rules run on every page: language, title (and "Error: " when errors show), skip link and `main`, heading order, unique and valid `id` references, labels, fieldsets and legends, link and button names, new-tab links, `alt` and SVGs, table captions and `scope`, focus inside `aria-hidden`, positive `tabindex`, zoom and auto-refresh, tags with words, and error summary links that reach a field described by the matching error message. A second set feeds each rule a deliberately broken page, so a rule that stops working fails. `docs/accessibility-notes.md`: the rules with their WCAG criteria, and the checks still to do by hand. 561 tests before, 845 after (284 new), all passing. |
| **What You Changed + Why** | Chose HTML checks in pytest over Playwright and axe-core: no new dependencies, and it runs in the existing CI. **Found on the way:** the first version required the first heading on a page to be the `h1`, which failed on the pages with an error summary. That is the GOV.UK pattern (the error summary and notification banner sit above the `h1`, with `h2` titles), so the rule now allows those two components. All the pages then passed every rule, so the broken-page tests were added to show the rules can fail. **Still manual:** colour contrast, focus order and visibility, 400% zoom and a screen reader. |

## Instance 23: Business and technical presentation

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-20 |
| **Task** | Asked Claude for a business and technical presentation of the app as a PowerPoint file. |
| **What AI Generated** | A first 14-slide deck (problem, how it works, value, results, architecture, agents, orchestration, safety, retrieval, cost, risks, next steps) built with `pptxgenjs`, then a second version: `docs/uc-journal-assistant-overview.pptx`, 15 slides in an engineering design-review style (left-aligned titles that state the point, plain tables, a box diagram labelled with file names, the tool allowlist as a matrix, the code where claimant text enters, the eval and cost tables) with real screenshots of the running app: the queue, a two-issue review screen, the injection message and its checklist, and the agent trail. Checked with the PowerPoint validator and by rendering every slide. |
| **What You Changed + Why** | I said the first version looked AI-generated (icons in circles, rounded cards, big stat tiles). Chose the engineering style and real screenshots when asked, because the audience is technical and screenshots show the actual product. **Found on the way:** the cost share per agent differs between `docs/results.md` and `docs/cost.md` (reviewer 23% against 30%); the deck uses `cost.md`. The hours-saved figures rest on assumed volumes and are marked as estimates. |

## Instance 24: Running the containers with Podman

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-20 |
| **Task** | Asked whether Podman can run the `docker-compose.yml`, then to set it up and run it, and to fix the screens through the lab proxy and the empty queue. |
| **What AI Generated** | Installed `podman-compose` 1.6.0; `Dockerfile` base image written in full (`docker.io/library/python:3.13-slim`), because Podman here has no default registry for short names; in `docker-compose.yml`, `MCP_SERVER_HOST: 0.0.0.0` and `MCP_SERVER_PORT` in the shared environment, and an optional `UCJ_ROOT_PATH: ${UCJ_ROOT_PATH:-}` (empty by default, `/proxy/8000` for the lab). Ran the demo in the containers. |
| **What You Changed + Why** | **Found on the way:** (1) the app container couldn't reach the MCP server: `.env` sets `MCP_SERVER_HOST=127.0.0.1` (right for local runs) and Compose's `env_file` overrode the image's `0.0.0.0`, so the server only listened inside its own container. Its healthcheck still passed because it connects from inside. Docker Compose has the same problem. (2) The lab proxy showed the page unstyled until `UCJ_ROOT_PATH` was set. (3) `docker compose run demo` failed all five messages with `disk I/O error`: the demo deletes the checkpoint file the running app has open (issue 20, now seen in containers). Worked round by stopping the app, resetting, starting it and sending the messages; cost $1.27. (4) One demo message failed the payment check: the agent wrote £424.99 for a £424.90 standard allowance. The check worked as designed; resent, it passed ($0.41). (5) `podman-compose up --build` rebuilt the image but kept the old containers; `--force-recreate` is needed. (6) `python -m orchestrator.runner` crashes in the container (`CHECKPOINT_PATH.relative_to(PROJECT_ROOT)` with `/data/...`); not fixed yet. |

## Instance 25: Personal identifiers and names kept from the model

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-20 to 2026-12-21 |
| **Task** | I asked what happens if a message contains sensitive data, and whether a name or NI number written in a message is sent to the LLM. Claude found that the message went to every agent exactly as written, and that the claimant summary sent the name and dates of birth to four agents anyway. I asked for three changes: mask identifiers before the agents read a message, send less from the record, and add a reviewer check. After testing it with my own message, I asked for names to be masked too. |
| **What AI Generated** | **Code:** `mcp_server/redact.py`: patterns for NI numbers, card numbers, sort codes, account numbers, phone numbers and email addresses, replaced with placeholders such as `[NI number removed]`; the claimant's own name from the record (in full, or first or last name on its own) and names after "my name is", "I'm called", "Name:" or in a sign-off, replaced with `[name removed]`; public DWP contacts found in the guidance pages (the helpline, DWP email addresses) kept. `masked_message(conn, body, claimant_id)` is used by both `read_message` (`mcp_server/server.py`) and the graph's triage quote check (`orchestrator/nodes.py`), so the model's text and the check always match, and identifiers don't reach the checkpoints or `issues.quoted_span`. `read_claimant_summary` sends no name and no dates of birth, only age bands ("under 25", "25 or over") worked out for the same date the calculator uses. Reviewer: an eighth checklist item, "no personal identifiers" (`agents/prompts/reviewer.md`), re-checked in code in `check_review`. **Tests:** `tests/test_redact.py`, 52 tests (patterns, ordinary text left alone, the server's masking and summary, age bands agree with the calculator, quotes with placeholders pass and quotes with the raw number fail, the reviewer check and the helpline allowed). 845 tests before, 897 after, all passing. **Docs:** `docs/privacy-notes.md` (what is masked, the limits, how to test), `docs/iso42001.md` (data and controls tables). |
| **What You Changed + Why** | Chose patterns plus the record's name and introduction phrases over a named-entity model (Presidio): no new dependency, and they cover the usual ways a claimant writes their own name. **Found on the way:** (1) triage's quote check compared the model's quotes with the original text, so every masked message would have failed; it now uses the same masked text. (2) The guidance quotes the UC helpline and DWP addresses, which a correct reply may repeat, so they're allowed. (3) My test message had `SJ123456AA`, an NI number with two letters at the end; the pattern needs one, so it wasn't masked and reached the model, along with the name, which wasn't masked yet. (4) The reviewer's code check doesn't look for names: a reply's own sign-off would read as one. **Still open:** other people's names written in other ways, addresses, mistyped NI numbers, and a data processing agreement before any real data. |

## Instance 26: Architecture slide for business and technical readers

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-21 |
| **Task** | Asked Claude to make the diagram on slide 8 (architecture) both business and technical, then to make it more catchy. |
| **What AI Generated** | Changes in `docs/deck/build.js` and `docs/deck/notes.js` (the deck is generated, so hand edits would be lost), rebuilt into `docs/uc-journal-assistant-overview.pptx`. **First version:** each box has three lines: the business role in bold ("Data gatekeeper", "Case records", "AI model (external)"), what it does in plain words, and the technology and file in monospace; a two-column table "for the business / how it is enforced" in place of the text block; new title "AI drafts, people approve: all case data goes through one gatekeeper"; speaker notes updated. **Second version:** colour by role (green people, orange AI, blue protected data) with a key, the MCP server as the only solid box, a dashed "protected data: reachable only through the gatekeeper" zone, and blue arrows into it. Checked with the PowerPoint validator, by rendering the slide, and by comparing every slide's text before and after (only slide 8 changed). |
| **What You Changed + Why** | Asked for the catchier version after the first, because the three-line boxes were clear but plain. Kept the deck's engineering style (square boxes, no icons or cards) and used colour and emphasis instead. **Found on the way:** the first render broke `claude-opus-5-5` across two lines and wrapped the file paths; fixed by putting the technology and path on separate lines and shortening the text. |

## Instance 27: Measuring LLM request time, and choosing a monitoring tool

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-21 |
| **Task** | Asked whether there are metrics for the average time an LLM request takes, then whether there is a better way or tool for monitoring. |
| **What AI Generated** | An answer from the code: `agent_runs.latency_ms` times a whole agent run (`agents/factory.py`), averaged per agent and per message by `run_summary` (`/metrics`, `/ui/metrics`) and in the eval's "time per message"; but one agent run holds several model and tool calls, and `RunRecorder` records tokens per model call, not time, so there was no per-request time. A comparison of Langfuse (self-hosted, heaviest: Postgres, ClickHouse, Redis, object storage), Arize Phoenix (one container), LangSmith (hosted: traces leave the environment) and OpenTelemetry with Prometheus and Grafana (service health, not LLM steps). Recommended Phoenix now and Langfuse for production. |
| **What You Changed + Why** | Chose Phoenix: a single self-hosted container, so the traces stay on the machine (the privacy notes and ISO 42001 work rule out a hosted service once real data is involved), and it plugs into LangChain without changing the agents. |

## Instance 28: Tracing with Arize Phoenix

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-21 to 2026-12-22 |
| **Task** | Asked Claude to add Phoenix and connect it to the agents, then where to see the Phoenix UI. |
| **What AI Generated** | **Code:** `config/tracing.py`: OpenTelemetry to Phoenix plus OpenInference's LangChain instrumentation, once per process, only when `PHOENIX_COLLECTOR_ENDPOINT` is set; a failed setup is logged and the app carries on. `AgentPool` turns it on; agent runs and graph runs (start and resume) are tagged with the message ID as the session and the agent name. **Containers:** a `phoenix` service in `docker-compose.yml` (`arizephoenix/phoenix:23.2.0-nonroot`, own volume, port 6006 on 127.0.0.1 only, healthcheck); the app and eval send traces to `http://phoenix:6006/v1/traces`. `scripts/phoenix_secrets.py` adds the Phoenix secrets to `.env` without printing them. **Tests:** `tests/test_tracing.py`, 5 tests with an in-memory exporter (off by default, setup from the environment, broken setup, one span per model and tool call tagged with message and agent, the case token in no span); `tests/conftest.py` keeps tracing off in tests. 897 tests before, 902 after, all passing. **Docs:** `docs/phoenix-notes.md`, `docs/how-to-run.md`. Checked without API cost: a scripted agent run from inside the app container reached Phoenix as 13 spans in session `message-1`, each with its own time. |
| **What You Changed + Why** | Kept Phoenix's authentication on, because the traces hold (masked) message text. **Found on the way:** (1) Phoenix 23 turns authentication on by default, so the first test trace got `401 Unauthorized`; the app now sends traces with `PHOENIX_ADMIN_SECRET` as a bearer token, and people log in as `admin@localhost`. (2) With only a host and port, Phoenix's `register` switched to gRPC on port 4317; the endpoint now includes `/v1/traces`, so it uses HTTP. (3) A localhost endpoint in `.env` (for local runs) would have been wrong inside the containers, so Compose sets the container endpoint itself. (4) Rebuilding the stack to add Phoenix restarted the app without `UCJ_ROOT_PATH` (issue 21 again), so the lab proxy page lost its styling; restarted with `UCJ_ROOT_PATH=/proxy/8000 PHOENIX_ROOT_PATH=/proxy/6006`, and Phoenix is at `https://<lab host>/proxy/6006/`. (5) The first real messages (Instance 29) showed each message as two sessions: LangGraph already uses the thread ID (`17`) as the session, and the tag said `message-17`; the session is now the bare message ID. (6) They also showed every model call twice (`ChatAnthropic` and `anthropic.messages.create`), doubling Phoenix's token and cost totals, plus a span for every web request: the Anthropic SDK and FastAPI send spans to OpenTelemetry's global provider. The Phoenix provider is no longer made global. **Still open:** the proxy pages not yet checked in my browser; the admin secret should become a Phoenix system API key before production; slide 9 of the deck still says three containers. |

## Instance 29: More messages, and the first real traces

| Field | Detail |
|-------|--------|
| **Date** | 2026-12-22 |
| **Task** | Asked Claude to send more messages to the app. |
| **What AI Generated** | Sent the nine extra demo messages (`python -m data.demo --extra-only` in the app container: no reset, the queue kept). All nine processed: seven awaiting approval, two handed to a person (`needs_human`, one of them vulnerable); none failed. Cost $2.08 ($0.03 to $0.44 a message). The first real traces in Phoenix: 104 model calls, **3.6 s on average** (median 3.0 s, 95th percentile 7.5 s, longest 13.2 s). |
| **What You Changed + Why** | Nothing in the messages. The traces showed two tracing bugs, fixed in Instance 28 (points 5 and 6). |

## Issues that happened, in one place

| # | Issue | Found by | Fix |
|---|---|---|---|
| 1 | Forced tool calls (`ToolStrategy`, default `with_structured_output`) return a 400 on Opus 5.5 | Day 1 spike | `ProviderStrategy` / `method="json_schema"` everywhere |
| 2 | `Event loop is closed` after each eval case | live run | one event loop per eval run |
| 3 | Chroma's default embedder broken by `tokenizers` 1.0 | tests | own ONNX MiniLM embedder |
| 4 | Vector-only retrieval 82%, below target | retrieval eval | vector plus BM25: 91% |
| 5 | Guidance cost counted twice | tests | sub-agent runs in a fresh context |
| 6 | Proposals left pending for ever; two pending changes possible | injection review | withdraw on reject/fail/hand-off; `already_pending` |
| 7 | Health reply "you'll get a form" blocked | live run | health prompt |
| 8 | False rent typed as "other" | live run | triage prompt |
| 9 | "55p for every £1" blocked as an unchecked amount | live demo | payment prompt |
| 10 | SQLite used across threads in the API | smoke test | async connection dependency |
| 11 | Proposals without `issue_id` invisible on the message page | tests | server stores the message ID |
| 12 | First CSS build still had the GOV.UK footer and crown | CSS check | rebuilt with only the needed components |
| 13 | 0/0 metrics failed | writing CI | 0/0 counts as met |
| 14 | "Rent rises over £50 need evidence" blocked as an unchecked amount (12 of 17 failed runs in the final measurement, and the Fen Oakes demo message) | final measurement and extra demo | change prompt: explain rules without £ signs |
| 15 | Screens unstyled and "not found" behind the lab proxy | my browser testing | `UCJ_ROOT_PATH` for links; redirects unprefixed |
| 16 | Docker image and CI never run | environment | needs Docker and a GitHub repository |
| 17 | A new agent and MCP client built for every step, unlike the usual LangGraph pattern | my code reading | agents built once in an `AgentPool`; the case token passed per run and added by an MCP interceptor (Instance 21) |
| 18 | A checkpointer kept open could stop the CLI or tests from exiting (aiosqlite's thread isn't a daemon) | planning the build-once change | only the API keeps the Runner open; one-off use elsewhere |
| 19 | pydantic warning on every `ask_guidance` call | tests with warnings as errors | `ToolRuntime[RunContext]` |
| 20 | The demo reset deletes the checkpoint file the app now keeps open, so a reset while the app runs would mix old and new threads | running the demo after the change | for now: stop the app, reset, start it again (fix to decide) |
| 21 | App started for the demo without `UCJ_ROOT_PATH`: no styling through the lab proxy | my browser check | restarted with the lab command from `docs/how-to-run.md` |
| 22 | App container couldn't reach the MCP server: `.env`'s `MCP_SERVER_HOST=127.0.0.1` overrode the image's `0.0.0.0` | running under Podman | `MCP_SERVER_HOST` set in the compose `environment` (Instance 24) |
| 23 | Containers unstyled behind the lab proxy | my browser check | optional `UCJ_ROOT_PATH` in `docker-compose.yml` |
| 24 | The compose demo failed every message with `disk I/O error` (issue 20, in containers) | running the demo | stop the app, reset, start it, send (fix still to decide) |
| 25 | `podman-compose up --build` kept the old containers | checking the rebuilt image | `--force-recreate` |
| 26 | Messages, names and dates of birth sent to the model as written | my question about sensitive data | masking in `read_message`, age bands in the summary, a reviewer check (Instance 25) |
| 27 | Mistyped NI number (`SJ123456AA`) and a name not masked | my test message | names masked; NI numbers still need the real shape |
| 28 | Phoenix 23 rejected the first traces with `401 Unauthorized`: authentication is on by default | first test trace | traces sent with `PHOENIX_ADMIN_SECRET`; UI login as `admin@localhost` |
| 29 | Phoenix's `register` sent traces over gRPC to port 4317 when given only a host and port | first test trace | endpoint with `/v1/traces` (HTTP) |
| 30 | A localhost Phoenix endpoint in `.env` would have reached the containers | writing the Compose service | container endpoint fixed in `docker-compose.yml` |
| 31 | Rebuild for Phoenix restarted the app without `UCJ_ROOT_PATH` (issue 21 again) | checking how to open Phoenix | restarted with both proxy prefixes; command in `docs/phoenix-notes.md` |
| 32 | Each message shown as two sessions in Phoenix (`17` and `message-17`) | first real traces | session = the bare message ID, as LangGraph's thread ID |
| 33 | Every model call traced twice, doubling Phoenix's token and cost totals; every web request traced | first real traces | Phoenix tracer provider no longer made global |
