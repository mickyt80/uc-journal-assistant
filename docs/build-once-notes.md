# Build once: notes and how to test

The change in `BUILD-ONCE-PLAN.md`: the six agents are built once and shared by every message, and
the graph is compiled once in the API. The case token is still one per agent per message run (15
minutes, never seen by the model). It is now passed in each run's `RunContext`, and an MCP tool call
interceptor adds it to the headers of every call.

All steps were done in one go on 2026-12-18. Commands run from the project folder with the virtual
environment active.

## Step 0: baseline

```bash
python -m pytest -q
```

Before the change: **549 passed**.

Build cost before, from a timing script against a local MCP server with a scripted model (no API
cost): a per-step `build_agent` took a median of **31 ms** (max 318 ms, the first, cold build) over
20 builds. This covers the case token, the MCP `list_tools` request and `create_agent`.

## Step 1: spike

```bash
python spike/spike_interceptor.py
```

It starts the spike echo server itself (`spike/mcp_spike_server.py`, port 8766). Expected:

```
A  runtime.context reaches the interceptor: types seen ['Ctx'], token echoed 'case-A0'  OK
B  100 concurrent runs on one agent: 0 token mix-ups (... ms per run)  OK
C  no context: HTTP calls made 0  OK
D  the agent got: exception PermissionError: no case token in the run context
```

What it showed:

- The interceptor gets the object passed as `ainvoke(..., context=...)` as `request.runtime.context`.
- Two runs of one agent at the same time each send their own token.
- When the interceptor refuses, the agent gets an **exception** (the run ends), not an error tool
  result the model could work around.

## Step 2: `RunContext`, interceptor and `AgentPool` (`agents/factory.py`)

```bash
python -m pytest -q tests/test_factory.py
```

New tests:

| Test | Checks |
|---|---|
| `test_each_agent_built_once_and_tools_loaded_once` | 3 runs → 1 build, 1 tool load, 3 tokens, 3 `agent_runs` rows |
| `test_failed_build_is_retried` | MCP server down on the first try: the next run builds |
| `test_concurrent_runs_on_one_agent_keep_their_own_tokens` | 2 claimants × 20 rounds at the same time: each call's header token belongs to its own run |
| `test_interceptor_refuses_a_call_without_a_token` | No runtime, no context, empty token: refused, nothing sent |
| `test_run_context_never_prints_the_token` | `repr(RunContext)` hides the token |
| `test_token_in_headers_not_in_model_input` | The token is in the call's headers, not in what the model saw (kept from day 2, now through the interceptor) |

Unlike the plan, `build_agent` wasn't kept for a step: all the steps were done together, so it was
replaced in one go.

## Step 3: `ask_guidance` from the context (`agents/guidance.py`)

```bash
python -m pytest -q tests/test_guidance.py
```

- `ASK_GUIDANCE` is one tool for every agent. It reads `runtime.context.guidance`.
- The model sees exactly the same tool as before: name, description and the one `question`
  argument (`test_ask_guidance_schema_hides_the_runtime`).
- Each question still gets its own Guidance run, case token and `agent_runs` row; two questions
  build the Guidance agent once (`test_call_limit_and_one_build`).
- The tool's parameter is typed `ToolRuntime[RunContext]`. A bare `ToolRuntime` made pydantic warn
  on every call, because it expects a context of `None`.

## Step 4: the graph uses the pool (`orchestrator/nodes.py`)

```bash
python -m pytest -q tests/test_graph.py tests/test_graph_day3.py tests/test_failure_causes.py tests/test_e2e.py tests/test_build_once.py
```

- `Deps` holds the `AgentPool`; steps call `Deps.run(spec, message_id, claimant_id, instruction,
  guidance=...)` and use `outcome.tool_calls`. A failed run's tool calls come back on
  `AgentRunError.tool_calls`, so a failed change agent's proposals are still withdrawn.
- `tests/fakes.py`: `Scripts` now gives each agent one `RunScriptedModel` that hands out a script
  per run (runs are told apart by their first message's ID, so parallel branches keep their own).
- `tests/test_build_once.py`:
  - three messages → 6 agent runs, 2 agents built;
  - everything the callbacks receive (what a tracer such as LangSmith would record) in a run with a
    specialist, the guidance sub-agent and the reviewer: no case token, no `RunContext`;
  - four claimants' messages at the same time through one opened `Runner` and the **real MCP
    server**: all 8 tool calls allowed and audited against their own message and claimant.

The last test was checked against a broken interceptor (every call sent the last token issued): it
fails with refused calls in the audit log. So it would catch a token mix-up.

## Step 5: compile the graph once (`orchestrator/runner.py`, `api/main.py`)

```bash
python -m pytest -q tests/test_api.py tests/test_build_once.py
```

A `Runner` now works two ways:

- **opened** (`await runner.open()` / `close()`, or `async with Runner(...)`): the graph is compiled
  once and the checkpointer stays open. The API opens it in `lifespan` and closes it on shutdown.
  `test_opened_runner_compiles_the_graph_once` checks one compile for two messages and a `show`.
- **not opened**: each call compiles a graph and closes its checkpointer, as before. The CLI (one
  command per process), the eval (fresh database per case) and the tests use this.

Why two ways: the SQLite checkpointer (aiosqlite) runs a worker thread that is not a daemon thread.
A checkpointer left open when a CLI or test event loop ends could stop the process from exiting. So
only code with a clear start and end (the API) keeps it open.

To check by hand that a paused message survives a restart of the app: start the app, send a message
(`docs/how-to-run.md`), stop and restart the app once it is "Awaiting approval", then approve it on
the message page.

## Step 6: full check

```bash
python -m pytest -q          # 561 passed (549 before)
python -m eval.run           # stub pipeline: runs, free (its scores are the stub's fixed answer)
```

Build cost after, from the same kind of timing script: the first build of an agent takes about
**320 ms**; after that the per-run setup (get the built agent, issue the token) takes a median of
**1.1 ms** (max 1.9 ms) over 20 runs, against 31 ms before. Model calls take seconds, so this saves
little time per message; the reason for the change is the standard pattern, not speed.

Live runs (paid, run after approval on 2026-12-18):

- **Eval CI set** (`python -m eval.run --pipeline graph --ids eval/ci_cases.txt`, 18 cases once):
  **16 of 16 metrics pass**, no failures, every agent 100%. $0.23 and 30.5 s a message, against
  $0.21 and 31 s in the final measurement (`docs/results.md`). Saved in
  `eval/results/2026-12-18T134226-graph.json`.
- **Demo** (the five messages, through the app with its opened Runner): all five awaiting approval,
  the vulnerable one first; 25 agent runs, 25 different case tokens; no refused tool calls; the
  injection message only touched its own claimant and declined to share another claim. $1.38.

**Found during the demo:** `data.demo`'s reset deletes the checkpoint file. With the app now keeping
it open, a reset while the app runs leaves the app on the deleted file, which still holds the old
paused threads, and the reseeded message IDs start again at 1. For now: **stop the app, reset, then
start it again** (or `docker compose restart app` after `docker compose run --rm demo`).

## Step 7: documents

Updated: `docs/architecture.html`, `docs/agents.html`, `docs/how-to-run.md`, `docs/risks.md`,
`AI_LOG.md` (Instance 21) and the status at the top of `BUILD-ONCE-PLAN.md`.
