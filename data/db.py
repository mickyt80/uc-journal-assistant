"""Database helpers: open a connection and (re)build the schema.

Usage:
    python -m data.db            # drop and recreate all tables in the configured database
    python -m data.db --path X   # same, for another file (e.g. a temporary copy)
"""

import argparse
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import settings  # noqa: E402

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database with foreign keys on and rows readable by column name."""
    db_path = Path(path) if path else settings.db_path
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path: Path | str | None = None) -> Path:
    """Drop and recreate every table. Returns the database path."""
    db_path = Path(path) if path else settings.db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        # Foreign keys off while dropping, so the order of drops cannot fail.
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(SCHEMA_PATH.read_text())
        conn.execute("PRAGMA foreign_keys = ON")
    return db_path


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    return [r["name"] for r in rows]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Drop and recreate the database schema.")
    parser.add_argument("--path", help="database file (default: UCJ_DB_PATH or data/ucj.db)")
    args = parser.parse_args()
    db_path = init_db(args.path)
    with connect(db_path) as conn:
        names = table_names(conn)
    print(f"Schema created in {db_path}")
    print(f"{len(names)} tables: {', '.join(names)}")
