"""Seed data tests: grid coverage, statements match the calculator, and rebuilds are identical."""

import json
from datetime import date

import pytest

from data.db import connect
from data.seed import CLAIMANTS, HEALTH_RULE_CHANGE, PERIODS, history, seed, statement_for
from mcp_server.calculator import load_rates

RATES = load_rates()


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = seed(tmp_path_factory.mktemp("seed") / "seed.db")
    conn = connect(path)
    yield conn
    conn.close()


def claimants(db):
    return [dict(r) for r in db.execute("SELECT * FROM claimants ORDER BY id")]


def dump(path):
    with connect(path) as conn:
        return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")]
                for t in ("claimants", "statements")}


# ------------------------------------------------------------------ size and repeatability
def test_twenty_claimants_three_statements_each(db):
    assert db.execute("SELECT COUNT(*) FROM claimants").fetchone()[0] == 20
    counts = db.execute("SELECT COUNT(*) FROM statements GROUP BY claimant_id").fetchall()
    assert len(counts) == 20 and all(c[0] == 3 for c in counts)


def test_rebuild_gives_identical_data(tmp_path):
    first = dump(seed(tmp_path / "a.db"))
    second = dump(seed(tmp_path / "a.db"))  # same file again: dropped and rebuilt
    assert first == second


# ------------------------------------------------------------------ grid coverage
def test_group_counts_match_plan():
    groups = [s.group for s in CLAIMANTS]
    assert groups.count("assessment_pending") == 3
    assert groups.count("lcw") == 3
    assert groups.count("lcwra_higher") == 4
    assert groups.count("lcwra_lower") == 3
    assert groups.count("none") >= 5


def test_every_health_status_present(db):
    found = {(c["work_capability"], c["lcwra_rate"]) for c in claimants(db)}
    assert found >= {("none", None), ("assessment_pending", None), ("lcw", None),
                     ("lcwra", "higher"), ("lcwra", "lower")}


def test_health_declared_before_and_after_6_april_2026(db):
    declared = [date.fromisoformat(c["health_declared_on"]) for c in claimants(db) if c["health_declared_on"]]
    assert any(d < HEALTH_RULE_CHANGE for d in declared)
    assert any(d >= HEALTH_RULE_CHANGE for d in declared)


def test_lcwra_rate_follows_declaration_date(db):
    for c in claimants(db):
        if c["work_capability"] == "lcwra":
            before = date.fromisoformat(c["health_declared_on"]) < HEALTH_RULE_CHANGE
            assert c["lcwra_rate"] == ("higher" if before else "lower"), c["name"]


def test_assessment_pending_one_before_two_after():
    pending = [s for s in CLAIMANTS if s.group == "assessment_pending"]
    before = [s for s in pending if date.fromisoformat(s.health_declared_on) < HEALTH_RULE_CHANGE]
    assert (len(before), len(pending) - len(before)) == (1, 2)


def test_one_lcwra_higher_couple():
    assert any(s.group == "lcwra_higher" and s.partner_date_of_birth for s in CLAIMANTS)


def test_household_mix(db):
    rows = claimants(db)
    for predicate, label in [
        (lambda c: c["partner_date_of_birth"] is None, "single"),
        (lambda c: c["partner_date_of_birth"] is not None, "couple"),
        (lambda c: c["children"] > 0, "children"),
        (lambda c: c["children"] == 0, "no children"),
        (lambda c: c["housing_costs"] > 0, "housing"),
        (lambda c: c["housing_costs"] == 0, "no housing"),
        (lambda c: c["earnings"] > 0, "earnings"),
        (lambda c: c["earnings"] == 0, "no earnings"),
    ]:
        assert any(predicate(c) for c in rows), f"no claimant with {label}"


def test_some_have_deductions(db):
    assert db.execute("SELECT COUNT(DISTINCT claimant_id) FROM statements WHERE other_deductions > 0").fetchone()[0] >= 2


def test_two_vulnerable_overlapping_other_groups(db):
    vulnerable = [c for c in claimants(db) if "vulnerable" in json.loads(c["flags"])]
    assert len(vulnerable) == 2
    assert {c["work_capability"] for c in vulnerable} != {"none"}  # overlaps a health group


def test_changes_between_periods_cover_each_kind():
    changed = {field for s in CLAIMANTS for change in s.changes.values() for field in change}
    assert {"housing_costs", "earnings", "deductions", "work_capability"} <= changed
    # LCWRA starts for someone
    assert any(h[0]["work_capability"] != "lcwra" and h[-1]["work_capability"] == "lcwra"
               for h in map(history, CLAIMANTS))


def test_a_rent_rise_above_the_evidence_threshold_exists():
    rises = [h[-1]["housing_costs"] - h[0]["housing_costs"] for h in map(history, CLAIMANTS)]
    assert any(r > RATES.rent_evidence_threshold for r in rises)


# ------------------------------------------------------------------ correctness
def test_statements_match_calculator(db):
    for spec in CLAIMANTS:
        rows = db.execute("SELECT * FROM statements WHERE claimant_id = ? ORDER BY period_start", (spec.id,)).fetchall()
        for row, state, period in zip(rows, history(spec), PERIODS):
            expected = statement_for(state, period, RATES)
            assert {k: row[k] for k in expected} == expected, f"claimant {spec.id} {period[0]}"


def test_claimant_row_is_latest_state(db):
    for spec, row in zip(CLAIMANTS, claimants(db)):
        latest = history(spec)[-1]
        for field in ("children", "housing_costs", "earnings", "work_capability", "lcwra_rate"):
            assert row[field] == latest[field], f"claimant {spec.id} {field}"


def test_hand_checked_totals(db):
    # Worked by hand from 2026/27 rates.
    expected = {
        9: [66475] * 3,                # LCW, rent £500, earnings £900 → £664.75
        17: [48266] * 3,               # LCWRA lower, earnings £1,000, no rent → £482.66
        18: [103490, 103490, 125216],  # LCWRA lower (£217.26) starts in period 3
        20: [0, 0, 9490],              # earnings £3,000 → £0; £600 in period 3 → £94.90
    }
    for cid, totals in expected.items():
        got = [r[0] for r in db.execute("SELECT total FROM statements WHERE claimant_id = ? ORDER BY period_start", (cid,))]
        assert got == totals, f"claimant {cid}"


def test_no_health_details_stored(db):
    columns = {r[1] for r in db.execute("PRAGMA table_info(claimants)")}
    assert not columns & {"condition", "diagnosis", "medical_notes", "health_condition"}
    allowed_flags = {"vulnerable"}
    for c in claimants(db):
        assert set(json.loads(c["flags"])) <= allowed_flags
