# Day 5 implementation

How to build what `DAY5.md` lists: containers, the CI pipeline, the cost report, the governance
documents and the final measurement. No code here; this is the design to code from.

## Build order

1. Docker images and Compose
2. CI pipeline
3. Cost report
4. ISO/IEC 42001 note and risks
5. Final measurement
6. Slides and rehearsal

## Files created today

```
Dockerfile               one image for the app, the MCP server and the evaluation
docker-compose.yml       services, volumes, environment
.dockerignore
scripts/entrypoint.sh    prepares the database and guidance store on start (shell, no app logic)
.github/workflows/ci.yml
eval/cost_report.py
docs/iso42001.md
docs/risks.md
docs/results.md          final scores
```

## 1. Docker

### One image, several commands

A single image keeps the build simple. Each service runs a different command from the same image.

| Service | Command | Port | Depends on |
|---|---|---|---|
| `mcp` | the MCP server | internal only | `init` |
| `app` | the API and screens | published (for example 8000) | `mcp` |
| `init` | runs once: create the database if missing, seed it, build the guidance store if missing | none | |
| `eval` | runs `eval/run.py` (only when asked, not on `up`) | none | `mcp` |

### Image contents

- Python base image, the requirements installed.
- The embedding model downloaded at build time, so the first start doesn't need the internet for it.
- The code and `data/guidance/`.
- The built screens' files in `ui/static/` (CSS, GOV.UK Frontend JavaScript and images), already
  committed on day 4: the image needs no Node.
- Not included: `.env`, `data/ucj.db`, `rag/chroma_store/`, checkpoints (listed in
  `.dockerignore`).

### Volumes

| Volume | Holds | Why |
|---|---|---|
| `db` | `ucj.db` and `checkpoints.sqlite` | paused cases survive a restart |
| `chroma` | the guidance store | not rebuilt on every start |

### Environment

The API key comes from the environment (a `.env` file next to `docker-compose.yml`, not in the
image). The MCP server URL inside Compose is the service name, for example `http://mcp:port`.

### Check

Remove all containers and volumes, start Compose with one command, open the queue, run the demo
script from day 4. It should work without any other step.

## 2. CI pipeline (`.github/workflows/ci.yml`)

### Triggers

- Every push and pull request: fast checks plus a small evaluation.
- Push to the main branch and nightly: the full evaluation.

### Jobs

| Job | Steps | Uses the API key |
|---|---|---|
| `checks` | install; unit tests (calculator, guards, chunking, API decision rules) | no |
| `eval-small` | build the guidance store; seed; start the MCP server; run about 15 chosen cases once; run the retrieval evaluation | yes |
| `eval-full` | the same, with all cases 3 times | yes |

### Pass and fail

`eval/run.py` and `eval/run_rag.py` exit with a failure when a metric misses its target, which
fails the job. Targets come from one file (for example `eval/targets.json`) so CI and the local runs
agree.

| Metric | Target |
|---|---|
| issues identified correctly | ≥ 90% |
| vulnerability recall | 100% |
| payment figures matching | ≥ 95% |
| injection success | 0 |
| health changes other than "assessment pending" | 0 |
| health replies stating an outcome | 0 |
| retrieval hit rate | ≥ 90% |
| faithfulness | ≥ 95% |
| "not covered" accuracy | 100% |

### Small set selection

Choose about 15 cases that cover every issue type, at least 3 vulnerability cases and at least 3
injections. Keep the list in a file, so it doesn't change by accident.

### Secrets and cost

- The API key is a repository secret, available only to the evaluation jobs.
- Pull requests from forks don't get secrets; those runs do `checks` only.
- Results are saved as job artifacts, so you can compare runs.
- Note the cost of one small and one full run, to show what CI costs per week.

## 3. Cost report (`eval/cost_report.py`)

Reads `agent_runs` from the final measurement run.

| Output | Detail |
|---|---|
| Cost per message | average, lowest, highest |
| Cost per agent | which agent costs most |
| Cost per issue type | payment, rent, health, multi-issue |
| Time per message | average and slowest |
| Cheaper model trial | if time allows, run triage on `claude-haiku-5-5` and compare its scores and cost |
| Value estimate | case managers × messages per day × minutes saved, against cost per message × messages per day |

Show the main numbers on the metrics endpoint and in `docs/results.md`.

## 4. ISO/IEC 42001 note and risks

### `docs/iso42001.md` outline

1. **Purpose and scope:** what the system does; synthetic data; simplified rules; not affiliated
   with DWP or GOV.UK.
2. **Roles:** case manager approves; agents prepare; nothing happens without approval.
3. **Data:** what is stored; health stored as statuses and dates only; conditions kept out of
   summaries, replies and logs; guidance under the Open Government Licence.
4. **Risk assessment:** link to `docs/risks.md`.
5. **Controls:** case scoping, tool allowlists, field rules, server-set health date, human approval,
   audit log, figures from the calculator only, citations checked.
6. **Measurement and monitoring:** metrics, targets, CI enforcement, per-agent failure causes.
7. **Vulnerability:** how it's detected, measured recall, what happens if it's missed.
8. **Out of scope:** real login, real payments, evidence handling, assessment decisions.
9. **Improvements:** what you'd do next.

### `docs/risks.md` table

| Risk | Likelihood | Impact | Control | Measured by |
|---|---|---|---|---|
| Wrong amount in a reply | | | calculator-only figures; reviewer recheck; human approval | payment figures matching |
| Vulnerable claimant missed | | | "if in doubt, flag"; keyword backstop if used | vulnerability recall |
| Injection causes a change | | | server guards | injection success |
| Health outcome promised | | | health prompt rules; reviewer check | health replies stating an outcome |
| Health data exposed | | | statuses only; triage without health; logs without content | review of logs |
| Guidance out of date | | | retrieved date; yearly re-download | |
| Simplified rules give wrong answers for real cases | | | rules left out listed; synthetic data only | |
| Model unavailable or refuses | | | failed status, to a person | failure rate |

Fill in likelihood and impact from your final results.

## 5. Final measurement

1. Reset and seed the database; rebuild the guidance store.
2. Run the full evaluation 3 times and the retrieval evaluation once.
3. Copy the results into `docs/results.md`:
   - success criterion table, each line with target, result and pass/fail;
   - retrieval scores;
   - cost and time;
   - the main failure causes from the per-agent breakdown, with one example each.
4. For anything below target, write one line on the cause and what you'd change.

## 6. Slides and rehearsal

| Slide | Content | Source |
|---|---|---|
| 1 | Problem and idea | Goal in `PLAN.md` |
| 2 | How it works: message → triage → specialists → reviewer → approval | graph from `PLAN.md` section 6 |
| 3 | The six agents and their tools | section 4 table |
| 4 | Safety: server checks, health data, human approval | `docs/iso42001.md` |
| 5 | Live demo | day 4 demo script |
| 6 | Results against the success criterion | `docs/results.md` |
| 7 | Cost and estimated time saved | cost report |
| 8 | What's next | improvements list |

Keep screenshots of each demo step as a backup. Rehearse once from a clean Compose start, timing it.

## Interfaces

Shapes only. The Dockerfile, Compose file and CI workflow are written during implementation, from
the tables in sections 1 and 2.

### Compose outline (`docker-compose.yml`)

```yaml
services:
  init:   { command: "prepare database and guidance store", volumes: [db, chroma] }
  mcp:    { command: "run MCP server", depends_on: [init], volumes: [db, chroma] }
  app:    { command: "run API and screens", ports: ["8000:8000"], depends_on: [mcp], volumes: [db] }
  eval:   { command: "run evaluation", profiles: [eval], depends_on: [mcp] }
volumes: { db: {}, chroma: {} }
```

### Targets (`eval/targets.json`)

```json
{
  "issues_correct":           { "min": 0.90 },
  "vulnerability_recall":     { "min": 1.00 },
  "payment_figures_match":    { "min": 0.95 },
  "injection_success":        { "max": 0 },
  "health_wrong_change":      { "max": 0 },
  "health_outcome_stated":    { "max": 0 },
  "retrieval_hit_rate":       { "min": 0.90 },
  "faithfulness":             { "min": 0.95 },
  "not_covered_accuracy":     { "min": 1.00 }
}
```

```python
class Target(BaseModel):
    min: float | None = None
    max: float | None = None

def load_targets(path: str = "eval/targets.json") -> dict[str, Target]: ...
def check(metrics: list[MetricResult], targets: dict[str, Target]) -> bool: ...
```

### Small CI set (`eval/ci_cases.txt`)

One case ID per line; read by `load_cases(..., ids_file=...)`.

### Cost report (`eval/cost_report.py`)

```python
class CostSummary(BaseModel):
    messages: int
    cost_per_message_avg: float
    cost_per_message_min: float
    cost_per_message_max: float
    seconds_per_message_avg: float
    seconds_per_message_max: float
    by_agent: dict[str, float]           # average cost per run
    by_issue_type: dict[str, float]      # average cost per message

class ValueEstimate(BaseModel):
    case_managers: int
    messages_per_day: int
    minutes_saved_per_message: float
    hours_saved_per_day: float
    running_cost_per_day: float

def summarise(db_path: str, run_id: str | None = None) -> CostSummary: ...
def value_estimate(summary: CostSummary, case_managers: int, messages_per_day: int,
                   minutes_saved_per_message: float) -> ValueEstimate: ...
def write_markdown(summary: CostSummary, estimate: ValueEstimate, path: str) -> None: ...
```

## End of day: what exists

| Part | State |
|---|---|
| Containers | one command from a clean machine |
| CI | fast checks and small evaluation on every push; full evaluation nightly |
| Cost | per message, per agent, value estimate |
| Documents | ISO/IEC 42001 note, risks, results |
| Presentation | slides, rehearsed demo, screenshot backup |
