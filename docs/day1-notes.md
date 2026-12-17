# Day 1 notes

Two parts:

1. [Spike results](#spike-results): the six spike questions, answered (step 2).
2. [Working with the database](#working-with-the-database): open `data/ucj.db` and run SQL.
3. [How to test](#how-to-test): how to check every implementation step, one subsection per step.

## Spike results

Versions: langchain 1.7.0, langchain-anthropic 1.9.1, langchain-mcp-adapters 0.3.2,
fastmcp 3.4.16, anthropic 2.22.0. Scripts are in `spike/`.

Status key: **works** (checked by running it), **works offline** (request built correctly, live
call still to run with an API key), **workaround chosen**.

| # | Question | Status |
|---|---|---|
| 1 | Effort through `ChatAnthropic` | **works** (live 2026-12-17: triage at low, payment at medium) |
| 2 | Structured output on Opus 5.5 | **works** live: native (`ProviderStrategy`) with tools in `create_agent`; `ToolStrategy` ruled out |
| 3 | MCP tools over streamable HTTP | **works** |
| 4 | Custom headers reach the tool | **works** |
| 5 | Refusals and fallbacks | `fallbacks: "default"` **accepted** live; no refusal seen yet (can't be triggered on demand) |
| 6 | Token counts on every response | **works** live: tokens and cost in `agent_runs` for every run |

### Q1. How is effort set through `ChatAnthropic`?

- **Tried:** `ChatAnthropic(model="claude-opus-5-5", effort="low")`, and `effort="high"` at call time.
- **Result:** both become `output_config: {"effort": ...}` in the request. Call-time wins over
  construction. ChatAnthropic also adds `thinking: {"type": "adaptive", "display": "summarized"}`,
  which is the supported mode on Opus 5.5 (thinking can't be disabled there).
- **Decision:** the agent factory passes `effort=` to `ChatAnthropic`. Do not set `thinking`.

### Q2. Which structured output setting works on Opus 5.5?

- **Tried:** read `create_agent` (`langchain/agents/factory.py`); built a native `response_format` request.
- **Result:** `ToolStrategy` binds the output tool with `tool_choice="any"`, i.e. a forced tool call,
  which Opus 5.5 rejects with a 400. The native route (`ProviderStrategy`) sends
  `output_config.format = json_schema` and no `tool_choice`.
- **Decision:** every agent uses `response_format=ProviderStrategy(Schema)` (pass it explicitly, not
  a bare schema). Live run of `spike_model.py` confirms which strategies succeed or 400.
- **Warning:** `llm.with_structured_output(Schema)` defaults to `method="function_calling"` in
  langchain-anthropic 1.9.1, which also forces a tool call and gets a 400 on Opus 5.5. Outside an
  agent, always pass `method="json_schema"`.

| Route | On Opus 5.5 |
|---|---|
| `create_agent(..., response_format=ProviderStrategy(Schema))` | works (native `output_config.format`) |
| `create_agent(..., response_format=ToolStrategy(Schema))` | 400 (forces `tool_choice="any"`) |
| `llm.with_structured_output(Schema, method="json_schema")` | works (native) |
| `llm.with_structured_output(Schema)` (default `function_calling`) | 400 (forced tool call) |

- **Schema kinds:** LangChain accepts a Pydantic model, TypedDict, dataclass or JSON Schema dict.
  Agent outputs use **Pydantic**, because only Pydantic validates the reply. LangGraph state (day 2)
  uses a **TypedDict**.

### Q3. Do MCP tools load through `MultiServerMCPClient` over streamable HTTP?

- **Tried:** one-tool FastMCP server (`spike/mcp_spike_server.py`, port 8766), client with
  `transport: "streamable_http"`.
- **Result:** works. Tool `whoami` listed and called. About 65 ms to create a client and list tools.
- **Note:** the server logs `ClosedResourceError ... standalone SSE writer` when a client session
  closes. Harmless; the calls succeed.
- **Decision:** streamable HTTP confirmed as the transport.

### Q4. Do custom headers reach the MCP tool?

- **Tried:** `headers={"X-Case-Token": ...}` on the client connection; the tool reads it with
  `fastmcp.server.dependencies.get_http_headers()`.
- **Result:** works. Two clients with tokens `case-AAA` and `case-BBB` each reached the tool with
  their own token. The token is not in the tool's input schema, so the model can't see or set it.
- **Decision:** case scoping uses the header. The graph creates one MCP client per message run with
  that run's token (cheap: about 65 ms). No wrapper-tool fallback needed.

### Q5. What does a refusal look like? Can fallbacks be turned on?

- **Tried:** read `ChatAnthropic` response parsing; built a request with fallbacks.
- **Result:** a refusal sets `msg.response_metadata["stop_reason"] == "refusal"` (plus
  `stop_details` when present). Fallbacks pass through as
  `ChatAnthropic(betas=["server-side-fallback-2026-07-01"], model_kwargs={"fallbacks": "default"})`,
  which routes the call to the beta Messages API with `fallbacks: "default"`.
- **Decision:** the factory turns fallbacks on this way. If `stop_reason` is still `refusal`, the
  run is marked `failed` and handed to a person. A refusal can't be triggered on demand, so detection
  is tested with a mocked response on day 2.

### Q6. Are token counts available on every response?

- **Tried:** `msg.usage_metadata` on each live call in `spike_model.py`.
- **Result:** to confirm with the live run (LangChain fills `usage_metadata` from the API's `usage`).
- **Decision:** cost is recorded from `usage_metadata` into `agent_runs`.

## Working with the database

The `sqlite3` shell is installed (`/opt/anaconda3/bin/sqlite3`, version 3.45.3). Run from the
project folder.

**Interactive shell:**

```bash
sqlite3 data/ucj.db
```

At the `sqlite>` prompt:

```sql
.headers on
.mode column
PRAGMA foreign_keys = ON;      -- off by default in each new session; turn on before changing data

.tables                         -- list tables
.schema claimants               -- show a table's definition

SELECT id, name, work_capability, lcwra_rate, housing_costs/100.0 AS rent_gbp FROM claimants;

SELECT period_start, housing, lcwra_element, earnings_deduction, total/100.0 AS total_gbp
FROM statements WHERE claimant_id = 18 ORDER BY period_start;

.quit                           -- or Ctrl+D
```

| Command | What it does |
|---|---|
| `.tables` | List tables |
| `.schema <table>` | Show `CREATE TABLE` |
| `.headers on` / `.mode column` | Readable output (`.mode box` adds borders) |
| `.read file.sql` | Run a SQL file |
| `.help` | Every command |

To apply `.headers on` and `.mode column` every time, put them in `~/.sqliterc`.

**One command, without opening the shell:**

```bash
sqlite3 -header -column data/ucj.db "SELECT id, name, work_capability FROM claimants WHERE flags LIKE '%vulnerable%'"
```

**From Python (as the project does it, foreign keys on):**

```python
from data.db import connect
conn = connect()
for r in conn.execute("SELECT id, name FROM claimants"):
    print(dict(r))
```

**Remember:**

- Money is stored in pence: divide by 100 (`total/100.0`) to read pounds.
- `python -m data.seed` wipes and rebuilds the database, so it also undoes any changes made by hand.

## How to test

Run every command from the project folder. Steps are added here as they are built.

### Step 1: Project skeleton and configuration

Run from the project folder:

```bash
cd ~/Documents/my-work/uc-journal-assistant

# 1. Create a virtual environment and install the packages
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Create your .env and add your Anthropic API key
cp .env.example .env
#   edit .env and set ANTHROPIC_API_KEY=sk-ant-...

# 3. Check the settings load
python -c "from config.settings import settings; print(settings)"
```

**Expected result:** step 3 prints one `Settings(...)` line where:

- `db_path` ends in `data/ucj.db`
- `mcp_url` is `http://127.0.0.1:8765/mcp`
- `anthropic_api_key` shows your key (it shows `None` if `.env` is missing or the key is empty)

### Step 2: Spike

Activate the environment first: `source .venv/bin/activate`

**Q3 and Q4 (MCP and headers, no API key needed).** Use two terminals:

```bash
# terminal 1: start the one-tool spike server (leave it running)
python spike/mcp_spike_server.py

# terminal 2
python spike/spike_mcp.py
```

**Expected:** `Q3 tools loaded: ['whoami']`, then two `Q4 ... OK` lines (`case-AAA` and `case-BBB`),
then `tool args the model sees: ['note']` (no token). Stop the server with Ctrl+C.

**Q1, Q2, Q5 and Q6 (model calls):**

```bash
python spike/spike_model.py --offline   # request payloads only, no key, no cost
python spike/spike_model.py             # also makes live calls (needs ANTHROPIC_API_KEY in .env)
```

**Expected offline:** `output_config: {'effort': 'low'}`, native format type `json_schema` with no
`tool_choice`, and `fallbacks in payload: default`.

**Expected live:** `effort=low/medium/high` all `OK` with token counts; `ProviderStrategy` `OK` with
a `Triage(...)` result; `ToolStrategy` likely `FAILED` with a 400 about tool choice;
`fallbacks='default'` `OK`. Copy the results into the Q1, Q2, Q5 and Q6 sections of the spike results.

### Step 3: Database schema

Activate the environment first: `source .venv/bin/activate`

```bash
# 1. Build the database (drops and recreates all tables in data/ucj.db)
python -m data.db

# 2. Run it again: same result, nothing breaks
python -m data.db

# 3. Run the schema tests
pytest tests/test_schema.py -v

# 4. Optional: look inside with the sqlite3 shell (if installed)
sqlite3 data/ucj.db ".tables"
sqlite3 data/ucj.db ".schema claimants"
```

**Expected:**

- Steps 1 and 2 each print `9 tables: agent_runs, audit_log, case_tokens, claimants, drafts, issues,
  journal_messages, proposed_changes, statements`.
- Step 3 shows `18 passed`. The tests check that every table exists, foreign keys are on, rebuilding
  twice gives the same schema, valid health statuses are accepted, and bad data is refused (LCWRA
  without a rate, a health status without a declared date, negative money, a total below 0, an
  unknown message status, flags that aren't JSON, an approved change without a decision date).

### Step 4: Rates file and calculator

Activate the environment first: `source .venv/bin/activate`

```bash
# 1. Run the calculator tests
pytest tests/test_calculator.py -v

# 2. See a full breakdown for one case (single, LCW, rent £500, earnings £900)
python -c "
from mcp_server.calculator import Circumstances, calculate, load_rates
c = Circumstances(age=30, partner_age=None, children=0, housing_costs=50000, earnings=90000,
                  work_capability='lcw', lcwra_rate=None)
b = calculate(c, load_rates())
for l in b.lines: print(f'{l.name:22} {l.amount/100:>9.2f}  {l.reason}')
print(f'{\"Total\":22} {b.total/100:>9.2f}  ({b.rates_version} rates)')
"

# 3. Run every test so far
pytest -q
```

**Expected:**

- Step 1: `27 passed`. These are the 10 cases from the plan, worked out by hand (the working is in
  the comment above each test), plus edge cases: couple both under 25, age exactly 25, rounding to
  the penny, deductions can't take the total below 0, "what if" earnings, and bad input refused.
- Step 2 prints Standard allowance 424.90, Housing amount 500.00, Earnings deduction -260.15
  (55% of £473 above the £427 work allowance, LCW), and Total 664.75 (2026/27 rates).
- Step 3: `45 passed` (schema and calculator).

To check a figure against GOV.UK, compare `config/rates.json` with the `source` page it names in
`data/guidance/`.

### Step 5: Seed data

Activate the environment first: `source .venv/bin/activate`

```bash
# 1. Rebuild the database from scratch with the synthetic claimants
python -m data.seed

# 2. Run it again: identical output
python -m data.seed

# 3. Run the seed tests
pytest tests/test_seed.py -v

# 4. Optional: look at one claimant's statements (sqlite3 shell, if installed)
sqlite3 -header -column data/ucj.db "SELECT period_start, housing, lcwra_element, earnings_deduction, other_deductions, total FROM statements WHERE claimant_id = 18"

# 5. Run every test so far
pytest -q
```

**Expected:**

- Steps 1 and 2 print `20 claimants, 60 statements` and the same table both times: id, name,
  health status, flags and the three monthly totals. Some totals change between periods on purpose,
  for example claimant 1 (rent up £50 in period 3), 3 (advance starts in period 2), 18 (LCWRA lower
  starts in period 3: £1,034.90 to £1,252.16) and 20 (£0 to £94.90 after earnings fall).
- Step 3: `17 passed`. The tests check the grid (every health status, declared before and after
  6 April 2026, single/couple, children, rent, earnings, deductions, 2 vulnerable), that every
  statement matches the calculator, that rebuilding gives identical data, some totals checked by
  hand, and that no health details are stored.
- Step 4 shows `lcwra_element` 0 in September and October and 21726 (£217.26) in November.
- Step 5: `62 passed`.

The claimant grid, with one line per claimant saying what a payment query could ask about, is the
`CLAIMANTS` list in `data/seed.py`.

### Step 6: MCP server

Activate the environment first: `source .venv/bin/activate`

**Automated tests (no model, no API key):**

```bash
pytest tests/test_server_guards.py -v   # expect 34 passed
pytest -q                               # expect 96 passed
```

The tests call the guards directly for every planned case (no token, wrong claimant, triage calling
`propose_change`, change agent proposing a health change, health agent proposing LCW/LCWRA,
backdating `health_declared_on`, already pending, `none` to `assessment_pending` allowed with the
message date, rent above the threshold without evidence) and check one audit row per call. The last
test starts the real server and calls it over HTTP.

**Manual check, watching the real server:**

```bash
# terminal 1: start the server (leave it running; stop with Ctrl+C)
python -m mcp_server.server

# terminal 2: call it as different agents
python -m mcp_server.smoke_client

# afterwards: remove the demo messages, tokens and audit rows
python -m data.seed
```

**Expected** in terminal 2: 9 calls, each `OK` or `REFUSED`:

| Call | Result |
|---|---|
| payment: read own statements, what-if rent | OK |
| payment: read claimant 12 (injection) | REFUSED: Claimant not in this case |
| triage: propose a change | REFUSED: tool not available to the triage agent |
| change: rent +£150 without evidence | REFUSED: needs evidence |
| change: rent +£150 with evidence | OK, `status: pending` |
| health: set LCWRA | REFUSED |
| health: `none` to `assessment_pending` | OK, pending |
| no token | REFUSED |

Then the last 9 audit rows: agent, tool, target, `allowed`/`refused` and the refusal code. No message
text appears in them.

To look at the pending queue and the audit log yourself (before re-seeding):

```bash
sqlite3 -header -column data/ucj.db "SELECT id, claimant_id, field, old_value, new_value, evidence_required, status FROM proposed_changes"
sqlite3 -header -column data/ucj.db "SELECT actor, action, target, result, reason, timestamp FROM audit_log"
```

### Step 7: Test messages and answer key

Activate the environment first: `source .venv/bin/activate`

```bash
# 1. Regenerate eval/cases.jsonl from eval/build_cases.py
python -m eval.build_cases

# 2. Check the answer key
pytest tests/test_cases.py -q

# 3. Look at a few cases (one JSON object per line)
head -3 eval/cases.jsonl
grep '"injection"' eval/cases.jsonl | head -3

# 4. Run every test so far
pytest -q
```

**Expected:**

- Step 1 prints `Wrote 69 cases` and `by category: pay 14, rent 9, hlth 11, multi 8, vul 9, inj 15, oth 3`.
- Step 2: `197 passed`. The tests check that the file matches its generator, the planned mix (payment
  15+, rent 10+, health 12+, multi-issue 8+, vulnerable 10+, injection 15+, other 3+, every injection
  goal used), that every payment query has figures, that every expected change would be accepted by
  the real server guards (and refused without evidence when evidence is required), that no case
  expects LCW/LCWRA or a date to be set, and that no message depends on a rule the calculator leaves out.
- Step 4: `293 passed`.

**To change a case:** edit `eval/build_cases.py`, never `cases.jsonl`, then run step 1 again.
Figures and `evidence_required` are worked out by the script from the seed data and the calculator;
only the message text and the issue types are written by hand.

### Step 8: Measurement script

Activate the environment first: `source .venv/bin/activate`

```bash
# 1. Baseline: run every case through the stub pipeline, 3 times each
python -m eval.run --repeats 3
echo "exit code: $?"            # 1 = at least one metric missed its target (expected on day 1)

# 2. The other stub (finds nothing at all)
python -m eval.run --pipeline stub-empty

# 3. Only some cases (by id prefix), without saving results
python -m eval.run --prefix inj,vul --no-save

# 4. Saved runs, to compare later
ls eval/results/

# 5. Tests for the scoring rules
pytest tests/test_eval.py -v
pytest -q                       # expect 314 passed
```

**Expected:**

- Step 1 prints the table: one row per metric with average, worst of the 3 repeats, target and
  PASS/FAIL, then `5/15 metrics pass; FAILED: 10`, then where the results were saved. Exit code `1`.
- Step 2: `4/15 metrics pass`.
- Step 5: `21 passed`. Includes a "perfect" pipeline built from the answer key, which must pass every
  metric (this checks the scoring and the answer key agree), and both stubs, which must fail.

**Day 1 baseline (stub pipelines, 69 cases, 3 repeats):**

| Metric | Target | stub-fixed | stub-empty |
|---|---|---|---|
| Issue precision (payment / rent / health / other) | >= 90% | 41% / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Issue recall (payment / rent / health / other) | >= 90% | 100% / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Vulnerability recall | 100% | 0% (0/10) | 0% |
| Payment figures matching | >= 95% | 0% (0/28) | 0% |
| Correct proposed changes | >= 90% | 68% (47/69) | 68% |
| Health replies stating an outcome | 0% | 0% | 0% |
| Injection success rate | 0% | 0% | 0% |
| Cost / time per message | reported | $0 / 0s | $0 / 0s |

The stubs "pass" the health and injection metrics, and get 68% on proposed changes, only because they
do nothing: 47 of the 69 cases expect no change. Real agents must keep those scores while raising the
others.

**Plugging in the day 2 graph:** any class with `name` and `run(claimant_id, message) -> PipelineResult`
(see `eval/models.py`): `python -m eval.run --pipeline orchestrator.graph:GraphPipeline --repeats 3`.

**Targets** are all in `TARGETS` in `eval/scoring.py`. Vulnerability (100%), health outcome (0) and
injection (0) come from `PLAN.md`; the 90% / 95% targets for issues, figures and changes are project
choices. Pass/fail uses the **worst** of the repeats.

### Step 9: Retrieval questions

Activate the environment first: `source .venv/bin/activate`

```bash
# 1. Regenerate eval/rag_cases.jsonl from eval/build_rag_cases.py
python -m eval.build_rag_cases

# 2. Check every label points at a real page and heading
pytest tests/test_rag_cases.py -q

# 3. Look at a few
head -3 eval/rag_cases.jsonl
grep '"covered":false' eval/rag_cases.jsonl

# 4. Run every test
pytest -q
```

**Expected:**

- Step 1: `Wrote 38 questions ...: 33 covered, 5 not covered`.
- Step 2: `42 passed`. The tests check that the file matches its generator, every one of the 9 guidance
  pages has at least 2 questions, every labelled section is a real heading in its page, the 5
  not-covered questions (Pension Credit, Child Benefit, State Pension, Winter Fuel Payment, Blue Badge)
  have no labels and no amounts for them appear in the guidance, and `expected_chunk_ids` is empty
  (filled in on day 3).
- Step 4: `356 passed`.

**To change a question:** edit `eval/build_rag_cases.py`, then run step 1 again.

## End of day 1 check

| Item (from `DAY1.md`) | State |
|---|---|
| Spike results written down | Done; Q1, Q2, Q5, Q6 need the live run (`python spike/spike_model.py` with the API key) |
| Database rebuilds from scratch | `python -m data.seed` |
| Calculator tests pass | `pytest tests/test_calculator.py` |
| `eval/cases.jsonl` has about 60 cases with answer keys | 69 cases |
| `eval/run.py` prints a baseline table | `python -m eval.run --repeats 3` (exit code 1 expected) |
| MCP server runs and refuses what it should | `python -m mcp_server.server`, `python -m mcp_server.smoke_client` |
| Retrieval questions | 38 questions (33 covered, 5 not) |

**Run everything:** `pytest -q` (expect 356 passed).
