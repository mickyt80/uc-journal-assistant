"""Schema tests: tables exist, rebuild is repeatable, and the CHECK and foreign key rules hold."""

import sqlite3

import pytest

from data.db import connect, init_db, table_names

EXPECTED_TABLES = {
    "claimants", "statements", "journal_messages", "issues", "drafts",
    "proposed_changes", "case_tokens", "agent_runs", "audit_log",
}

CLAIMANT = ("INSERT INTO claimants (name, date_of_birth, work_capability, lcwra_rate, health_declared_on) "
            "VALUES (?, ?, ?, ?, ?)")


@pytest.fixture
def db(tmp_path):
    path = init_db(tmp_path / "test.db")
    conn = connect(path)
    yield conn
    conn.close()


def add_claimant(conn, capability="none", rate=None, declared=None):
    return conn.execute(CLAIMANT, ("Test Person", "1990-01-01", capability, rate, declared)).lastrowid


def test_all_tables_created(db):
    assert set(table_names(db)) == EXPECTED_TABLES


def test_foreign_keys_on(db):
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_rebuild_twice_gives_same_schema_and_empty_tables(tmp_path):
    path = tmp_path / "twice.db"
    init_db(path)
    with connect(path) as conn:
        add_claimant(conn)
        first = conn.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    init_db(path)
    with connect(path) as conn:
        second = conn.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
        assert conn.execute("SELECT COUNT(*) FROM claimants").fetchone()[0] == 0
    assert [tuple(r) for r in first] == [tuple(r) for r in second]


@pytest.mark.parametrize("capability, rate, declared", [
    ("none", None, None),
    ("assessment_pending", None, "2026-05-01"),
    ("lcw", None, "2025-01-10"),
    ("lcwra", "higher", "2025-01-10"),
    ("lcwra", "lower", "2026-05-01"),
])
def test_valid_health_statuses_accepted(db, capability, rate, declared):
    add_claimant(db, capability, rate, declared)


@pytest.mark.parametrize("capability, rate, declared", [
    ("lcwra", None, "2025-01-10"),        # LCWRA without a rate
    ("lcw", "higher", "2025-01-10"),      # rate without LCWRA
    ("lcw", None, None),                  # health status without a declared date
    ("severe", None, "2025-01-10"),       # unknown status
])
def test_invalid_health_statuses_refused(db, capability, rate, declared):
    with pytest.raises(sqlite3.IntegrityError):
        add_claimant(db, capability, rate, declared)


def test_negative_money_refused(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO claimants (name, date_of_birth, housing_costs) VALUES ('X', '1990-01-01', -1)")


def test_statement_total_never_below_zero(db):
    cid = add_claimant(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO statements (claimant_id, period_start, period_end, total) "
                   "VALUES (?, '2026-04-01', '2026-04-30', -100)", (cid,))


def test_foreign_key_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO journal_messages (claimant_id, direction, body, created_at) "
                   "VALUES (999, 'in', 'hello', '2026-12-16T10:00:00')")


def test_unknown_message_status_refused(db):
    cid = add_claimant(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO journal_messages (claimant_id, direction, body, status, created_at) "
                   "VALUES (?, 'in', 'hello', 'done', '2026-12-16T10:00:00')", (cid,))


def test_flags_must_be_json(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO claimants (name, date_of_birth, flags) VALUES ('X', '1990-01-01', 'vulnerable')")


def test_decided_change_needs_decided_at(db):
    cid = add_claimant(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO proposed_changes (claimant_id, field, new_value, status, created_at) "
                   "VALUES (?, 'housing_costs', '75000', 'approved', '2026-12-16T10:00:00')", (cid,))
