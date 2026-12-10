"""Seed initial staff, admin, and student login accounts into SQLite (no hardcoded secrets)."""

import argparse
import os
import sqlite3

from app.config import get_settings
from app.db import db_session, init_db
from app.security import hash_password, utc_now_iso


DEFAULT_STAFF_AND_ADMINS = [
    ("hub_admin", "admin", "all", "DNSC Hub Administrator"),
    ("reg_staff", "staff", "registrar", "Registrar Office Staff"),
    ("lib_staff", "staff", "library", "Main Library Staff"),
    ("acct_staff", "staff", "accounting", "Accounting & Cashier Staff"),
    ("osa_staff", "staff", "student_affairs", "Office of Student Affairs Staff"),
]


def seed_users(conn: sqlite3.Connection, default_password: str) -> dict[str, int]:
    now = utc_now_iso()
    pw_hash = hash_password(default_password)
    created_staff = 0
    created_students = 0

    for username, role, office, full_name in DEFAULT_STAFF_AND_ADMINS:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO users
                (username, password_hash, role, office, student_id, full_name, created_at)
            VALUES (?, ?, ?, ?, NULL, ?, ?)
            """,
            (username, pw_hash, role, office, full_name, now),
        )
        created_staff += cur.rowcount

    students = conn.execute("SELECT student_id, last_name, first_name FROM students").fetchall()
    for st in students:
        sid = st["student_id"]
        full_name = f"{st['last_name']}, {st['first_name']}"
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO users
                (username, password_hash, role, office, student_id, full_name, created_at)
            VALUES (?, ?, 'student', NULL, ?, ?, ?)
            """,
            (sid, pw_hash, sid, full_name, now),
        )
        created_students += cur.rowcount

    return {"staff_admin_created": created_staff, "students_created": created_students}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Hub user accounts.")
    parser.add_argument(
        "--password",
        default=os.environ.get("SEED_DEFAULT_PASSWORD", ""),
        help="Initial password for seeded accounts (or set SEED_DEFAULT_PASSWORD env var).",
    )
    args = parser.parse_args()
    if not args.password:
        raise SystemExit("Provide --password or set SEED_DEFAULT_PASSWORD in environment.")

    settings = get_settings()
    init_db(settings.db_path)
    with db_session(settings.db_path) as conn:
        counts = seed_users(conn, args.password)
    print(f"Seeded accounts: {counts}")


if __name__ == "__main__":
    main()
