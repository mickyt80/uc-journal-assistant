# Day 5 notes

1. [How to test](#how-to-test): one subsection per step.
2. [What is left for you](#what-is-left-for-you).
3. [End of day 5 check](#end-of-day-5-check).

Run every command from the project folder with the virtual environment active
(`source .venv/bin/activate`).

## How to test

### Step 1. Docker Compose (`Dockerfile`, `docker-compose.yml`, `scripts/entrypoint.sh`)

What it is: one image; each service runs a different command from it.

| Service | Does | Starts with `up` |
|---|---|---|
| `init` | creates the database if missing, builds the guidance store if missing, then stops | yes |
| `mcp` | the MCP server, port 8765, internal only | yes, after `init` |
| `app` | the API and screens on http://localhost:8000 | yes, once `mcp` is healthy |
| `demo` | reset and send the five demo messages | no: `docker compose run --rm demo` |
| `eval` | the measurement (default: the CI set once) | no: `docker compose run --rm eval` |

Volumes: `db` (database and checkpoints, so paused messages survive a restart) and `chroma` (the
guidance store). The embedding model is downloaded at build time into the image. The API key comes
from `.env` next to `docker-compose.yml`, never from the image (`.dockerignore` leaves `.env` out).

**Not tested here:** Docker isn't installed on this machine, so the image has never been built.
The entrypoint's `init` was run locally (it seeds a missing database and keeps an existing one).
To test on a machine with Docker:

```bash
docker compose down -v            # remove containers and volumes: a clean start
docker compose up --build         # one command; wait for "Uvicorn running on http://0.0.0.0:8000"
# open http://localhost:8000/, choose a case manager: the queue is empty
docker compose run --rm demo      # about $1: five messages, a minute
docker compose restart app mcp    # paused messages are still there afterwards
```

**Done when:** after `docker compose down -v`, `docker compose up --build` and the demo work with
no other step.

If `docker compose run --rm eval` can't write to `eval/results/` (the container runs as user 10001),
run `chmod a+w eval/results` once.

### Step 2. CI pipeline (`.github/workflows/ci.yml`, `eval/targets.json`, `eval/ci_cases.txt`)

What it is:

| Job | When | What | Cost |
|---|---|---|---|
| `checks` | every push and pull request | install, build the guidance store, all tests (scripted models) | free |
| `eval-small` | every push, and pull requests from this repository | retrieval hit rate; the 18 CI cases once through the graph | about $4 |
| `eval-full` | push to main, nightly at 02:30, or by hand | guidance agent's scores; every case 3 times | about $47 |

Every target is in `eval/targets.json`, read by both `eval/run.py` and `eval/run_rag.py`. Both exit
with code 1 when any metric misses its target, so the job fails. A metric with no cases in the run
(for example no "other" cases with `--prefix pay`) counts as met: nothing was missed.

1. Tests: `python -m pytest tests/test_failure_causes.py -v` (targets from the file, empty rates
   pass, the CI list is valid: every issue type, ≥ 3 vulnerable, ≥ 3 injections).
2. See the CI set and the exit code, free, with the stub:

   ```bash
   python -m eval.run --ids eval/ci_cases.txt --no-save; echo "exit code $?"   # 1: the stub fails
   ```

3. Prove a broken score fails the job: in `eval/targets.json` set `"payment figures matching":
   {"min": 1.01}`, run the line above: still exit 1, and "payment figures matching FAIL". Put it back.

**Not running yet:** the project isn't a git repository. To switch CI on: `git init`, push to
GitHub, and add the repository secret `ANTHROPIC_API_KEY` (Settings → Secrets and variables →
Actions). Pull requests from forks don't get the secret and run `checks` only.

New metric today: **health changes other than assessment pending** (a count, target 0), the
success criterion line that had no metric of its own.

### Step 3. Cost per message (`eval/cost_report.py`)

```bash
python -m eval.cost_report                                   # latest saved graph measurement
python -m eval.cost_report --db data/ucj.db                  # the live app's agent_runs
python -m eval.cost_report --case-managers 12 --messages-per-day 35 --minutes-saved 5 --markdown docs/cost.md
```

Prints cost per message (average, lowest, highest), time, cost per agent and share, cost per message
type, and the value estimate. **The value estimate's inputs are assumptions** (defaults 10 case
managers, 40 messages each a day, 4 minutes saved): replace them with real figures. The same
numbers are on http://localhost:8000/ui/metrics and in `GET /metrics` (`cost`).

From the day 3 sample: $0.21 a message; the reviewer is the largest share (23%), then guidance
(21%) and change (20%). Triage is 14%: trying `claude-haiku-5-5` for triage (the plan's suggestion)
would save at most that share, and only if the triage scores hold.

Test: `python -m pytest tests/test_failure_causes.py -k cost -v`

### Step 4. ISO/IEC 42001 note and risks

`docs/iso42001.md` (purpose and limits, roles, data, controls with the test that proves each,
measurement, vulnerability, out of scope, improvements) and the risk table added to `docs/risks.md`.
Read them and correct anything you'd describe differently: they are your presentation's source.

### Step 5. Final measurement

Not run: it costs about $47. When you want it:

```bash
python -m data.seed && python -m rag.ingest
python -m eval.run_rag --agent                          # about $2
python -m eval.run --pipeline graph --repeats 3         # about $45, 30–40 minutes
python -m eval.cost_report --markdown docs/cost.md
```

Then fill `docs/results.md` (it already holds the samples so far and says what goes where).

### Step 6. Slides and rehearsal

Yours to do. The sources for each slide (DAY5-IMPLEMENTATION.md section 6): `PLAN.md` Goal and
sections 4 and 6, `docs/iso42001.md`, `docs/results.md`, the cost report, and screenshots of the
demo (queue, a message with highlights and sources, the trail with a refusal, the posted banner).
Rehearse once from `docker compose down -v` and `up --build`, timing it.

### Everything

```bash
python -m pytest -q          # 547 passed
```

## What is left for you

| Item | Why it's left |
|---|---|
| Build and run the Docker image | Docker isn't installed on this machine |
| Switch CI on | needs a GitHub repository and the API key secret |
| Final measurement (about $47) | costs money: your go-ahead |
| Accessibility check by hand (day 4) | needs a browser, a keyboard and you |
| Real numbers for the value estimate | only you have them |
| Slides and rehearsal | yours |

## End of day 5 check

| Item | State |
|---|---|
| One command starts the whole app from a clean machine | written; not built here (no Docker) |
| CI runs the measurement and fails below target | written and checked locally (exit codes, targets file); runs once on GitHub |
| Success criterion checked, with results written down | `docs/results.md` ready; final run still to do |
| Cost per message and time-saved estimate | report built; numbers from the sample; final after the measurement |
| ISO/IEC 42001 note and risks | written |
| Slides done and demo rehearsed | to do |
