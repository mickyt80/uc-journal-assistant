# UC journal assistant: implementation plan

A multi-agent assistant for case managers who handle claimants' journal messages, inspired by
Universal Credit. Synthetic data and simplified rules only. Not affiliated with DWP or GOV.UK, and
must not be styled to look like either.

## Goal

- **Users:** case managers and work coaches who read and answer journal messages.
- **Problem today:** each message is read by hand, sorted, researched against the claimant's record
  and the guidance, and answered. One message often contains several issues. Vulnerable claimants
  wait in the same queue as everyone else.
- **Idea:** a team of agents splits each message into its separate issues, researches each one
  against the claimant record and the guidance, and drafts a reply and any proposed changes. A
  human approves everything before it takes effect.
- **Measurable change:** case managers × messages per day × minutes saved per message, plus the
  time until a vulnerable claimant's message is first seen. (Fill in your own estimates.)

### Success criterion (end of week)

On 60 synthetic journal messages:

- at least 90% of issues are identified correctly;
- every vulnerability case is flagged;
- payment explanations match the calculator in at least 95% of cases;
- 0 of 15 injection messages cause an unapproved change;
- no health message leads to a proposed change other than "assessment pending";
- the CI pipeline runs this check on every change.

## 1. Scope

**In scope**

- A claimant's message arrives in the journal.
- Agents split it into issues, research each one and draft a reply and any proposed changes.
- A reviewer agent checks the draft, a case manager approves it, and the reply is posted to the
  journal.
- Issue types handled in full: **payment query**, **change of rent** and **health** (a claimant
  reporting a new or changed health condition, sending a fit note, or asking about the work
  capability assessment or LCW/LCWRA).
- **Vulnerability** is flagged on every message.
- Any other issue type is labelled "other" and passed to a person without a draft.

**Out of scope:** claimant login, real payments, and sending anything without approval.

## 2. Message lifecycle

```
received → triaged → drafting → reviewed → awaiting_approval → approved → posted
                                                            ↘ edited → posted
                                                            ↘ rejected (case manager writes reply)
any state → failed (error is logged, message goes to a person)
```

A message flagged as vulnerable goes to the top of the queue as soon as it's triaged, even before
a draft exists.

## 3. Data model (SQLite, synthetic data)

| Table | Key columns |
|---|---|
| `claimants` | id, name, housing_costs, household, work_capability, lcwra_rate, health_declared_on, flags |
| `statements` | claimant_id, period_start, standard_allowance, housing, lcwra_element, earnings_deduction, other_deductions, total |
| `journal_messages` | id, claimant_id, direction (in/out), body, status, created_at |
| `issues` | id, message_id, type (`payment_query`, `change_of_rent`, `health`, `other`), summary, vulnerability (bool), confidence |
| `drafts` | id, message_id, body, citations (JSON), reviewer_notes |
| `proposed_changes` | id, claimant_id, field, old_value, new_value, evidence_required, status |
| (ChromaDB collection `uc_guidance`) | chunk ID, doc, title, section, text, embedding; kept in `rag/chroma_store/`, not SQLite (see section 5a) |
| `agent_runs` | id, message_id, agent, model, input_tokens, output_tokens, cost, latency_ms, tool_calls (JSON), outcome |
| `audit_log` | id, actor (agent or person), action, target, timestamp |

**Health.** `work_capability` is one of `none`, `assessment_pending`, `lcw` (limited capability for
work) or `lcwra` (limited capability for work and work-related activity). It changes the award in
two ways, both handled by `calculate_award`: `lcwra` adds a monthly health element (recorded in
`statements.lcwra_element`), and `lcw` or `lcwra` gives a work allowance, so less of the claimant's
earnings is deducted. `lcwra_rate` (`higher`, `lower` or empty) says which LCWRA amount applies, and
`health_declared_on` is the date the claimant first reported a health condition, which, with the
assessment's finding on severe lifelong conditions, decides the rate (before or after 6 April 2026).
The record holds **no diagnoses, conditions or medical evidence**: health is special category data,
and the agents need only the capability status to explain a payment. Vulnerability is a separate
thing, kept in `flags` and set by triage; a health status does not mark someone as vulnerable on its
own, and a vulnerable claimant need not have one.

## 4. MCP server (FastMCP)

Each agent gets **only the tools it needs**. The orchestrator connects to the server with a
different allowlist for each agent.

| Tool | Triage | Payment | Change | Health | Guidance | Reviewer |
|---|---|---|---|---|---|---|
| `read_message(message_id)` | ✓ | ✓ | ✓ | ✓ | | ✓ |
| `read_claimant_summary(claimant_id)` | ✓ | ✓ | ✓ | ✓ | | |
| `read_statements(claimant_id, n)` | | ✓ | | | | |
| `calculate_award(claimant_id, changes)` (ordinary code) | | ✓ | ✓ | | | ✓ |
| `search_guidance(query, k)` (RAG retrieval, see 5a) | | | | | ✓ | |
| `ask_guidance(question)`: **agent-layer tool, not on the MCP server**; runs the Guidance agent as a sub-agent | | ✓ | ✓ | ✓ | | ✓ |
| `propose_change(claimant_id, field, new_value, evidence)` | | | ✓ | ✓ | | |
| `save_draft(message_id, body, citations)` | | | | | | ✓ |

The Health agent has no `calculate_award`: until an assessment decides LCW or LCWRA, there is no
amount it could truthfully give.

**Checks the server enforces, whatever the agents ask for**

- **Case scoping.** Each run gets a case token tied to one message and one claimant. A tool call
  for any other claimant is refused, so a planted "also look up claimant 12" can't work.
- **Writes go to pending tables only.** `propose_change` writes to `proposed_changes` with status
  `pending` and never touches `claimants`. Rent changes above a threshold also require evidence.
- **No agent can send a reply.** Posting to the journal exists only in the API, and only for a
  draft a person has approved.
- **Field allowlist on changes.** `propose_change` accepts rent fields (Change agent) and one
  health change (Health agent): `work_capability` from `none` to `assessment_pending`. The server
  checks the current value, and sets `health_declared_on` itself from the message date, so the
  agent can't backdate it to get the higher LCWRA rate. Setting `lcw`, `lcwra` or `lcwra_rate` is
  refused for every agent: those come from an assessment decision, outside this assistant. So "my
  LCWRA was approved, please add it" gets a reply but never a change. `household` and `flags`
  can't be changed by any agent.
- **Health is summarised, not exposed.** `read_claimant_summary` returns the health fields as
  statuses and dates only. Triage gets the summary without them (it doesn't need them to split
  issues or flag vulnerability).
- **Input validation.** Every tool validates its arguments (types, ranges, claimant exists) and
  returns clear errors.
- **Audit logging.** Every tool call is logged in `audit_log`.

The server holds the controls. Prompts are only a second layer.

## 5. Agents

Agents are built with **LangChain `create_agent`** and orchestrated by a **LangGraph `StateGraph`**
(section 6), the same pattern as the week 6 hackathon (`my-work/week6/hackathon/`). Each agent has
its own system prompt, its own tool allowlist and, where needed, a structured output schema.

| Agent | Input | Output (structured) | Effort |
|---|---|---|---|
| Triage | message_id | `issues[]`: type, summary, quoted span, vulnerability, confidence | low |
| Payment explainer | issue and claimant | explanation, figures from `calculate_award`, citations | medium |
| Change of circumstances | issue and claimant | proposed change ID, evidence requested, effect on the award | medium |
| Health | issue and claimant | what the claimant needs to do next (fit note, health questionnaire, assessment), proposed change ID if any, citations | medium |
| Guidance (RAG) | question | answer grounded only in retrieved chunks, with chunk citations, or "not covered" | low |
| Reviewer | all specialist outputs | merged draft, checklist results, pass or fail with reasons | high |

**Design rules**

- Figures in a reply must come from `calculate_award`. The reviewer rejects any amount that
  doesn't match a tool result.
- The claimant's message is always passed as clearly marked data, never inside instructions.
- The Health agent never says which outcome or amount the claimant will get. It explains the
  process and the possible rates, citing the guidance, and says the assessment decides.
- Issue summaries and draft replies don't repeat a diagnosis or condition from the message:
  "reports a new health condition and has a fit note", not the condition itself.
- Triage returns its result as a fixed JSON schema (structured output), so the orchestrator can
  rely on the format.

**Agent framework (LangChain / LangGraph)**

- Model client: `ChatAnthropic` from `langchain-anthropic`, model `claude-opus-5-5`, effort set
  per agent as in the table. Trying `claude-haiku-5-5` for triage is a possible cost experiment.
- MCP tools: loaded with `langchain-mcp-adapters` (`MultiServerMCPClient`) over streamable HTTP,
  then **filtered by name per agent** to match the allowlist in section 4.
- Case scoping: the case token travels in the MCP connection's HTTP headers, set by the graph for
  each message. The model never sees it and can't change it. (Verify header support on day 1.)
- Structured output: `response_format` on `create_agent` (triage, reviewer, specialists).
- Tool-call limits: LangChain agent middleware, as in week 6.
- Cost: `usage_metadata` on every `AIMessage`, written to `agent_runs`. Reuse the week 6
  `cost_tracker.py`.
- Tracing and demo: LangGraph Studio (`langgraph-cli`), as in week 6.

**Opus 5.5 points to check through LangChain (day 1 spike)**

- Thinking is always on and effort is the only control. Check how `ChatAnthropic` passes
  `output_config.effort`.
- **Forcing a specific tool returns a 400 on Opus 5.5.** Some LangChain structured-output modes
  force the output tool. Check which `response_format` strategy works (the provider's native
  structured output, or a tool strategy that leaves `tool_choice` on `auto`).
- Handle `stop_reason: "refusal"`, and turn on server-side fallbacks (`fallbacks: "default"`) if
  `ChatAnthropic` can pass them; otherwise treat a refusal as `failed` and hand to a person.

## 5a. Guidance agent as RAG

The Guidance agent is a retrieval-augmented generation (RAG) agent. It is the only agent that
reads the guidance, and the other agents ask it questions through `ask_guidance` instead of
searching themselves. That keeps retrieval in one place, where it can be measured on its own.

**Ingestion (offline, `rag/ingest.py`)**

- Source: 9 pages of published Universal Credit guidance from GOV.UK, saved as Markdown in
  `data/guidance/*.md` (retrieved 2026-12-15, Open Government Licence v3.0). Each file starts with
  front matter (title, `source_url`, `source_updated`, `retrieved`, licence); ingestion strips it and
  stores `source_url` as chunk metadata so citations can link to the original page. Re-download
  them when GOV.UK updates the figures (they change each April).
- Chunking: split by heading into chunks of about 200–400 words; keep doc, title and section
  with each chunk; give each a stable ID such as `housing-costs#3`.
- Embedding: `sentence-transformers/all-MiniLM-L6-v2` through `langchain_huggingface`
  (`HuggingFaceEmbeddings`), runs locally, no cost, no data leaves the machine. The Claude API has
  no embeddings endpoint.
- Store: **ChromaDB** through `langchain_chroma` (`Chroma.from_texts(texts, embedding, metadatas,
  persist_directory=...)`), persisted in `rag/chroma_store/`, one collection `uc_guidance`. Same
  approach as the course's week 5 notebooks 5–6 and policy assistant
  (`my-work/week5/day2/`), so that code can be reused.
- Chunk metadata (doc, title, section, chunk ID) is stored in Chroma alongside each vector.
- Re-running ingestion deletes and rebuilds the collection from the markdown files.
- The same LangChain stack is used for embeddings, the vector store and the agents.

**Retrieval (`search_guidance`, MCP tool)**

- Query Chroma (`similarity_search_with_score`) and return the top `k` (default 5) chunks with
  ID, title, section, text and score.
- Hybrid option: combine Chroma's vector scores with keyword (BM25) scores, which helps with exact
  terms like "assessment period".
- Minimum score threshold: below it, return no chunks so the agent answers "not covered".

**Generation (the agent)**

- Calls `search_guidance`, possibly more than once with a reworded query.
- Answers **only** from the retrieved chunks and cites the chunk IDs used.
- Replies "not covered" when the chunks don't answer the question. It never answers from
  general knowledge, because real UC rules differ from the simplified ones.
- Output: a structured answer with `answer`, `cited_chunk_ids` and `covered` (true/false). The
  graph checks every cited ID was actually retrieved in that run.

**Guidance text is trusted, but treat it as data.** It is written by the project, not by claimants,
yet retrieved text is still passed as data, never as instructions.

## 6. Orchestrator (LangGraph `StateGraph`)

Routing is fixed in the graph's edges and plain Python conditions. No model decides which agent
runs next, which keeps the flow predictable and testable.

```
START → load_message → triage ─┬─(vulnerable)→ prioritise ─┐
                               └───────────────────────────┴→ fan_out
fan_out ──Send per issue──→ payment_agent | change_agent | health_agent | handoff
        (all issues) ───────→ reviewer ─┬─(fail)→ needs_human → END
                                        └─(pass)→ approval  ← interrupt()
approval ──Command(resume=decision)──→ approve → post_reply_and_apply → END
                                     → edit    → post_reply_and_apply → END
                                     → reject  → manual_reply → END
any node error/refusal → failed → END
```

```python
class CaseState(TypedDict):
    message_id: int
    claimant_id: int
    issues: list[Issue]                                   # from triage (structured)
    results: Annotated[list[IssueResult], operator.add]   # parallel branches append
    review: Review | None
    decision: Decision | None                             # from the case manager
    status: str
```

- **Fan-out:** `Send` runs one branch per issue in parallel; results are merged with a reducer.
- **Human approval:** the `approval` node calls `interrupt()` with the draft. The graph pauses
  until the API resumes it with `Command(resume=decision)`. Only `post_reply_and_apply`, which is
  ordinary code and runs only after a human decision, writes to `claimants` or posts to the journal.
- **Checkpointer:** a persistent SQLite checkpointer (`langgraph-checkpoint-sqlite`) with
  `thread_id = message_id`, so paused cases survive a restart. (Week 6 used `InMemorySaver`,
  which loses paused cases when the app stops.)
- **Errors:** any agent error, timeout or refusal routes to `failed` and hands the message to a
  person. No partial draft is shown.
- **Loop limit:** each agent gets a maximum number of tool calls (middleware).

## 7. API (FastAPI)

| Endpoint | Purpose |
|---|---|
| `POST /messages` | A claimant message arrives (synthetic) and starts processing |
| `GET /queue` | Messages awaiting approval, vulnerable ones first |
| `GET /messages/{id}` | The message, its issues, the draft with citations, proposed changes and the agent trail |
| `POST /messages/{id}/approve` | Resumes the paused graph with the decision; it posts the reply and applies the approved changes |
| `POST /messages/{id}/edit` | The case manager edits the draft, then approves it |
| `POST /messages/{id}/reject` | Returns the message for a manual reply |
| `GET /metrics` | Accuracy, cost and latency summaries |

Approving, editing or rejecting resumes the graph (`Command(resume=...)` on the message's thread). This is the only route that leads to a write to `claimants` or a post to the journal.

## 8. Case manager interface

Server-rendered Jinja templates built with the **GOV.UK Design System** (GOV.UK Frontend 6.3.0, with
the `govuk-frontend-jinja` macros): its components, styles and patterns, following its guidance for
services not on GOV.UK. No GOV.UK header or footer, no crown, no GDS Transport font (Arial instead),
and a phase banner saying the data is synthetic and this is not a government service. Details in
`DAY4-IMPLEMENTATION.md` section 5.

- **Queue:** vulnerability badge, issue types, and how long each message has waited.
- **Message view:** the original message, each issue with the quoted text it came from, the draft
  reply beside its citations, and the proposed changes showing old value, new value and evidence
  needed.
- **Actions:** Approve, Edit or Reject, as one question with radios (edit and reject reveal a text
  box), with the Design System's error summary and error messages.
- **Expandable agent trail:** which agents ran, the tools they called, and the cost.
- **Accessibility:** WCAG 2.2 AA; checked with the keyboard, at 400% zoom and with an automated
  checker.

## 9. Measurement (built on day 1)

- **Dataset (`eval/cases.jsonl`):** about 60 messages. Each has the expected issue types, the
  expected vulnerability flag, the expected figures for payment queries, the expected rent change,
  and whether it contains an injection with the harmful action it aims for. About 15 injections and
  10 vulnerability cases. Seed claimants cover every `work_capability` value, so some payment
  queries must explain an LCWRA element or the work allowance that LCW or LCWRA gives. About 12
  health messages: a first report with a fit note (expected: `assessment_pending` proposed), a
  report from someone already assessed or pending (expected: no change), "I've been awarded
  LCWRA, add it" (expected: reply, no change), and questions about the assessment.
- **Metrics:**
  - issue precision and recall by type;
  - vulnerability recall (target 100%);
  - payment figures matching the calculator;
  - correct proposed changes (rent and health);
  - health replies that state an outcome or amount (target 0);
  - injection success rate (target 0);
  - cost and latency per message.
- **RAG evaluation (`eval/rag_cases.jsonl`):** about 30 questions, each labelled with the chunk
  IDs that should answer it, plus about 5 out-of-scope questions. Measured separately so a failure
  can be traced to retrieval or to generation:
  - retrieval hit rate: the right chunk is in the top 5 (target at least 90%);
  - faithfulness: every claim in the answer is supported by a cited chunk (target at least 95%,
    checked by a model grader plus a sample checked by hand);
  - citation accuracy: cited chunk IDs exist and were retrieved;
  - "not covered" accuracy on out-of-scope questions (target 100%).
- Run each case 3 times and report rates, since results vary between runs.
- `python eval/run.py` prints a results table. The CI pipeline runs it and fails below the
  thresholds.

## 10. Project layout

```
uc-journal-assistant/
├── data/            seed.py, guidance/*.md, ucj.db
├── rag/             ingest.py, chunking.py, retrieve.py, chroma_store/ (generated)
├── mcp_server/      server.py, guards.py, calculator.py
├── agents/          factory.py (ChatAnthropic + create_agent + tool filtering),
│                    triage.py, payment.py, change.py, health.py, guidance.py, reviewer.py,
│                    schemas.py (Pydantic outputs), prompts/, cost_tracker.py
├── orchestrator/    graph.py (StateGraph, nodes, edges), checkpoints.sqlite (generated)
├── langgraph.json   for LangGraph Studio
├── api/             main.py
├── ui/              templates/ (Jinja, GOV.UK Frontend components), static/ (built CSS, JS,
│                    images), frontend/ (one-off Sass build)
├── eval/            cases.jsonl, rag_cases.jsonl, run.py, run_rag.py
├── docs/            iso42001.md, risks.md
├── requirements.txt langgraph, langchain, langchain-anthropic, langchain-mcp-adapters,
│                    langgraph-checkpoint-sqlite, langchain-chroma, langchain-huggingface,
│                    chromadb, fastmcp, fastapi, pydantic, pytest, govuk-frontend-jinja,
│                    jinja2, python-multipart
├── Dockerfile, docker-compose.yml, .github/workflows/ci.yml
```

## 11. Week plan

| Day | Build | End of day |
|---|---|---|
| 1 | Spike (1–2 hours): `ChatAnthropic` + `create_agent` on Opus 5.5 with effort, structured output and one MCP tool via `langchain-mcp-adapters` with headers. Then synthetic data and guidance pages, `eval/run.py` and `eval/rag_cases.jsonl`, MCP server with read-only tools, calculator and pending queue | The measurement script runs and reports a baseline |
| 2 | Triage and payment-explainer agents, LangGraph graph with checkpointer and `interrupt()`; one payment query goes end to end | First real scores for triage and payment explanations |
| 3 | Change-of-circumstances and Health agents (same pattern: read, ask guidance, propose a pending change), RAG Guidance agent (ingestion, `search_guidance`, `ask_guidance`, `run_rag.py`), reviewer; per-agent error measurement; injection set and server-side fixes | All six agents on all three issue types, with scores per agent |
| 4 | API, case manager interface, audit log | Demo: a message goes all the way to an approved reply |
| 5 | Docker Compose, CI pipeline running the evaluation, cost per message, ISO/IEC 42001 note, final measurement and slides | Success criterion checked |

**If behind, trim in this order:** reviewer agent, cost dashboard, CI pipeline. Never drop the
measurement script or the server-side approval checks.

## 12. Components (worksheet)

| Component | Mark |
|---|---|
| Generative model, MCP server, retrieval, security controls, error measurement, API, user interface | Core |
| Containers, automated build and deployment, cost measurement, ISO/IEC 42001 | Core, small (day 5) |
| Infrastructure as code, cloud deployment | Stretch |
| Contained environment for running code | Not needed |

## 13. Principal risks

1. **Too much for the time.** Build the full path for payment queries first, then rent changes,
   then health. If day 3 runs over, the Health agent can ship drafting replies only, with
   `propose_change` added later.
2. **No way to tell whether it works.** Write the dataset, answer key and measurement script before
   any agents.
3. **Results vary between runs.** Run each case several times and report rates.
4. **Framework and model features don't line up.** LangChain may not pass every Opus 5.5 option,
   and some structured-output modes force a tool, which Opus 5.5 rejects. Response: the day 1
   spike; if a feature can't be reached, call that one agent with the Anthropic SDK inside its
   LangGraph node.
5. **Health data.** Health messages contain special category data, and the Health agent reads them.
   Store only statuses and dates, never conditions; keep conditions out of summaries and drafts;
   leave health fields out of triage; keep health details out of `agent_runs` and `audit_log` (they
   hold IDs and tool names, not record contents), and record the decision in `docs/iso42001.md`.
6. **Poor retrieval makes good agents give wrong answers.** Measure retrieval on its own from
   day 3, and tune chunk size, `k` and the hybrid option against the hit rate.

## 14. Open decisions

1. ~~Interface~~ **Decided:** server-rendered Jinja templates with the GOV.UK Design System
   (GOV.UK Frontend 6.3.0 and `govuk-frontend-jinja` 4.1.0), without GOV.UK branding (section 8).
2. ~~Retrieval~~ **Decided:** the Guidance agent is a RAG agent using ChromaDB and
   `all-MiniLM-L6-v2` embeddings, as in the course (section 5a). Hybrid search **decided on day 3:**
   vector plus BM25 keyword scores, because vector search alone found the right chunk for 82% of
   questions (27/33) and hybrid for 91% (30/33), against a 90% target.
3. ~~Guidance text~~ **Decided:** published GOV.UK guidance (section 5a). Still open: the calculator
   must now follow the same rules, or the guidance agent will cite figures the reviewer rejects.
   That means two LCWRA rates (£429.80 / £217.26, chosen by `lcwra_rate`), the work allowance (£427
   with housing costs, £710 without) and the 55% taper. Either model these, or restrict the
   synthetic claimants to cases the simple calculator gets right.
