# Tracing with Arize Phoenix: notes and how to test

Every message's graph run is sent to [Arize Phoenix](https://github.com/Arize-ai/phoenix) as one
trace: the graph's steps, each agent run, each **model call** (with its time, tokens and stop
reason) and each **tool call** (with its input and result). It answers "how long does an LLM
request take?", which `agent_runs` can't: `latency_ms` there is a whole agent run, several model
and tool calls together. `agent_runs`, `/metrics` and the evaluation are unchanged.

Added on 2026-12-21. Commands run from the project folder with the virtual environment active.

## What changed

| File | Change |
|---|---|
| `config/tracing.py` | `setup_tracing()`: OpenTelemetry to Phoenix plus OpenInference's LangChain instrumentation, once per process. Off unless `PHOENIX_COLLECTOR_ENDPOINT` is set. A failed setup is logged and the app carries on. `trace_attributes(message_id, agent)` tags spans |
| `agents/factory.py` | `AgentPool()` calls `setup_tracing()`; each run is tagged with the message and agent |
| `orchestrator/runner.py` | each graph run (start and resume) is tagged with its message |
| `docker-compose.yml` | new `phoenix` service (`arizephoenix/phoenix:23.2.0-nonroot`), `phoenix` volume, port 6006 on 127.0.0.1 only; the app and eval send traces to `http://phoenix:6006/v1/traces` |
| `scripts/phoenix_secrets.py` | adds the Phoenix secrets to `.env` if missing; never prints them |
| `requirements.txt` | `arize-phoenix-otel==0.17.4`, `openinference-instrumentation-langchain==0.1.94` |
| `tests/conftest.py` | keeps tracing off in tests, even if `.env` turns it on |
| `tests/test_tracing.py` | 5 tests, below |

Spans are grouped by message: the session is the message ID (the same as the LangGraph thread ID),
with the agent as a tag and in the metadata (`metadata.agent`). Only LangChain and LangGraph spans are
sent: the tracer isn't made OpenTelemetry's global one, because the Anthropic SDK and FastAPI would
then add their own spans, counting every model call twice and tracing every web request.
In Phoenix, open the project **uc-journal-assistant**, then **Sessions** for one message, or filter
spans by `span_kind == 'LLM'` for the model calls alone (Phoenix shows latency p50/p99 per project).

### Authentication

Phoenix 23 turns authentication on by default in a container. It stays on: the traces hold
message text. The app sends traces with `PHOENIX_ADMIN_SECRET` as a bearer token (or
`PHOENIX_API_KEY`, if set: for production, create a system API key in Phoenix's settings and use
that instead of the admin secret). People log in to the UI as `admin@localhost`.

### What the traces hold

What the model sees and returns: the masked message (`mcp_server/redact.py`: no NI numbers, bank
details, phone numbers, emails or names), the reduced claimant summary, tool results and drafts. The
case token is not in them (it goes in MCP headers only; a test checks). They stay in the `phoenix`
volume on this machine. To keep text out entirely and record only times, tokens and tool names, set
`OPENINFERENCE_HIDE_INPUTS=true` and `OPENINFERENCE_HIDE_OUTPUTS=true` for the app.

## How to test

### 1. Tests (free, no network)

```bash
python -m pytest -q tests/test_tracing.py
python -m pytest -q
```

Expected: **5 passed**, then the whole suite (**902 passed** on 2026-12-21).

| Test | Checks |
|---|---|
| `test_off_without_an_endpoint` | no endpoint: tracing off, `trace_attributes` is a no-op |
| `test_endpoint_from_env_and_admin_secret_as_key` | the endpoint, HTTP protocol, project name and admin secret reach Phoenix's `register`; set up only once |
| `test_a_broken_setup_leaves_tracing_off` | a failing setup is logged, not raised |
| `test_agent_run_is_traced_with_message_and_agent` | a scripted agent run gives one span per model call (with tokens and times) and per tool call, all in one trace, tagged with the message ID and `triage` |
| `test_case_token_is_not_in_any_span` | the case token appears in no span |

### 2. Secrets (once)

```bash
python scripts/phoenix_secrets.py --local
```

Adds `PHOENIX_SECRET`, `PHOENIX_ADMIN_SECRET`, `PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD` and (with
`--local`, for runs outside containers) `PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006/v1/traces`.
Running it again prints "nothing changed".

### 3. Start with Phoenix

```bash
podman-compose up -d --build --force-recreate
podman ps --format '{{.Names}}  {{.Status}}  {{.Ports}}'
```

Expected: `phoenix_1 ... (healthy)  127.0.0.1:6006->6006/tcp`, plus `mcp_1` and `app_1` as before.
Without the secrets, Compose stops with `required variable PHOENIX_SECRET is missing a value`.

### 4. See a message's trace (about $0.25: one message through Claude)

1. Send a message from the screens (or `python -m orchestrator.runner start --claimant 1 "Why did my
   payment go up in November?"` outside containers, with the MCP server running).
2. Open `http://localhost:6006/` and log in as `admin@localhost` with the password in `.env`.
3. Project **uc-journal-assistant**: one trace for the graph run, session `<message id>`. Inside it,
   `triage`, the specialist branches and `reviewer`, each with a span per model call (kind LLM:
   latency, tokens) and per tool call (`read_message`, `calculate_award`, ...).

Checked on 2026-12-21 without API cost: a scripted agent run (no Claude call) from inside the app
container reached Phoenix as 13 spans, all in session `message-1` (the session is now the bare
message ID), with a time on each model and tool call. A real message through Claude hasn't been traced yet.

### On the lab machine

Start the containers with both prefixes, so the app's and Phoenix's links work through the lab proxy:

```bash
UCJ_ROOT_PATH=/proxy/8000 PHOENIX_ROOT_PATH=/proxy/6006 podman-compose up -d
```

Then open `https://<lab host>/proxy/6006/` (for example
https://code-lab11131.labs.decoded.com/proxy/6006/), after the lab sign-in. The proxy reaches
Phoenix on 127.0.0.1:6006. Checked on 2026-12-21: the proxy answers for `/proxy/6006/` (lab sign-in
first), and Phoenix's page links carry the `/proxy/6006/` prefix.

### Turn tracing off

Outside containers: remove `PHOENIX_COLLECTOR_ENDPOINT` from `.env`. In Compose: stop the
`phoenix` service; the app keeps working and logs that it can't export traces.
