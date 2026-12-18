# Build once: agents and graph built at startup, not per step

**Status: implemented 2026-12-18**, all steps in one go. How to test each step, and the timings:
`docs/build-once-notes.md`. Differences from this plan:

- Step 2 didn't keep `build_agent` for a step: all steps were done together, so it was replaced at once.
- Step 5: a `Runner` keeps the checkpointer open only when opened (the API, in `lifespan`). The CLI,
  the eval and the tests use it one call at a time, as before, because aiosqlite's worker thread is
  not a daemon thread and a checkpointer left open could stop those processes from exiting.
- `ask_guidance`'s runtime is typed `ToolRuntime[RunContext]` (a bare `ToolRuntime` made pydantic warn).
- Step 6's paid runs (demo, eval CI set) wait for approval.

Today every graph step that needs an agent calls `build_agent`, which issues a case token, creates
an MCP client with the token in its headers, loads the tools and calls `create_agent`. The graph
is also compiled again on every run and resume (`Runner._graph()`). This plan changes that to the
usual LangGraph pattern: **build the six agents and compile the graph once, and pass what belongs
to one run (the case token, the message, the claimant) in at run time**.

The security design doesn't change: one case token per agent per message run, 15 minutes, never
shown to the model, checked by the MCP server on every call.

## Contents

1. What changes and what stays
2. Design
3. Build order (steps 0–7, each with how to test)
4. Risks
5. Files touched

## 1. What changes and what stays

| | Now | After |
|---|---|---|
| `create_agent` | Once per step (per issue for specialists, per question for guidance) | Once per agent type, the first time it's needed |
| MCP tool list (`list_tools`) | Loaded per step, with the token in the client headers | Loaded once, with no token |
| Case token | Made in `build_agent`, built into that agent's tools | Made per run, passed in the run's `context`, added to each MCP call by an interceptor |
| `ask_guidance` tool | A new tool object per specialist run (closure over a `GuidanceSession`) | One tool, which finds this run's `GuidanceSession` in the run's `context` |
| Tool calls of a run (`last_tool_calls`) | Kept on the `AgentRunner` object | Returned with the result of each run (a shared object can't hold per-run data) |
| Graph | Compiled, and checkpointer opened, on every run and resume | Compiled once when the `Runner` opens; checkpointer open for the `Runner`'s life |
| Server guards, audit log, `agent_runs` rows, code checks on results | — | Unchanged |

## 2. Design

### 2.1 The run context

A small dataclass in `agents/factory.py`, passed to every agent run:

```python
@dataclass(frozen=True)
class RunContext:
    token: str                              # this run's case token
    message_id: int
    claimant_id: int
    guidance: GuidanceSession | None = None # the ask_guidance state for this run, if the agent has the tool
```

`create_agent(..., context_schema=RunContext)` and `agent.ainvoke(input, config, context=ctx)`.
The context is not part of the graph state, so it is never checkpointed and the token never lands in
`checkpoints.sqlite`.

### 2.2 The token interceptor

`langchain-mcp-adapters` 0.3.2 (installed) supports tool call interceptors that may change the HTTP
headers of each call (`langchain_mcp_adapters/interceptors.py`). It opens a new MCP session per tool
call, with the base connection's headers merged with the interceptor's (`tools.py`, `execute_tool`).

```python
async def case_token_interceptor(request, handler):
    ctx = getattr(request.runtime, "context", None)
    if not isinstance(ctx, RunContext) or not ctx.token:
        raise AgentRunError("?", "config", "MCP call without a case token")   # fail closed
    return await handler(request.override(headers={TOKEN_HEADER: ctx.token}))
```

The base connection has **no** token header, so a call that somehow skips the interceptor reaches the
server without one and is refused (`no_token`) and audited. Two layers, both failing closed.

### 2.3 The agent pool

`AgentPool` (in `agents/factory.py`) replaces `build_agent`:

- `await pool.get(spec)`: builds the agent for that spec the first time (tools filtered to its
  allowlist, prompt, model, structured output, call limits) and keeps it. An `asyncio.Lock` stops two
  steps building the same agent at once. A failed build is not kept, so the next call tries again
  (for example when the MCP server wasn't up yet).
- `await pool.run(spec, message_id, claimant_id, instruction, guidance=None) -> RunOutcome`:
  checks the message is the claimant's, issues the token (`issue_case_token`, as now), builds the
  `RunContext`, runs the agent with a new `RunRecorder`, records the `agent_runs` row, and returns
  `RunOutcome(result, tool_calls)`. Errors become `AgentRunError` exactly as now (`_classify`).

The pool lives in `Deps`, so the API, CLI, eval and Studio all get it the same way. Building is lazy,
so `orchestrator/studio.py` (sync, at import) still works.

The timeout, recursion limit and refusal handling move from `AgentRunner._invoke` into `pool.run`
unchanged.

### 2.4 `ask_guidance`

One `ask_guidance` tool, built once, declared with a `runtime: ToolRuntime` parameter. It reads
`runtime.context.guidance` (the `GuidanceSession` the step created) and calls `session.ask(...)`.
`GuidanceSession` keeps what it does now (call count, sources, misses, `check_used`), but builds its
guidance runs through `pool.run(GUIDANCE, ...)`, so each question still gets its own token and its
own `agent_runs` row. The "fresh `contextvars.Context`" fix (AI_LOG issue 5) stays: the guidance
run's `context=` is passed explicitly, so it doesn't depend on context variables.

No session in the context means the agent was run without one: the tool returns an error result,
the same shape as the "already asked 3 questions" message.

### 2.5 The graph and the Runner

- `Runner` gets `async open()` / `close()` (and `async with Runner(...)`): open the
  `AsyncSqliteSaver` once, compile the graph once, keep both.
- `start`, `run_message`, `show`, `resume` use the stored graph.
- API: open the `Runner` in `lifespan` (`api/main.py:69`), close it on shutdown.
- CLI (`python -m orchestrator.runner`): `async with Runner(...)` around each command.
- Studio: unchanged (Studio brings its own checkpointer).
- Eval (`GraphPipeline`): **keeps a fresh `Runner` per case**, because each case re-seeds the database
  and deletes the checkpoint file, so message IDs (thread IDs) repeat. The agents are still shared
  across cases through `Deps`, which is the expensive part.

## 3. Build order

One step at a time, with a pause after each. Each step's how-to-test goes in
`docs/build-once-notes.md`. Run the full test suite after every step; it must stay green.

### Step 0: baseline

- `python -m pytest -q`: record the number of tests passing.
- Measure today's build cost: time 20 `build_agent` calls against a local MCP server (scripted model,
  no API cost). This gives the before figure for step 7; no numbers are assumed in this plan.

**Test:** the suite passes; the timing is written in the notes.

### Step 1: spike (no project code changed)

`spike/spike_interceptor.py`, using the existing `spike/mcp_spike_server.py` (its tool echoes the
`x-case-token` it received):

1. Load the tools once with an interceptor and no header; build one agent with a scripted model.
2. Run it twice **at the same time** with different tokens in `context`; each run must see only its
   own token, over 50 rounds.
3. Run it with no context: the interceptor must refuse before any HTTP call.
4. Check that `request.runtime.context` is the `RunContext` object (this is the one thing the
   design depends on and can't be read off the library's code with certainty).

**Test:** the spike prints OK for all four; record the result in `docs/build-once-notes.md`. If 2
or 4 fails, stop: the design needs another way to pass the token (see risks).

### Step 2: `RunContext`, interceptor and `AgentPool`

- `agents/factory.py`: add `RunContext`, `case_token_interceptor`, `RunOutcome`, `AgentPool`;
  `load_mcp_tools(url)` takes no headers and passes the interceptor.
- Keep `build_agent` for this step only, so the graph still works; it is removed in step 4.

**Test:** new `tests/test_factory.py` cases:
- the pool builds each spec once (count `create_agent` calls) and retries after a failed build;
- each run writes one `case_tokens` row and one `agent_runs` row, as now;
- two concurrent runs with different claimants on one pooled agent: every captured MCP header is
  that run's own token (fake tool loader that records headers);
- a run with a missing context is refused before any MCP call.

### Step 3: `ask_guidance` from the context

- `agents/guidance.py`: one `ask_guidance` tool reading `runtime.context.guidance`;
  `GuidanceSession` builds through `pool.run`.

**Test:** `tests/test_guidance.py` updated: the 3-question limit, citation checks and "not covered"
behave as before; each question still makes its own token and `agent_runs` row; guidance cost isn't
counted twice (AI_LOG issue 5).

### Step 4: the graph uses the pool

- `orchestrator/nodes.py`: `Deps` holds an `AgentPool`; `Deps.agent(...)` is replaced by
  `Deps.run(spec, mid, cid, instruction, guidance=...)`; `_specialist` and `review` use
  `outcome.tool_calls` instead of `runner.last_tool_calls`.
- `agents/factory.py`: remove `build_agent`, `AgentRunner`, `issue_token`'s duplicate.
- `tests/fakes.py`: the fakes build a pool with a scripted model and local tools.

**Test:** `tests/test_graph.py`, `test_graph_day3.py`, `test_failure_causes.py` pass unchanged in
what they assert. `tests/test_e2e.py` (real MCP server): still one `case_tokens` row per agent run,
audit rows carry the right claimant. New e2e case: two messages from different claimants run at
the same time through one `Runner`; every audit row's `claimant_id` matches its message.

### Step 5: compile the graph once

- `orchestrator/runner.py`: `Runner.open()` / `close()`, stored graph and saver.
- `api/main.py`: open and close the `Runner` in `lifespan`.
- CLI: `async with Runner(...)`.
- `GraphPipeline`: unchanged in shape (fresh `Runner` per case), sharing one `Deps`.

**Test:** `tests/test_api.py` passes; a paused message can still be resumed after restarting the
app (the checkpoint survives); CLI `start`, `show`, `resume` work as in `docs/how-to-run.md`.

### Step 6: full check

- `python -m pytest -q`: all pass, count at least step 0's plus the new tests.
- `python -m eval.run` (stub pipeline, free).
- With your approval only, as it costs money: `python -m data.demo` (about $1) and the eval CI set
  (`python -m eval.run --pipeline graph --ids eval/ci_cases.txt`, about $4). Scores must be within
  the noise of `docs/results.md`; nothing in the agents' prompts or tools changed.
- Repeat step 0's timing with `pool.run` setup only (token + context): the after figure.

### Step 7: documents

- `docs/agents.html` and `docs/architecture.html`: "one case token per agent per message" stays;
  the text about building a new agent per step changes.
- `docs/how-to-run.md`: anything about startup order (the app now loads tools from the MCP server on
  first use).
- `docs/risks.md`: a row for "token sent with the wrong run" (see below).
- `AI_LOG.md`: an entry for the change.

## 4. Risks

| Risk | How the plan handles it |
|---|---|
| A token is sent with another run's tool call (shared agent, concurrent runs) | Context is per `ainvoke`, never stored on shared objects; the interceptor fails closed; concurrency tests in steps 1, 2 and 4; the server still checks token against claimant and message |
| `request.runtime.context` isn't what the docs suggest | Step 1 checks it before any project code changes. Fallback if it fails: keep agents built once but pass the token through a `contextvars.ContextVar` set in `pool.run` (works because each run is its own task), with the same tests |
| MCP server not up when the app starts | Lazy build on first use; a failed build is not cached |
| Prompt or allowlist edits need a restart | Accepted: they are code changes. Noted in `docs/how-to-run.md` |
| Per-run state leaks through the shared agent | `create_agent` graphs hold no conversation state; the recorder, tool calls and guidance session are per run and returned or passed in, never stored on the pool |
| Eval message IDs repeat across cases | Eval keeps a fresh `Runner` per case (2.5) |

## 5. Files touched

```
agents/factory.py          RunContext, interceptor, AgentPool, RunOutcome; build_agent and AgentRunner removed
agents/guidance.py         one ask_guidance tool reading the run context
orchestrator/nodes.py      Deps holds the pool; steps call Deps.run and use outcome.tool_calls
orchestrator/runner.py     open/close, graph compiled once
api/main.py                Runner opened in lifespan
spike/spike_interceptor.py new (step 1)
tests/fakes.py, test_factory.py, test_guidance.py, test_graph*.py, test_e2e.py, test_api.py
docs/build-once-notes.md   new: how to test each step
docs/agents.html, docs/architecture.html, docs/how-to-run.md, docs/risks.md, AI_LOG.md
```

Not touched: `mcp_server/` (guards, tools, audit), the prompts, the schemas, the database schema,
the code checks on agent results.
