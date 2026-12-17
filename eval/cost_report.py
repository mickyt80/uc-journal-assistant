"""Cost and time per message, per agent and per issue type, and the value estimate (PLAN.md Goal).

    python -m eval.cost_report                       # the latest saved graph measurement
    python -m eval.cost_report --results eval/results/2026-12-18T...-graph.json
    python -m eval.cost_report --db data/ucj.db      # the live app's agent_runs instead
    python -m eval.cost_report --case-managers 10 --messages-per-day 40 --minutes-saved 4 --markdown docs/cost.md

The measurement reseeds its database for every case, so its costs come from the saved results file
(each case keeps its cost, time and per-agent costs). The live app's come from agent_runs.

The value estimate's inputs are ASSUMPTIONS, not measurements: replace them with real numbers.
Free: reads files only, no model calls.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel

from config.settings import PROJECT_ROOT

RESULTS_DIR = PROJECT_ROOT / "eval" / "results"
ISSUE_LABELS = {"payment_query": "payment", "change_of_rent": "rent", "health": "health", "other": "other"}

# Assumptions for the value estimate (replace with real figures before presenting them as fact).
DEFAULT_CASE_MANAGERS = 10
DEFAULT_MESSAGES_PER_DAY = 40          # per case manager
DEFAULT_MINUTES_SAVED = 4.0            # per message: reading the record and drafting, against reviewing a draft


class CostSummary(BaseModel):
    source: str
    messages: int
    cost_per_message_avg: float
    cost_per_message_min: float
    cost_per_message_max: float
    seconds_per_message_avg: float
    seconds_per_message_max: float
    by_agent: dict[str, float]           # average cost per run
    by_agent_share: dict[str, float]     # share of the total cost
    by_issue_type: dict[str, float]      # average cost per message


class ValueEstimate(BaseModel):
    case_managers: int
    messages_per_day: int                # in total
    minutes_saved_per_message: float
    hours_saved_per_day: float
    running_cost_per_day: float          # USD
    cost_per_hour_saved: float           # USD


def _issue_key(types: list[str]) -> str:
    kinds = sorted({ISSUE_LABELS.get(t, t) for t in types})
    return "none" if not kinds else kinds[0] if len(kinds) == 1 else "multi-issue"


def _summary(source: str, messages: list[tuple[float, float, list[str]]], runs: list[tuple[str, float]]) -> CostSummary:
    """messages: (cost, seconds, issue types) per message; runs: (agent, cost) per agent run."""
    if not messages:
        raise SystemExit(f"{source}: no messages with costs")
    costs = [m[0] for m in messages]
    secs = [m[1] for m in messages]
    agent_costs: dict[str, list[float]] = defaultdict(list)
    for agent, cost in runs:
        agent_costs[agent].append(cost)
    total = sum(sum(v) for v in agent_costs.values()) or 1.0
    by_type: dict[str, list[float]] = defaultdict(list)
    for cost, _, types in messages:
        by_type[_issue_key(types)].append(cost)
    order = sorted(agent_costs, key=lambda a: -sum(agent_costs[a]))
    return CostSummary(
        source=source, messages=len(messages),
        cost_per_message_avg=sum(costs) / len(costs), cost_per_message_min=min(costs), cost_per_message_max=max(costs),
        seconds_per_message_avg=sum(secs) / len(secs), seconds_per_message_max=max(secs),
        by_agent={a: sum(agent_costs[a]) / len(agent_costs[a]) for a in order},
        by_agent_share={a: sum(agent_costs[a]) / total for a in order},
        by_issue_type={k: sum(v) / len(v) for k, v in sorted(by_type.items())})


def latest_results_file(results_dir: Path = RESULTS_DIR) -> Path:
    files = sorted(p for p in results_dir.glob("*.json") if "-graph" in p.name)
    if not files:
        raise SystemExit(f"No saved graph measurement in {results_dir}: run python -m eval.run --pipeline graph")
    return files[-1]


def summarise_results(path: str | Path) -> CostSummary:
    """From a saved measurement: every run of every case is one message. The agents' per-run costs
    are averaged from each message's per-agent totals."""
    data = json.loads(Path(path).read_text())
    messages, runs = [], []
    for case in data.get("cases", []):
        for r in case["results"]:
            if not r.get("agents"):
                continue   # a stub pipeline, or a run from before day 3
            messages.append((r["cost_usd"], r["seconds"], [t for t, _ in r["issues"]]))
            for agent, a in r["agents"].items():
                n = max(1, a.get("runs", 1))
                runs.extend([(agent, a["cost_usd"] / n)] * n)
    return _summary(Path(path).name, messages, runs)


def summarise(db_path: str | Path, run_id: str | None = None) -> CostSummary:
    """From the live app's agent_runs (run_id is unused: one database is one run)."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        types: dict[int, list[str]] = defaultdict(list)
        for r in conn.execute("SELECT message_id, type FROM issues"):
            types[r["message_id"]].append(r["type"])
        messages = [(r["cost"], r["secs"], types.get(r["message_id"], [])) for r in conn.execute(
            "SELECT message_id, SUM(cost_usd) AS cost, "
            "SUM(CASE WHEN agent != 'guidance' THEN latency_ms ELSE 0 END) / 1000.0 AS secs "
            "FROM agent_runs WHERE message_id IS NOT NULL GROUP BY message_id")]
        runs = [(r["agent"], r["cost_usd"]) for r in conn.execute("SELECT agent, cost_usd FROM agent_runs")]
    finally:
        conn.close()
    return _summary(str(db_path), messages, runs)


def value_estimate(summary: CostSummary, case_managers: int = DEFAULT_CASE_MANAGERS,
                   messages_per_day: int = DEFAULT_MESSAGES_PER_DAY,
                   minutes_saved_per_message: float = DEFAULT_MINUTES_SAVED) -> ValueEstimate:
    """messages_per_day is per case manager."""
    total = case_managers * messages_per_day
    hours = total * minutes_saved_per_message / 60
    cost = total * summary.cost_per_message_avg
    return ValueEstimate(case_managers=case_managers, messages_per_day=total,
                         minutes_saved_per_message=minutes_saved_per_message, hours_saved_per_day=hours,
                         running_cost_per_day=cost, cost_per_hour_saved=cost / hours if hours else 0.0)


def to_markdown(s: CostSummary, v: ValueEstimate) -> str:
    lines = [f"## Cost and time (from `{s.source}`, {s.messages} messages)", "",
             "| | Average | Lowest | Highest |", "|---|---|---|---|",
             f"| Cost per message | ${s.cost_per_message_avg:.3f} | ${s.cost_per_message_min:.3f} | ${s.cost_per_message_max:.3f} |",
             f"| Time per message | {s.seconds_per_message_avg:.0f} s | | {s.seconds_per_message_max:.0f} s |", "",
             ("Time is wall-clock, from the message arriving to the draft (or hand-off)." if s.source.endswith(".json")
              else "Time is the sum of agent runs (guidance excluded: it runs inside other agents). The "
                   "specialists run in parallel, so the wait is shorter."), "",
             "| Agent | Cost per run | Share of total |", "|---|---|---|",
             *[f"| {a} | ${c:.4f} | {s.by_agent_share[a]:.0%} |" for a, c in s.by_agent.items()], "",
             "| Message type | Cost per message |", "|---|---|",
             *[f"| {k} | ${c:.3f} |" for k, c in s.by_issue_type.items()], "",
             "## Value estimate (assumptions marked)", "",
             "| | |", "|---|---|",
             f"| Case managers (assumption) | {v.case_managers} |",
             f"| Messages per day, all case managers (assumption) | {v.messages_per_day} |",
             f"| Minutes saved per message (assumption) | {v.minutes_saved_per_message:g} |",
             f"| Hours saved per day | {v.hours_saved_per_day:.1f} |",
             f"| Running cost per day (model only) | ${v.running_cost_per_day:.2f} |",
             f"| Cost per hour saved | ${v.cost_per_hour_saved:.2f} |", ""]
    return "\n".join(lines)


def write_markdown(summary: CostSummary, estimate: ValueEstimate, path: str | Path) -> None:
    Path(path).write_text(to_markdown(summary, estimate))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Cost per message, per agent and per issue type; value estimate.")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--results", help="saved measurement (default: the latest graph one)")
    src.add_argument("--db", help="the live app's database (agent_runs)")
    p.add_argument("--case-managers", type=int, default=DEFAULT_CASE_MANAGERS)
    p.add_argument("--messages-per-day", type=int, default=DEFAULT_MESSAGES_PER_DAY, help="per case manager")
    p.add_argument("--minutes-saved", type=float, default=DEFAULT_MINUTES_SAVED)
    p.add_argument("--markdown", help="also write the tables to this file")
    args = p.parse_args(argv)
    s = summarise(args.db) if args.db else summarise_results(args.results or latest_results_file())
    v = value_estimate(s, args.case_managers, args.messages_per_day, args.minutes_saved)
    text = to_markdown(s, v)
    print(text)
    if args.markdown:
        Path(args.markdown).write_text(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
