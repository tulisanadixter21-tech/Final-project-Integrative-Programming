"""SQLite database helpers using strictly parameterized queries."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and Row factory enabled."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path) -> None:
    """Initialize database schema idempotently."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(issued_slips)").fetchall()}
        if "revoked" not in cols:
            conn.execute("ALTER TABLE issued_slips ADD COLUMN revoked INTEGER NOT NULL DEFAULT 0")
        if "revoked_at" not in cols:
            conn.execute("ALTER TABLE issued_slips ADD COLUMN revoked_at TEXT NOT NULL DEFAULT ''")
        if "revoke_reason" not in cols:
            conn.execute("ALTER TABLE issued_slips ADD COLUMN revoke_reason TEXT NOT NULL DEFAULT ''")
        conn.commit()


@contextmanager
def db_session(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a committed/rolled-back SQLite connection."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
