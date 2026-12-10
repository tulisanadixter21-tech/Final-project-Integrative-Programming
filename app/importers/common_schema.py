"""Common clearance schema, validation helpers, and reject-log persistence (R9)."""

from dataclasses import dataclass
import sqlite3

from app.security import append_audit_log, utc_now_iso, validate_office, validate_status, validate_student_id


@dataclass(frozen=True)
class ClearanceImportRecord:
    """Normalized record produced by every office adapter before DB persistence."""

    student_id: str
    office: str
    status: str
    reason: str
    source_ref: str


def student_exists(conn: sqlite3.Connection, student_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM students WHERE student_id = ?", (student_id,)).fetchone()
    return row is not None


def log_reject(
    conn: sqlite3.Connection,
    batch_id: str,
    source: str,
    file_name: str,
    row_ref: str,
    raw_data: str,
    reason: str,
) -> None:
    conn.execute(
        """
        INSERT INTO reject_log
            (batch_id, source, file_name, row_ref, raw_data, reason, logged_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (batch_id, source, file_name, row_ref, raw_data[:1000], reason, utc_now_iso()),
    )


def apply_clearance_record(
    conn: sqlite3.Connection,
    record: ClearanceImportRecord,
    actor_username: str = "automation_importer",
) -> None:
    student_id = validate_student_id(record.student_id)
    office = validate_office(record.office)
    status = validate_status(record.status)
    now = utc_now_iso()

    conn.execute(
        """
        INSERT INTO clearances
            (student_id, office, status, reason, source_ref, updated_by, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(student_id, office) DO UPDATE SET
            status = excluded.status,
            reason = excluded.reason,
            source_ref = excluded.source_ref,
            updated_by = excluded.updated_by,
            updated_at = excluded.updated_at
        """,
        (student_id, office, status, record.reason, record.source_ref, actor_username, now),
    )

    action = "IMPORT_CLEARED" if status == "CLEARED" else "IMPORT_HOLD"
    if status == "HOLD":
        conn.execute(
            """
            UPDATE issued_slips
            SET revoked = 1, revoked_at = ?, revoke_reason = ?
            WHERE student_id = ? AND revoked = 0
            """,
            (now, f"{office}: {record.reason}"[:250], student_id),
        )
    append_audit_log(
        conn,
        actor_username=actor_username,
        actor_role="staff",
        actor_office=office,
        action=action,
        target_student_id=student_id,
        office=office,
        details=f"{record.source_ref}: {record.reason}",
    )
