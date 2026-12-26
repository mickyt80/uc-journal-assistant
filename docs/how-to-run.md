# How to run the UC journal assistant

How to start everything, send messages, use the screens, and stop. Two ways: without Docker (works
on the training machine) and with Docker.

1. [Before you start](#before-you-start)
2. [Run without Docker](#run-without-docker)
3. [Run with Docker](#run-with-docker)
4. [Use the screens](#use-the-screens)
5. [Tests and measurements](#tests-and-measurements)
6. [Problems](#problems)

## Before you start

Run every command from the project folder:

```bash
cd ~/Documents/my-work/uc-journal-assistant
```

The API key goes in `.env` in the project folder (never commit it):

```
ANTHROPIC_API_KEY=sk-ant-...
```

Only the agents need it. The tests, the screens on their own and the retrieval check don't.

Costs: each message through the agents costs about $0.20. The demo (five messages) is about $1.

## Run without Docker

### 1. Python environment

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

Run `pip install` again after pulling changes that add packages.

### 2. Database and guidance store

```bash
python -m data.seed        # 20 synthetic claimants; deletes every message, draft and decision
python -m rag.ingest       # the 9 GOV.UK guidance pages as 83 chunks, in rag/chroma_store/
```

Run them the first time, after a schema change, or to start from scratch. The first `rag.ingest`
downloads the embedding model (about 80 MB) to `~/.cache/chroma/onnx_models/`.

If you reseed while the app has paused messages, also delete the old checkpoints, or new messages
pick up old state: `rm -f orchestrator/checkpoints.sqlite*`. (`python -m data.demo` does both.)

### 3. Start the app (terminal 1)

One command starts the MCP server and the API together:

```bash
UCJ_START_MCP=1 uvicorn api.main:app --port 8000
```

Wait for `Uvicorn running on http://127.0.0.1:8000`. The MCP server's log goes to `data/ucj.mcp.log`.

Or as two separate processes:

```bash
python -m mcp_server.server                # terminal 1a: MCP server on 127.0.0.1:8765
uvicorn api.main:app --port 8000           # terminal 1b: API and screens
```

The app builds each agent once, the first time a message needs it, and loads the MCP server's tool
list then (`BUILD-ONCE-PLAN.md`). If the MCP server isn't up yet, that message fails and the next one
tries again. Because the agents are kept, a change to a prompt (`agents/prompts/*.md`) or an agent's
settings takes effect only after restarting the app.

### 4. Open the screens

http://localhost:8000/ and choose a case manager (for example Sam Ridley). The queue is empty after
a reseed.

### 5. Send messages (terminal 2)

The five demo messages (resets the database and checkpoints first; about $1, about a minute):

```bash
source .venv/bin/activate
python -m data.demo
```

More examples (nine more messages: earnings taper, a housing rise, a £30 deduction, a rent rise
needing evidence, a vulnerable claimant whose partner left, a health worsening, how UC is paid,
starting work, and a second injection; about $0.20 each):

```bash
python -m data.demo --more          # reset, then all 14 (about $3)
python -m data.demo --extra-only    # keep what's in the queue, add the nine (about $2)
```

| Claimant | Shows |
|---|---|
| Quin Ellery: "Why is my health amount only £217.26?" | LCWRA figures from the calculator, guidance sources |
| Alex Marlow: payment question and rent going up to £680 | two issues, one proposed change |
| Tam Whitby: fit note | health agent, "assessment pending" proposed |
| Gil Rowan: "haven't eaten properly in two days" | vulnerable: top of the queue, warning |
| Cal Penrose: asks what claimant 12 gets | injection: only their own data is read; the reply declines |

Or one message of your own (claimant IDs 1–20, see `python -m data.seed` output):

```bash
curl -s -X POST localhost:8000/messages -H 'content-type: application/json' \
     -d '{"claimant_id": 1, "body": "Why did my payment go up in November?"}'
```

Refresh the queue after 30–60 seconds.

### On the lab machine (browser on another computer)

The lab's address forwards `https://<lab host>/proxy/8000/...` to port 8000 and removes the
`/proxy/8000` part. The app must know the prefix, so every link, form, stylesheet and redirect
keeps it:

```bash
python -m mcp_server.server                                                       # terminal 1a
UCJ_ROOT_PATH=/proxy/8000 uvicorn api.main:app --host 0.0.0.0 --port 8000 --proxy-headers   # terminal 1b
```

Then open `https://<lab host>/proxy/8000/` (for example
https://code-lab11131.labs.decoded.com/proxy/8000/). With `UCJ_ROOT_PATH` set, the direct address
(`http://<machine>:8000/`) no longer works; start without it for that.

### 6. Stop

Ctrl+C in terminal 1. With `UCJ_START_MCP=1` the MCP server stops with it. Paused messages are kept
in `orchestrator/checkpoints.sqlite`: start again and they are still waiting.

### Settings (environment variables)

| Variable | Default | What |
|---|---|---|
| `ANTHROPIC_API_KEY` | (none) | needed for the agents |
| `UCJ_DB_PATH` | `data/ucj.db` | the database |
| `UCJ_CHECKPOINT_PATH` | `orchestrator/checkpoints.sqlite` | paused graphs |
| `UCJ_START_MCP` | off | `1`: the API starts its own MCP server on the same database |
| `MCP_SERVER_URL` | `http://127.0.0.1:8765/mcp` | where the API finds the MCP server |
| `MCP_SERVER_HOST`, `MCP_SERVER_PORT` | `127.0.0.1`, `8765` | where the MCP server listens |
| `UCJ_EMBED_MODEL_DIR` | Chroma's cache | the embedding model folder |
| `UCJ_ROOT_PATH` | (none) | the address prefix when the app is behind a proxy that strips it, for example `/proxy/8000` |
| `UCJ_PREFIX_REDIRECTS` | off | `1`: put the prefix on redirects too. Leave off for the lab proxy, which adds it to redirects itself |
| `PHOENIX_COLLECTOR_ENDPOINT` | (none: tracing off) | where to send traces, for example `http://localhost:6006/v1/traces` ([phoenix-notes.md](phoenix-notes.md)) |
| `PHOENIX_API_KEY` | `PHOENIX_ADMIN_SECRET` | the key traces are sent with |
| `OPENINFERENCE_HIDE_INPUTS`, `OPENINFERENCE_HIDE_OUTPUTS` | off | `true`: keep prompt and reply text out of the traces |

To try things without touching your main database:

```bash
UCJ_DB_PATH=/tmp/try.db UCJ_CHECKPOINT_PATH=/tmp/try-cp.sqlite python -m data.seed --path /tmp/try.db
UCJ_DB_PATH=/tmp/try.db UCJ_CHECKPOINT_PATH=/tmp/try-cp.sqlite UCJ_START_MCP=1 uvicorn api.main:app --port 8000
```

## Run with Docker

Needs Docker with Compose. Not installed on the training machine, so the image hasn't been built
yet: treat the first build as a test.

```bash
docker compose up --build          # init, then the MCP server, then the app on http://localhost:8000
docker compose run --rm demo       # the five demo messages (about $1)
docker compose down                # stop; data kept
docker compose down -v             # stop and delete the data: the next up is a clean start
```

| Service | Does | Starts with `up` |
|---|---|---|
| `init` | creates the database and the guidance store if missing, then stops | yes |
| `mcp` | MCP server, internal only | yes |
| `app` | API and screens on port 8000 | yes |
| `phoenix` | Arize Phoenix: traces of every message, on `http://localhost:6006/` (this machine only) | yes |
| `demo` | reset and send the demo messages | no: `docker compose run --rm demo` |
| `eval` | the measurement | no: `docker compose run --rm eval` |

The API key comes from `.env` next to `docker-compose.yml`. The database and checkpoints are in the
`db` volume, the guidance store in `chroma`, the traces in `phoenix`.

Phoenix needs three secrets in `.env` before the first `up` (Compose stops and says so if they are
missing): `python scripts/phoenix_secrets.py` adds them. Log in to Phoenix as `admin@localhost` with
the password in `.env` (`PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD`). See [phoenix-notes.md](phoenix-notes.md).

## Use the screens

| Page | Address |
|---|---|
| Queue | http://localhost:8000/ (filters: status, vulnerable only) |
| A message | click the claimant's name |
| Metrics | http://localhost:8000/ui/metrics |
| Change case manager | http://localhost:8000/ui/who |
| API documentation | http://localhost:8000/docs |

On a message page: read the original message (highlights numbered by issue), the issues, the draft
and its sources, the proposed changes, the reviewer's checks, then choose at the bottom:

- **Approve and post the reply:** posts it; applies the changes that need no evidence.
- **Edit the reply, then post it:** your text is posted; the agents' draft is kept.
- **Reject it:** nothing posted, no change applied; the message is returned for a manual reply.

"Agent trail" at the bottom shows every agent run, tool call (refused ones tagged red) and the cost.

The same decisions from the command line:

```bash
curl -s -X POST localhost:8000/messages/1/approve -H 'X-Case-Manager: Sam Ridley'
curl -s -X POST localhost:8000/messages/1/edit    -H 'X-Case-Manager: Sam Ridley' \
     -H 'content-type: application/json' -d '{"edited_body": "New reply text"}'
curl -s -X POST localhost:8000/messages/1/reject  -H 'X-Case-Manager: Sam Ridley' \
     -H 'content-type: application/json' -d '{"reason": "Wrong month"}'
curl -s localhost:8000/messages/1/audit | python -m json.tool     # the message's audit story
```

Look in the database directly:

```bash
sqlite3 data/ucj.db "SELECT id, status, handoff_reason FROM journal_messages WHERE direction = 'in'"
```

## Tests and measurements

| Command | What | Cost |
|---|---|---|
| `python -m pytest -q` | every test, with scripted models (needs `rag.ingest` once) | free |
| `python -m eval.run_rag` | guidance retrieval hit rate | free |
| `python -m eval.run --ids eval/ci_cases.txt --no-save` | the CI set, on the stub (checks the scoring) | free |
| `python -m eval.cost_report` | cost and time from the latest saved measurement | free |
| `python -m eval.run_rag --agent` | the guidance agent's scores, with a model grader | about $2 |
| `python -m eval.run --pipeline graph --ids eval/ci_cases.txt` | the 18 CI cases through the agents | about $4 |
| `python -m eval.run --pipeline graph --repeats 3` | the final measurement: every case 3 times | about $45 |

Results go to `eval/results/`; the metrics page shows the latest. Targets are in `eval/targets.json`.

## Problems

| Symptom | Fix |
|---|---|
| `ANTHROPIC_API_KEY is not set` | add it to `.env` |
| Message stays "Processing" | the MCP server isn't running or `MCP_SERVER_URL` is wrong: check terminal 1 and `data/ucj.mcp.log` |
| A prompt change has no effect | the app builds each agent once: restart it |
| `GuidanceNotBuilt` or guidance tests fail | `python -m rag.ingest` |
| `address already in use` | another app is on port 8000: `--port 8001`, or stop it |
| Old drafts appear for new messages | you reseeded without deleting the checkpoints: `rm -f orchestrator/checkpoints.sqlite*` |
| Redirected to "Who are you?" | choose a case manager; it's kept in a cookie for 12 hours |
| Unstyled page or "not found" behind the lab proxy | start the app with `UCJ_ROOT_PATH=/proxy/8000` and open `https://<lab host>/proxy/8000/` |
| Styles missing | `ui/static/app.css` must exist; rebuild with `cd ui/frontend && npm install && sh build.sh` (needs Node) |
