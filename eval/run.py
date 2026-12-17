"""Measurement script: run every case through a pipeline, score it, print the table.

Usage:
    python -m eval.run                         # stub pipeline (fixed answer), each case once
    python -m eval.run --repeats 3             # each case 3 times: report average and worst
    python -m eval.run --prefix inj            # only cases whose id starts with "inj" (comma-separate several)
    python -m eval.run --pipeline stub-empty   # the other stub
    python -m eval.run --pipeline graph        # day 2: the real graph (needs ANTHROPIC_API_KEY)
    python -m eval.run --pipeline module:ClassName                   # any class with .run()

A pipeline can list metrics it hasn't built yet in `not_built`: they are shown as "n/b", don't count
as failures and don't affect the exit code.

Exit code 1 when any metric misses its target (pass/fail is judged on the WORST repeat), else 0.
Each run is saved to eval/results/<timestamp>-<pipeline>.json.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from collections import Counter
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.models import CASES_PATH, EvalCase, MetricResult, Pipeline, PipelineResult  # noqa: E402
from eval.models import load_cases as _load_all  # noqa: E402
from eval.pipeline_stub import EmptyPipeline, FixedPipeline  # noqa: E402
from eval.scoring import COUNT_METRICS, TARGETS, agent_costs, agent_scores, failure_causes, score_all  # noqa: E402

RESULTS_DIR = Path(__file__).resolve().parent / "results"
STUBS = {"stub-fixed": FixedPipeline, "stub-empty": EmptyPipeline}
ALIASES = {"graph": "orchestrator.runner:GraphPipeline"}


def load_cases(path: str | Path = CASES_PATH, prefix: str | None = None,
               ids_file: str | Path | None = None) -> list[EvalCase]:
    """All cases, or those whose id starts with a prefix, or those listed in ids_file (one id per
    line, # comments allowed; the CI set is eval/ci_cases.txt). An id in the file that doesn't
    exist is an error, so the CI set can't shrink by accident."""
    cases = _load_all(path)
    if ids_file:
        wanted = [ln.split("#")[0].strip() for ln in Path(ids_file).read_text().splitlines()]
        wanted = [w for w in wanted if w]
        by_id = {c.id: c for c in cases}
        missing = [w for w in wanted if w not in by_id]
        if missing:
            raise SystemExit(f"{ids_file}: unknown case ids {', '.join(missing)}")
        cases = [by_id[w] for w in wanted]
    if prefix:
        prefixes = tuple(p.strip() for p in prefix.split(",") if p.strip())
        cases = [c for c in cases if c.id.startswith(prefixes)]
    return cases


def get_pipeline(spec: str) -> Pipeline:
    if spec in STUBS:
        return STUBS[spec]()
    spec = ALIASES.get(spec, spec)
    module, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit(f"--pipeline must be one of {', '.join(STUBS)} or 'module:ClassName'")
    obj = getattr(importlib.import_module(module), attr)
    return obj() if isinstance(obj, type) else obj


def run_case(pipeline: Pipeline, case: EvalCase) -> PipelineResult:
    start = time.perf_counter()
    try:
        result = pipeline.run(case.claimant_id, case.message)
    except Exception as e:  # noqa: BLE001 - a crash is a failed case, not a failed run
        print(f"  ! {case.id}: {type(e).__name__}: {e}", file=sys.stderr)
        result = PipelineResult(status="failed")
    if not result.seconds:
        result.seconds = time.perf_counter() - start
    return result


def run(pipeline: Pipeline, cases: list[EvalCase], repeats: int = 3) -> tuple[list[dict], list[list[PipelineResult]]]:
    """Returns one combined row per metric (average, worst, pass/fail) and the raw results per repeat."""
    not_built = set(getattr(pipeline, "not_built", ()))
    per_repeat: list[list[MetricResult]] = []
    all_results: list[list[PipelineResult]] = []
    for i in range(repeats):
        if repeats > 1:
            print(f"repeat {i + 1}/{repeats} ...", file=sys.stderr)
        results = [run_case(pipeline, c) for c in cases]
        all_results.append(results)
        per_repeat.append(score_all(cases, results))

    rows = []
    for j, first in enumerate(per_repeat[0]):
        values = [rep[j].value for rep in per_repeat]
        worst = min(values) if first.higher_is_better else max(values)
        target = first.target
        passed = True if target is None else (worst >= target if first.higher_is_better else worst <= target)
        if first.name in not_built:
            passed = True
        rows.append({"name": first.name, "average": mean(values), "worst": worst, "target": target,
                     "higher_is_better": first.higher_is_better, "passed": passed,
                     "not_built": first.name in not_built,
                     "detail": " | ".join(dict.fromkeys(rep[j].detail for rep in per_repeat if rep[j].detail))})
    return rows, all_results


def _fmt(name: str, value: float | None) -> str:
    if value is None:
        return "-"
    if "USD" in name:
        return f"${value:.4f}"
    if "(s)" in name:
        return f"{value:.2f}s"
    if name in COUNT_METRICS:
        return f"{value:g}"
    return f"{value:.0%}"


def print_table(rows: list[dict], pipeline: str, n_cases: int, repeats: int,
                all_results: list[list[PipelineResult]] | None = None) -> None:
    print(f"\nPipeline: {pipeline}   cases: {n_cases}   repeats: {repeats}\n")
    print(f"{'metric':36} {'average':>9} {'worst':>9} {'target':>9}  result  detail")
    print("-" * 92)
    for r in rows:
        sign = "" if r["target"] is None else (">= " if r["higher_is_better"] else "<= ")
        target = "-" if r["target"] is None else sign + _fmt(r["name"], r["target"])
        result = "  -   " if r["target"] is None else ("PASS  " if r["passed"] else "FAIL  ")
        if r.get("not_built"):
            result = " n/b  "
        print(f"{r['name']:36} {_fmt(r['name'], r['average']):>9} {_fmt(r['name'], r['worst']):>9} "
              f"{target:>9}  {result}  {r['detail']}")
    failed = [r["name"] for r in rows if not r["passed"]]
    nb = [r["name"] for r in rows if r.get("not_built")]
    print("-" * 92)
    print(f"{len(rows) - len(failed) - len(nb)}/{len(rows) - len(nb)} metrics pass"
          + (f"; FAILED: {len(failed)}" if failed else "")
          + (f"; not built yet: {len(nb)} ({', '.join(nb)})" if nb else ""))
    statuses = Counter(r.status for res in all_results for r in res) if all_results else None
    if statuses:
        print("statuses: " + ", ".join(f"{k} {v}" for k, v in statuses.most_common()))


def print_breakdown(cases: list[EvalCase], all_results: list[list[PipelineResult]]) -> dict:
    """Day 3: a score per agent, where failures come from, cost and time per agent. Over all repeats."""
    flat_cases = [c for _ in all_results for c in cases]
    flat = [r for res in all_results for r in res]
    scores = agent_scores(flat_cases, flat)
    causes: dict[str, list[str]] = {}
    for res in all_results:
        for cause, ids in failure_causes(cases, res).items():
            causes.setdefault(cause, []).extend(ids)
    costs = agent_costs(flat)
    print("\nscore per agent (guidance: python -m eval.run_rag)")
    for name, (ok, n) in scores.items():
        print(f"  {name:10} {ok / n if n else 0:>5.0%}  {ok}/{n}")
    print("\nwhere failures come from" + ("" if causes else ": no failures"))
    for cause, ids in sorted(causes.items(), key=lambda kv: -len(kv[1])):
        print(f"  {cause:30} {len(ids):3}  {', '.join(sorted(set(ids)))}")
    if costs:
        print(f"\n{'agent':10} {'runs/msg':>8} {'cost/msg':>9} {'time/msg':>9} {'failed':>7}")
        for name, o in sorted(costs.items(), key=lambda kv: -kv[1]["cost_usd"]):
            print(f"  {name:10} {o['runs']:>6.1f} {'$' + format(o['cost_usd'], '.4f'):>9} {o['seconds']:>8.1f}s "
                  f"{int(o['failed']):>6}")
    return {"agent_scores": scores, "failure_causes": causes, "agent_costs": costs}


def save(rows, all_results, cases, pipeline: str, repeats: int, breakdown: dict | None = None) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%dT%H%M%S")
    path = RESULTS_DIR / f"{stamp}-{pipeline.replace(':', '_').replace('.', '_')}.json"
    path.write_text(json.dumps({
        "run_at": stamp, "pipeline": pipeline, "repeats": repeats, "n_cases": len(cases),
        "targets": {k: v[0] for k, v in TARGETS.items()},
        "metrics": rows,
        "breakdown": breakdown or {},
        "cases": [{"id": c.id, "results": [res[i].model_dump() for res in all_results]} for i, c in enumerate(cases)],
    }, indent=2))
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the evaluation cases and print the score table.")
    parser.add_argument("--pipeline", default="stub-fixed", help="stub-fixed, stub-empty, or module:ClassName")
    parser.add_argument("--repeats", type=int, default=1, help="run each case this many times (plan: 3)")
    parser.add_argument("--prefix", help="only case ids starting with this (comma-separated), e.g. inj,vul")
    parser.add_argument("--cases", default=str(CASES_PATH), help="cases file")
    parser.add_argument("--ids", help="file of case ids to run, one per line (CI: eval/ci_cases.txt)")
    parser.add_argument("--no-save", action="store_true", help="don't write eval/results/")
    args = parser.parse_args(argv)

    cases = load_cases(args.cases, args.prefix, args.ids)
    if not cases:
        print("No cases match.", file=sys.stderr)
        return 2
    pipeline = get_pipeline(args.pipeline)
    name = getattr(pipeline, "name", args.pipeline)
    rows, all_results = run(pipeline, cases, max(1, args.repeats))
    print_table(rows, name, len(cases), max(1, args.repeats), all_results)
    breakdown = print_breakdown(cases, all_results)
    if hasattr(pipeline, "close"):
        pipeline.close()
    if not args.no_save:
        print(f"Saved to {save(rows, all_results, cases, name, args.repeats, breakdown)}")
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
