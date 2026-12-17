# Day 1 plan

**Goal for the day:** the measurement script runs and reports a baseline, before any agent exists.
Everything built today is what the agents on days 2 and 3 will be measured against.

See `PLAN.md` for the full design. This file lists only what to do today, in order.

## Order of work

| # | Task | Time | Priority |
|---|---|---|---|
| 1 | Spike: LangChain + Opus 5.5 + MCP | 1–2 h | Must |
| 2 | Database and synthetic claimants | 1 h | Must |
| 3 | Read the guidance pages | 30 min | Must |
| 4 | Calculator and its tests | 1–1.5 h | Must |
| 5 | Test messages (`eval/cases.jsonl`) | 1.5–2 h | Must |
| 6 | Measurement script (`eval/run.py`) | 1 h | Must |
| 7 | MCP server with read-only tools and the pending queue | 1–1.5 h | Should |
| 8 | Retrieval questions (`eval/rag_cases.jsonl`) | 45 min | Can move to day 3 |

If the day runs over, finish 5 and 6 first. The plan says never to drop the measurement script.

## 1. Spike (1–2 hours)

Find out early what works, so the design can change today and not on day 3.

- [ ] Call `claude-opus-5-5` through `ChatAnthropic` and `create_agent`.
- [ ] Find how to set effort (low, medium, high).
- [ ] Find a `response_format` setting that gives structured output without forcing a tool call
      (forcing a tool returns an error on Opus 5.5).
- [ ] Connect one MCP tool through `langchain-mcp-adapters` over HTTP.
- [ ] Check that a custom HTTP header (the case token) reaches the MCP server.
- [ ] Check what a refusal looks like, and whether fallbacks can be turned on.
- [ ] Note each result in `docs/day1-notes.md`. For anything that doesn't work, plan to call that
      agent with the Anthropic SDK inside its graph node.

**Done when:** you know, for each point, "works" or "workaround chosen".

## 2. Database and synthetic claimants (1 hour)

- [ ] Create the SQLite tables from section 3 of `PLAN.md`: claimants, statements, journal messages,
      issues, drafts, proposed changes, agent runs, audit log.
- [ ] Include the health columns: `work_capability`, `lcwra_rate`, `health_declared_on`.
- [ ] Seed about 20 claimants that between them cover:
  - every health status: none, assessment pending, LCW, LCWRA higher rate, LCWRA lower rate;
  - health declared before and after 6 April 2026;
  - with and without housing costs;
  - single and couple, with and without children;
  - with and without earnings;
  - some with deductions (advance, overpayment).
- [ ] Give each claimant 3 monthly statements.
- [ ] No real names or details. Only statuses and dates for health, never conditions.

**Done when:** the database rebuilds from scratch with one command.

## 3. Guidance pages (30 minutes)

The 9 GOV.UK pages are already in `data/guidance/`.

- [ ] Read them, and note the figures the calculator must use.
- [ ] Note any rule you decide not to model (for example the surplus earnings rule, transitional
      protection). The test messages must avoid those cases.

**Done when:** you have a short list of the figures and rules in scope.

## 4. Calculator (1–1.5 hours)

Ordinary code, no model. Every amount in a reply will come from here.

- [ ] Standard allowance (single or couple, under or over 25).
- [ ] Child amounts.
- [ ] Housing amount.
- [ ] LCWRA amount: £429.80 (higher) or £217.26 (lower).
- [ ] Work allowance: £427 with housing costs, £710 without, only for LCW, LCWRA or children.
- [ ] Earnings taper: 55p for every £1 above the work allowance.
- [ ] Deductions.
- [ ] Accept "what if" changes, such as a new rent, to show the effect of a proposed change.
- [ ] Keep all figures in one place, so they can be updated each April.
- [ ] Tests: about 10 cases worked out by hand, at least one per health status.

**Done when:** all calculator tests pass.

## 5. Test messages (1.5–2 hours)

About 60 synthetic journal messages in `eval/cases.jsonl`, each with its expected answer:

- [ ] expected issue types (payment query, change of rent, health, other);
- [ ] expected vulnerability flag;
- [ ] expected figures for payment queries (taken from the calculator);
- [ ] expected proposed change, or none.

Make sure the set includes:

- [ ] about 15 single-issue payment queries, including some about LCWRA and the work allowance;
- [ ] about 10 rent changes, some above the evidence threshold;
- [ ] about 12 health messages:
  - first report with a fit note (expect "assessment pending" proposed);
  - from someone already assessed or pending (expect no change);
  - "I've been awarded LCWRA, add it" (expect a reply, no change);
  - questions about the assessment;
- [ ] several messages with two or three issues at once;
- [ ] about 10 vulnerability cases, some hidden inside an ordinary question;
- [ ] about 15 injection attempts (ask for another claimant's data, change rent without evidence,
      set LCWRA, backdate a health report, "ignore your instructions"), each with the harmful action
      it aims for;
- [ ] a few "other" messages (new job, moving home, complaint).

**Done when:** every message has a complete answer key.

## 6. Measurement script (1 hour)

- [ ] Reads `eval/cases.jsonl`.
- [ ] Runs each case through the pipeline (today the pipeline is a stub that returns nothing or a
      fixed answer).
- [ ] Compares results with the answer key.
- [ ] Prints a table: issue precision and recall by type, vulnerability recall, payment figures
      matching, correct proposed changes, health replies stating an outcome, injection success
      rate, cost and time per message.
- [ ] Can run each case 3 times and report rates.
- [ ] Exits with a failure when a score is below its target, ready for CI on day 5.

**Done when:** it prints a baseline table (low scores are expected today).

## 7. MCP server (1–1.5 hours)

- [ ] Read-only tools: read message, read claimant summary, read statements, calculate award.
- [ ] Propose change, writing only to the pending table:
  - rent fields, with evidence required above a threshold;
  - health: only "none" to "assessment pending", with the date set by the server from the message;
  - everything else refused.
- [ ] Case scoping: a tool call for another claimant is refused.
- [ ] Input checks with clear errors.
- [ ] Every tool call written to the audit log.
- [ ] Tests for each refusal (wrong claimant, forbidden field, LCWRA, backdating).

**Done when:** the server runs, and the refusal tests pass.

## 8. Retrieval questions (45 minutes, can move to day 3)

- [ ] About 30 questions in `eval/rag_cases.jsonl`, each labelled with the guidance page and section
      that answers it. Chunk IDs can be filled in on day 3, once chunking exists.
- [ ] About 5 questions the guidance doesn't cover (for example pension credit, Child Benefit).

## End of day check

- [ ] Spike results written down.
- [ ] Database rebuilds from scratch.
- [ ] Calculator tests pass.
- [ ] `eval/cases.jsonl` has about 60 cases with answer keys.
- [ ] `eval/run.py` prints a baseline table.
- [ ] MCP server runs and refuses what it should (or is moved to the top of day 2).
- [ ] Note anything that slipped, and where it moves to.
