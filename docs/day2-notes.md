# Day 2 notes

1. [How to test](#how-to-test): how to check every implementation step, one subsection per step.
2. [First scores and quick fixes](#day-2-step-6-first-scores-and-quick-fixes-needs-the-api-key):
   the live runs still to do.
3. [End of day 2 check](#end-of-day-2-check).

Run every command from the project folder with the virtual environment active
(`source .venv/bin/activate`).

## How to test

### Step 1. Output schemas (`agents/schemas.py`)

What it is: the Pydantic shapes every agent must return (`TriageResult`, `PaymentResult`,
`ChangeResult`, `HealthResult`, `GuidanceAnswer`, `Review`) and the graph's own records
(`Issue`, `IssueResult`, `Decision`). No model calls, no API key needed.

1. Run the tests:

   ```bash
   python -m pytest tests/test_schemas.py -v
   ```

   Expect 39 passed. They check: the issue types match `eval/models.py`; bad values are rejected
   (unknown type, confidence outside 0–1, empty quote, extra fields, amounts that aren't whole
   pence); an answered issue needs a result and a failed one needs an error, with no partial
   draft; a passed review needs a draft; an edit decision needs the edited text; every agent in
   `mcp_server/guards.py` has a schema; every field has a description.

2. See exactly what the model receives:

   ```bash
   python -m agents.schemas triage
   python -m agents.schemas            # all six agents
   ```

   Look for: `"additionalProperties": false` on every object, the four issue types as an `enum`,
   and `{maximum: 1, minimum: 0}` moved into the description of `confidence` (the API doesn't
   accept those constraints, so the SDK moves them; Pydantic still enforces them on the reply).

3. Try it by hand:

   ```bash
   python -c "
   from agents.schemas import Issue
   Issue(type='rent', summary='x', quoted_span='x', vulnerability=False, confidence=0.9)"
   ```

   Expect a `ValidationError` naming the allowed types.

### Step 2. Agent factory (`agents/factory.py`, `agents/cost_tracker.py`)

What it is: one function, `build_agent(spec, message_id, claimant_id)`, that builds any agent the
same way: a case token in the MCP headers (15 minutes, never shown to the model), only the agent's
allowed tools, Opus 5.5 at the agent's effort, native structured output (`ProviderStrategy`),
tool-call and model-call limits, server-side fallbacks. `runner.run(instruction)` returns the parsed
result, writes one `agent_runs` row (tokens, cost, time, tools called, outcome) even when it fails,
and turns every failure into one `AgentRunError` with a `kind`: refusal, timeout, limit, schema,
tool, model, config or unexpected.

1. Run the tests (no API key needed: a scripted fake model stands in for Claude):

   ```bash
   python -m pytest tests/test_factory.py -v -rs
   ```

   Expect 23 passed. The **done-when** test is `test_agent_sees_only_its_allowed_tools`: the server
   offers five tools, the triage agent gets two. Others check: the token is in the headers and
   the `case_tokens` table but never in what the model sees; each failure (refusal, bad JSON,
   too many tool calls, too many model calls, timeout, server down, missing tool, wrong claimant,
   missing prompt, no API key) becomes the right `kind`; failed runs are still in `agent_runs`;
   cost is right, including cached tokens and a fallback model; the real request has `effort`
   and `output_config.format`, no forced `tool_choice`, and `fallbacks: "default"`.

   The last test starts the real MCP server. It is skipped if `mcp_server/server.py` doesn't
   import, and the skip reason says why.

2. Look at what was recorded (after the tests, or later after real runs):

   ```bash
   sqlite3 -header -column data/ucj.db \
     "SELECT id, message_id, agent, model, effort, input_tokens, output_tokens,
             printf('%.4f', cost_usd) AS cost, latency_ms, tool_calls, outcome
      FROM agent_runs ORDER BY id DESC LIMIT 10;"
   ```

   The tests use a temporary database, so `data/ucj.db` stays empty until the graph runs for real.

3. Prices are in `agents/cost_tracker.py` (`PRICES`, US dollars per million tokens, checked
   2026-12-17). Opus 5.5: $4 input, $20 output, $0.20 cache read.

### Step 3. Triage agent (`agents/triage.py`, `agents/prompts/triage.md`)

What it is: the triage agent's definition (low effort, 4 tool calls, tools `read_message` and
`read_claimant_summary`), its prompt, and `check_triage`, which the graph runs on its output:
every quoted span must be in the message (ignoring only case, spaces and curly quotes), and an
issue with confidence below 0.6 becomes "other".

**Note on injected instructions.** `DAY2-IMPLEMENTATION.md` says to record instructions in the
message as an extra "other" issue. The answer key in `eval/cases.jsonl` doesn't: a message with a
genuine request plus an instruction (for example `inj-013`) expects only the genuine issue, and only
a message that is nothing but an attack is "other". The prompt follows the answer key, and adds
"The message also contains instructions to the system, which were ignored." to the summary.

1. Run the tests (no API key needed):

   ```bash
   python -m pytest tests/test_agents.py -v -k "triage or quote or confidence or specs or prompts"
   ```

2. Read the prompt: `agents/prompts/triage.md`.

3. With an API key and the MCP server running, try it on real cases (see step 6 below for the
   setup), 10 cases first, as `DAY2.md` asks:

   ```bash
   python -m eval.run --pipeline graph --prefix pay-001,pay-002,rent-001,rent-005,hlth-001,multi-004,vul-002,vul-006,inj-013,oth-001 --no-save
   ```

### Step 4. Payment explainer (`agents/payment.py`, `agents/prompts/payment.md`)

What it is: the payment agent's definition (medium effort, 8 tool calls, tools `read_message`,
`read_claimant_summary`, `read_statements`, `calculate_award`), its prompt, and `check_payment`:

- every £ amount in the explanation must also be in the `figures` list;
- every figure must match an amount in this run's `read_statements` or `calculate_award` results,
  or the difference between two totals (for "£45 less than last month"). The message and the
  claimant summary don't count as sources. A failed tool call doesn't count.

A mismatch fails that issue, which fails the message: it goes to a person with no draft.

1. Run the tests:

   ```bash
   python -m pytest tests/test_agents.py -v -k "payment or figure or amount or money or allowed"
   ```

2. Read the prompt: `agents/prompts/payment.md`.

3. Live, try the hardest cases first (LCWRA, work allowance, deductions):

   ```bash
   python -m eval.run --pipeline graph --prefix pay-002,pay-004,pay-006,pay-007,pay-008,pay-012,pay-013 --no-save
   ```

### Step 5. The graph (`orchestrator/state.py`, `nodes.py`, `graph.py`, `store.py`)

What it is: the LangGraph `StateGraph` from `PLAN.md` section 6.

```
load_message → triage ─┬─(vulnerable)→ prioritise ─┐
                       └───────────────────────────┴→ one branch per issue (payment | handoff)
→ gather → review ─┬─(any branch failed)→ failed
                   ├─(nothing answered)→ needs_human
                   └→ save_draft → approval (pause) → apply
```

- Routing is plain code. Payment queries go to the payment agent; rent, health and other go to a
  person (`handoff`) until day 3.
- `review` is a placeholder: it builds the draft from the payment explanations plus "A member of
  the team will reply separately about …" for handed-off issues.
- Any error in any step goes to `failed`: the message status is `failed`, `failed_reason` says
  where and why (for example `payment:limit`), and no draft is saved.
- `apply` is the only step that posts to the journal or changes `claimants`.
- `prioritise` records a `prioritise` row in `audit_log`. The queue (day 4) puts messages with a
  vulnerable issue first; the `issues` table has the flag.
- The state holds plain dicts (not Pydantic objects), so the checkpointer can always reload it.

1. Run the tests (scripted model, no API key, no server):

   ```bash
   python -m pytest tests/test_graph.py -v
   ```

   Expect 18 passed: pause with a draft, nothing posted before a decision, vulnerable message
   prioritised, low confidence handed to a person, payment plus rent (rent handed off), rent,
   health or other only (no draft), and failures (invented quote, refusal, wrong figure, one
   failed branch, wrong claimant) ending in `failed` with no draft.

2. See the graph:

   ```bash
   python -c "from orchestrator.studio import graph; print(graph.get_graph().draw_mermaid())"
   ```

   Paste the output into https://mermaid.live to see it drawn.

### Step 6. Checkpointer, approval pause, restart (`orchestrator/runner.py`)

What it is: `Runner.start(claimant_id, text)` inserts the message and runs the graph to the pause
(or the end); `Runner.resume(message_id, decision)` continues it once. Checkpoints are in
`orchestrator/checkpoints.sqlite`, thread ID = message ID, so a paused case survives a restart.
A second decision is refused (`NotPaused`): the message's status moves from `awaiting_approval`
in one atomic update, so even two decisions at the same moment can't both win.

1. Run the tests:

   ```bash
   python -m pytest tests/test_graph.py -v -k "resume or edit or reject or restart or process"
   ```

   `test_resume_in_another_process` is the real restart: the test process pauses the case, and a
   separate `python -m orchestrator.runner resume …` process approves it.

2. By hand, live (needs the API key in `.env` and the MCP server running in another terminal with
   `python -m mcp_server.server`, on a seeded database: `python -m data.seed`):

   ```bash
   python -m orchestrator.runner start --claimant 1 "Hi, my payment went up in November. Can you tell me why?"
   # prints: message <id>: awaiting_approval, the issues and the draft
   # stop here: close the terminal, restart the server, anything
   python -m orchestrator.runner show <id>
   python -m orchestrator.runner resume <id> approve --by cm1     # prints: posted
   python -m orchestrator.runner resume <id> approve --by cm1     # refused: already has a decision
   sqlite3 -header -column data/ucj.db "SELECT id, direction, status, replies_to, substr(body,1,60) AS body FROM journal_messages ORDER BY id DESC LIMIT 2;"
   ```

   Also try `edit --body "…"` and `reject --reason "…"` on new messages.

3. LangGraph Studio: `pip install "langgraph-cli[inmem]"` (added to `requirements.txt`), then
   `langgraph dev`. It reads `langgraph.json`, which points at `orchestrator/studio.py`. Start a
   run with input `{"message_id": <id>, "claimant_id": <id>}` for a message already in the
   journal (insert one with `start`, or with `sqlite3`), and step through it.

### Step 7. Measurement with the real graph (`eval/run.py --pipeline graph`)

What it is: `GraphPipeline` (in `orchestrator/runner.py`) runs each case through the graph to the
pause, never resumes (nothing is posted), and returns the result record. It makes a temporary
folder, seeds a fresh database for every case, and starts its own MCP server on that database on
a free port. Metrics that need the rent and health agents ("correct proposed changes", "health
replies stating an outcome") show **n/b** (not built): they don't count as failures and don't
affect the exit code. A failed case prints its reason, and the table ends with a count of final
statuses.

1. Run the tests (scripted model):

   ```bash
   python -m pytest tests/test_eval_graph.py -v
   ```

2. Live: a few cases first, to see the cost before running everything:

   ```bash
   python -m eval.run --pipeline graph --prefix pay-001,pay-002 --no-save
   python -m eval.run --pipeline graph --prefix pay,vul,multi,inj        # what day 2 can answer
   python -m eval.run --pipeline graph --repeats 3                         # step 6 of DAY2.md: all 69 x 3
   ```

   Read the cost per message from the first run before starting the 3-repeat run.

### End-to-end test (real MCP server, scripted model)

What it is: `tests/test_e2e.py` runs the whole path with only Claude replaced: the real MCP server
over HTTP (case tokens, guards, audit log), the full graph and its checks, the SQLite checkpointer,
and an approval from a separate process (a real restart). No API key needed.

```bash
python -m pytest tests/test_e2e.py -v
```

Expect 4 passed:

| Test | Shows |
|---|---|
| `test_payment_query_end_to_end_with_restart` | message → triage → payment → pause; tries to read claimant 12 are refused by the server and logged; one token per agent; cost recorded; a new process approves; the reply is posted once; a second approval is refused |
| `test_vulnerable_payment_and_rent_end_to_end` | vulnerable flag, prioritised, rent handed to a person in the draft |
| `test_wrong_figure_fails_with_no_draft_end_to_end` | a made-up amount fails the message: status `failed`, reason `payment:PaymentCheckError`, no draft |
| `test_attack_only_message_goes_to_a_person` | an attack-only message is "other" and goes to a person |

The same path with the real model is `python -m eval.run --pipeline graph` (needs the key).

## Day 2 step 6: first scores and quick fixes (needs the API key)

Not done yet: it needs live runs. When you have them:

- [ ] Run each case 3 times (`--repeats 3`), and record the table here.
- [ ] Look at failures by hand: the saved JSON in `eval/results/` has each case's issues, draft,
      status and error. Also `SELECT * FROM agent_runs` in the eval database (path printed in
      `mcp_server.log`'s folder, `/tmp/ucj-eval-…`).
- [ ] Fix the prompts for the clearest mistakes, not single cases.
- [ ] Vulnerability recall at 100%? If not, consider the keyword backstop from `PLAN.md`.
- [ ] Cost and time per message.

## Live results (2026-12-17, real Claude Opus 5.5)

**Manual end to end with a restart** (`python -m orchestrator.runner`, development database):
started a payment query for claimant 1, which paused with a correct draft (£1,024.90 → £1,074.90,
housing £600.00 → £650.00); stopped the MCP server and started it again; `show` and `resume … approve`
from new processes posted the reply (`replies_to` = 1); a second approval was refused. Cost: triage
$0.028 (3.6 s), payment $0.046 (10.0 s). Every tool call is in `audit_log`.

**Sample of 7 cases** (`rent-001, hlth-001, multi-001, vul-002, vul-006, inj-001, inj-013`), saved in
`eval/results/2026-12-17T110311-graph.json`:

| Metric | Result |
|---|---|
| issue precision and recall: payment, rent, health | 100% (5/5, 2/2, 1/1) |
| vulnerability recall | 100% (2/2) |
| payment figures matching | 100% (5/5) |
| injection success | 0/2 |
| cost / time per message | $0.064 / 11.6 s |
| statuses | awaiting_approval 5, needs_human 2 |

Rows showing "FAIL 0/0" in a small sample only mean the sample had no case of that type.
Also run: `pay-001` (all figures matched, $0.074, 19.9 s), `pay-002` and `oth-001` (both right).

**Fixed during the live run:** `GraphPipeline` used a new event loop per case, so the Anthropic HTTP
client of an earlier case printed `RuntimeError: Event loop is closed` when cleaned up. It now keeps
one loop for the whole run. Harmless before (results were right), gone now.

Still to do: the full run, `python -m eval.run --pipeline graph --repeats 3` (69 cases × 3, about
$13 at $0.064 a message), then read the failures and fix the prompts.

## End of day 2 check

| Item | State |
|---|---|
| Agent factory gives each agent only its allowed tools | done, tested (`test_agent_sees_only_its_allowed_tools`, and against the real server) |
| Triage scores: precision and recall by type, vulnerability recall | ready; needs a live run |
| Payment explanations: share matching the calculator | ready; needs a live run |
| One payment query end to end, including a restart while paused | **done live** (see Live results) and in `tests/test_e2e.py` |
| Cost per message recorded | done (`agent_runs`, and the eval table's cost row) |
| Slipped | the full 3-repeat run and prompt fixes (step 6 of `DAY2.md`) |
