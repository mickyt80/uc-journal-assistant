"""Seed the database with synthetic claimants and their statements.

Usage:
    python -m data.seed            # rebuild data/ucj.db from scratch (drops everything first)
    python -m data.seed --path X   # same, for another file

All data is synthetic: invented names, no real people. Health is statuses and dates only.
The claimants are written out by hand as a grid (below), so the data is identical on every run;
nothing is random.

Each claimant has a history over three monthly assessment periods. Period 1 is the starting state;
`changes` says what changes from period 2 or 3 onwards. The claimants row holds the latest state
(period 3), and each statement is the calculator's result for that period's state.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from data.db import connect, init_db  # noqa: E402
from mcp_server.calculator import calculate, circumstances_for, load_rates  # noqa: E402

# Three monthly assessment periods (start, end). Fixed dates so ages and results never drift.
PERIODS: list[tuple[date, date]] = [
    (date(2026, 9, 1), date(2026, 9, 30)),
    (date(2026, 10, 1), date(2026, 10, 31)),
    (date(2026, 11, 1), date(2026, 11, 30)),
]

HEALTH_RULE_CHANGE = date(2026, 4, 6)  # LCWRA rate rules changed for health declared on/after this date


def gbp(pounds: float) -> int:
    """Pounds to pence, for readable figures in the grid."""
    return round(pounds * 100)


@dataclass
class Spec:
    id: int
    name: str
    group: str  # grid group, for the summary and tests
    date_of_birth: str
    partner_date_of_birth: str | None = None
    children: int = 0
    housing_costs: int = 0
    earnings: int = 0
    work_capability: str = "none"
    lcwra_rate: str | None = None
    health_declared_on: str | None = None
    flags: list[str] = field(default_factory=list)
    deductions: list[tuple[str, int]] = field(default_factory=list)
    changes: dict[int, dict] = field(default_factory=dict)  # period number (2 or 3) -> fields that change
    story: str = ""  # what a payment query could ask about


# fmt: off
CLAIMANTS: list[Spec] = [
    # ---- No health condition (5) + total-floors-at-zero and under-25 cases
    Spec(1, "Alex Marlow", "none", "1996-02-14", housing_costs=gbp(600),
         changes={3: {"housing_costs": gbp(650)}},
         story="rent up £50 in period 3 (at the evidence threshold, not above it)"),
    Spec(2, "Bea Hollins", "none", "2003-01-09", earnings=gbp(800),
         changes={2: {"earnings": gbp(600)}},
         story="single under 25, earnings fell in period 2, no work allowance"),
    Spec(3, "Cal Penrose", "none", "1992-07-03", partner_date_of_birth="1995-03-22",
         children=2, housing_costs=gbp(850), earnings=gbp(1500),
         changes={2: {"deductions": [("advance repayment", gbp(45))]}},
         story="couple with children; advance repayment starts in period 2"),
    Spec(4, "Dana Fairley", "none", "2004-05-30", partner_date_of_birth="2002-11-11",
         children=1, flags=["vulnerable"],
         story="couple both under 25, one child, no income; vulnerable"),
    Spec(5, "Eli Strand", "none", "1981-09-19", children=1, housing_costs=gbp(720), earnings=gbp(1100),
         changes={3: {"housing_costs": gbp(800)}},
         story="rent up £80 in period 3 (above the evidence threshold)"),

    # ---- Assessment pending (3): one declared before 6 April 2026, two after
    Spec(6, "Fen Oakes", "assessment_pending", "1988-04-02", housing_costs=gbp(550),
         work_capability="assessment_pending", health_declared_on="2026-03-02",
         story="pending since before 6 April 2026"),
    Spec(7, "Gil Rowan", "assessment_pending", "1999-06-25", earnings=gbp(500),
         health_declared_on="2026-09-20",
         changes={2: {"work_capability": "assessment_pending"}},
         story="reported health in period 1, pending from period 2; no work allowance yet"),
    Spec(8, "Hal Brierley", "assessment_pending", "1974-12-08", partner_date_of_birth="1977-08-14",
         housing_costs=gbp(700), earnings=gbp(900),
         work_capability="assessment_pending", health_declared_on="2026-06-05",
         deductions=[("overpayment recovery", gbp(25))],
         story="couple, pending; overpayment recovery every period"),

    # ---- LCW (3)
    Spec(9, "Ivy Calder", "lcw", "1985-10-30", housing_costs=gbp(500), earnings=gbp(900),
         work_capability="lcw", health_declared_on="2025-05-12",
         story="LCW with rent and earnings: £427 work allowance"),
    Spec(10, "Jo Whitlock", "lcw", "1993-03-17",
         work_capability="lcw", health_declared_on="2025-11-03",
         story="LCW, no rent, no earnings: LCW adds no amount"),
    Spec(11, "Kit Varley", "lcw", "1997-08-08", earnings=gbp(1000),
         work_capability="lcw", health_declared_on="2024-02-12",
         changes={3: {"earnings": gbp(1200)}},
         story="LCW, no rent: £710 work allowance; earnings up in period 3"),

    # ---- LCWRA higher (4): declared before 6 April 2026, one couple
    Spec(12, "Lou Ashby", "lcwra_higher", "1970-01-23", housing_costs=gbp(480),
         work_capability="lcwra", lcwra_rate="higher", health_declared_on="2023-05-01",
         flags=["vulnerable"],
         story="LCWRA higher with rent; vulnerable"),
    Spec(13, "Max Tennant", "lcwra_higher", "1965-04-11", partner_date_of_birth="1968-09-02",
         housing_costs=gbp(650),
         work_capability="lcwra", lcwra_rate="higher", health_declared_on="2022-10-17",
         story="couple, LCWRA higher"),
    Spec(14, "Nia Pryce", "lcwra_higher", "1987-11-28", earnings=gbp(1000),
         work_capability="lcwra", lcwra_rate="higher", health_declared_on="2025-09-09",
         changes={3: {"deductions": [("advance repayment", gbp(60))]}},
         story="LCWRA higher with earnings; advance repayment starts in period 3"),
    Spec(15, "Ola Kirkby", "lcwra_higher", "1979-06-06", children=2, housing_costs=gbp(900),
         work_capability="lcwra", lcwra_rate="higher", health_declared_on="2026-01-20",
         story="LCWRA higher with children and rent"),

    # ---- LCWRA lower (3): declared on or after 6 April 2026
    Spec(16, "Pat Lyle", "lcwra_lower", "1991-02-19", housing_costs=gbp(520),
         work_capability="lcwra", lcwra_rate="lower", health_declared_on="2026-04-20",
         story="LCWRA lower with rent"),
    Spec(17, "Quin Ellery", "lcwra_lower", "1996-07-15", earnings=gbp(1000),
         work_capability="lcwra", lcwra_rate="lower", health_declared_on="2026-05-11",
         story="LCWRA lower with earnings, no rent: £710 work allowance"),
    Spec(18, "Ren Saltash", "lcwra_lower", "1982-10-04", housing_costs=gbp(610),
         work_capability="assessment_pending", health_declared_on="2026-06-03",
         changes={3: {"work_capability": "lcwra", "lcwra_rate": "lower"}},
         story="pending in periods 1-2; LCWRA lower starts in period 3"),

    # ---- Extra edge cases (2)
    Spec(19, "Sol Haddon", "none", "2002-12-01",
         deductions=[("overpayment recovery", gbp(30))],
         story="single under 25, no income, overpayment recovery"),
    Spec(20, "Tam Whitby", "none", "1995-05-21", earnings=gbp(3000),
         changes={3: {"earnings": gbp(600)}},
         story="high earnings: total £0 in periods 1-2; earnings fall in period 3, payment restarts"),
]
# fmt: on

STATE_FIELDS = ("date_of_birth", "partner_date_of_birth", "children", "housing_costs", "earnings",
                "work_capability", "lcwra_rate", "deductions")


def history(spec: Spec) -> list[dict]:
    """The claimant's state in each period (period 1 first), with changes applied from their period on."""
    state = {f: getattr(spec, f) for f in STATE_FIELDS}
    states = []
    for number in range(1, len(PERIODS) + 1):
        state = {**state, **spec.changes.get(number, {})}
        states.append(dict(state))
    return states


def statement_for(state: dict, period: tuple[date, date], rates) -> dict:
    start, end = period
    b = calculate(circumstances_for(state, start, state["deductions"]), rates)
    amount = {l.name: l.amount for l in b.lines}
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "standard_allowance": amount.get("Standard allowance", 0),
        "child_amount": amount.get("Child amount", 0),
        "housing": amount.get("Housing amount", 0),
        "lcwra_element": amount.get("LCWRA amount", 0),
        "work_allowance_applied": b.work_allowance,
        "earnings": b.earnings,
        "earnings_deduction": b.earnings_deduction,
        "other_deductions": sum(d for _, d in state["deductions"]),
        "total": b.total,
    }


def seed(path: Path | str | None = None) -> Path:
    db_path = init_db(path)
    rates = load_rates()
    with connect(db_path) as conn:
        for spec in CLAIMANTS:
            latest = history(spec)[-1]
            conn.execute(
                "INSERT INTO claimants (id, name, date_of_birth, partner_date_of_birth, children, "
                "housing_costs, earnings, work_capability, lcwra_rate, health_declared_on, flags) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (spec.id, spec.name, spec.date_of_birth, latest["partner_date_of_birth"],
                 latest["children"], latest["housing_costs"], latest["earnings"],
                 latest["work_capability"], latest["lcwra_rate"], spec.health_declared_on,
                 json.dumps(spec.flags)),
            )
            for state, period in zip(history(spec), PERIODS):
                s = statement_for(state, period, rates)
                conn.execute(
                    f"INSERT INTO statements (claimant_id, {', '.join(s)}) "
                    f"VALUES (?, {', '.join('?' * len(s))})",
                    (spec.id, *s.values()),
                )
    return db_path


def _summary(db_path: Path) -> None:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT c.id, c.name, c.work_capability, c.lcwra_rate, c.flags, "
            "GROUP_CONCAT(printf('%.2f', s.total / 100.0), '  ') AS totals "
            "FROM claimants c JOIN statements s ON s.claimant_id = c.id "
            "GROUP BY c.id ORDER BY c.id"
        ).fetchall()
        n_statements = conn.execute("SELECT COUNT(*) FROM statements").fetchone()[0]
    print(f"Seeded {db_path}: {len(rows)} claimants, {n_statements} statements\n")
    print(f"{'id':>3}  {'name':14} {'health':20} {'flags':16} totals P1 / P2 / P3 (£)")
    for r in rows:
        health = r["work_capability"] + (f" ({r['lcwra_rate']})" if r["lcwra_rate"] else "")
        flags = ", ".join(json.loads(r["flags"])) or "-"
        print(f"{r['id']:>3}  {r['name']:14} {health:20} {flags:16} {r['totals']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild the database with synthetic claimants.")
    parser.add_argument("--path", help="database file (default: UCJ_DB_PATH or data/ucj.db)")
    args = parser.parse_args()
    _summary(seed(args.path))
