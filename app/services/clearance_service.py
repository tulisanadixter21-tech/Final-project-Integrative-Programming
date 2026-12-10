"""Clearance computation, office sign-off/hold, and Student Affairs manual entry service."""

import sqlite3
from typing import Any, Optional

from app.security import (
    ValidationError,
    append_audit_log,
    utc_now_iso,
    validate_office,
    validate_safe_text,
    validate_status,
    validate_student_id,
)

OFFICE_ORDER = ("registrar", "library", "accounting", "student_affairs")

PREREQ_OFFICE_LABELS = {
    "library": "Main Library",
    "accounting": "Accounting & Cashier",
    "student_affairs": "Student Affairs (OSA)",
}


def sync_registrar_prerequisite_holds(
    conn: sqlite3.Connection,
    actor_username: str = "system_gate",
) -> int:
    """Ensure Registrar starts/stays on HOLD whenever any prerequisite office has a HOLD."""
    now = utc_now_iso()
    reg_cleared = conn.execute(
        "SELECT student_id FROM clearances WHERE office = 'registrar' AND status = 'CLEARED'"
    ).fetchall()
    updated = 0
    for row in reg_cleared:
        sid = row["student_id"]
        pending = conn.execute(
            """
            SELECT office FROM clearances
            WHERE student_id = ?
              AND office IN ('library', 'accounting', 'student_affairs')
              AND status != 'CLEARED'
            """,
            (sid,),
        ).fetchall()
        if not pending:
            continue
        pending_names = ", ".join(PREREQ_OFFICE_LABELS.get(p["office"], p["office"]) for p in pending)
        reason = f"Awaiting prerequisite office clearances: {pending_names}"
        conn.execute(
            """
            UPDATE clearances
            SET status = 'HOLD', reason = ?, source_ref = 'sequential_gate', updated_by = ?, updated_at = ?
            WHERE student_id = ? AND office = 'registrar'
            """,
            (reason, actor_username, now, sid),
        )
        updated += 1
    return updated


def refresh_registrar_handoff_for_student(
    conn: sqlite3.Connection,
    student_id: str,
    actor_username: str = "sequential_gate",
) -> None:
    """Keep Registrar status/reason in sync after prerequisite office changes."""
    st = conn.execute(
        "SELECT registrar_status FROM students WHERE student_id = ?",
        (student_id,),
    ).fetchone()
    if st is None or str(st["registrar_status"]).upper() != "ENROLLED":
        return

    reg_row = conn.execute(
        "SELECT status, reason FROM clearances WHERE student_id = ? AND office = 'registrar'",
        (student_id,),
    ).fetchone()
    if reg_row is None:
        return

    pending = conn.execute(
        """
        SELECT office FROM clearances
        WHERE student_id = ?
          AND office IN ('library', 'accounting', 'student_affairs')
          AND status != 'CLEARED'
        """,
        (student_id,),
    ).fetchall()
    now = utc_now_iso()
    if pending:
        pending_names = ", ".join(PREREQ_OFFICE_LABELS.get(p["office"], p["office"]) for p in pending)
        reason = f"Awaiting prerequisite office clearances: {pending_names}"
        conn.execute(
            """
            UPDATE clearances
            SET status = 'HOLD', reason = ?, source_ref = 'sequential_gate', updated_by = ?, updated_at = ?
            WHERE student_id = ? AND office = 'registrar'
            """,
            (reason, actor_username, now, student_id),
        )
    elif reg_row["status"] != "CLEARED":
        conn.execute(
            """
            UPDATE clearances
            SET reason = 'Ready for Final Registrar Sign-Off',
                source_ref = 'sequential_gate',
                updated_by = ?,
                updated_at = ?
            WHERE student_id = ? AND office = 'registrar'
            """,
            (actor_username, now, student_id),
        )


def sync_all_registrar_handoffs(
    conn: sqlite3.Connection,
    actor_username: str = "system_gate",
) -> None:
    """Revoke slips on newly imported holds and synchronize Registrar handoff states across all students."""
    held_rows = conn.execute(
        """
        SELECT DISTINCT student_id, office, reason
        FROM clearances
        WHERE office IN ('library', 'accounting', 'student_affairs')
          AND status != 'CLEARED'
        """
    ).fetchall()
    for hr in held_rows:
        revoke_student_slips(conn, hr["student_id"], f"{hr['office']}: {hr['reason']}")

    student_rows = conn.execute("SELECT student_id FROM students").fetchall()
    for sr in student_rows:
        refresh_registrar_handoff_for_student(conn, sr["student_id"], actor_username=actor_username)


def revoke_student_slips(conn: sqlite3.Connection, student_id: str, reason: str) -> None:
    """Revoke any previously active QR clearance slips when a hold is placed."""
    conn.execute(
        """
        UPDATE issued_slips
        SET revoked = 1, revoked_at = ?, revoke_reason = ?
        WHERE student_id = ? AND revoked = 0
        """,
        (utc_now_iso(), reason[:250], student_id),
    )


def get_student_clearance_summary(conn: sqlite3.Connection, student_id: str) -> Optional[dict[str, Any]]:
    clean_id = validate_student_id(student_id)
    student = conn.execute("SELECT * FROM students WHERE student_id = ?", (clean_id,)).fetchone()
    if student is None:
        return None

    rows = conn.execute(
        "SELECT office, status, reason, source_ref, updated_by, updated_at FROM clearances WHERE student_id = ?",
        (clean_id,),
    ).fetchall()
    by_office = {r["office"]: dict(r) for r in rows}

    offices_list: list[dict[str, Any]] = []
    hold_reasons: list[str] = []
    for office in OFFICE_ORDER:
        rec = by_office.get(
            office,
            {
                "office": office,
                "status": "HOLD",
                "reason": "Clearance record pending initialization",
                "source_ref": "none",
                "updated_by": "system",
                "updated_at": student["synced_at"],
            },
        )
        offices_list.append(rec)
        if rec["status"] != "CLEARED":
            hold_reasons.append(f"{office}: {rec['reason']}")

    osa_row = conn.execute(
        "SELECT org_memberships, unreturned_equipment, notes, updated_by, updated_at "
        "FROM student_affairs_records WHERE student_id = ?",
        (clean_id,),
    ).fetchone()

    overall_status = "CLEARED" if not hold_reasons else "HOLD"
    return {
        "student_id": student["student_id"],
        "full_name": f"{student['last_name']}, {student['first_name']} {student['middle_initial']}.".strip(),
        "last_name": student["last_name"],
        "first_name": student["first_name"],
        "middle_initial": student["middle_initial"],
        "program_code": student["program_code"],
        "program_name": student["program_name"],
        "year_level": int(student["year_level"]),
        "email": student["email"],
        "registrar_status": student["registrar_status"],
        "overall_status": overall_status,
        "hold_reasons": hold_reasons,
        "offices": offices_list,
        "student_affairs_detail": dict(osa_row) if osa_row else None,
    }


def redact_student_for_office(summary: dict[str, Any], staff_office: str) -> dict[str, Any]:
    """Restrict a student clearance record strictly to a staff member's assigned office module."""
    clean_office = validate_office(staff_office)
    scoped_offices = [o for o in summary["offices"] if o["office"] == clean_office]
    scoped_status = scoped_offices[0]["status"] if scoped_offices else "HOLD"
    scoped_holds = [
        f"{clean_office}: {o['reason']}" for o in scoped_offices if o["status"] != "CLEARED"
    ]
    return {
        "student_id": summary["student_id"],
        "full_name": summary["full_name"],
        "last_name": summary["last_name"],
        "first_name": summary["first_name"],
        "middle_initial": summary["middle_initial"],
        "program_code": summary["program_code"],
        "program_name": summary["program_name"],
        "year_level": summary["year_level"],
        "email": summary["email"],
        "registrar_status": summary["registrar_status"],
        "office_scope": clean_office,
        "overall_status": scoped_status,
        "hold_reasons": scoped_holds,
        "offices": scoped_offices,
        "student_affairs_detail": (
            summary["student_affairs_detail"] if clean_office == "student_affairs" else None
        ),
    }


def list_all_clearances(
    conn: sqlite3.Connection,
    office_filter: Optional[str] = None,
    status_filter: Optional[str] = None,
    program_filter: Optional[str] = None,
) -> list[dict[str, Any]]:
    query = "SELECT student_id FROM students"
    params: list[Any] = []
    if program_filter:
        query += " WHERE program_code = ?"
        params.append(program_filter.strip().upper())
    query += " ORDER BY last_name ASC, first_name ASC"

    student_ids = [r["student_id"] for r in conn.execute(query, params).fetchall()]
    results: list[dict[str, Any]] = []
    clean_office = validate_office(office_filter) if office_filter else None
    clean_status = validate_status(status_filter) if status_filter else None

    for sid in student_ids:
        summary = get_student_clearance_summary(conn, sid)
        if summary is None:
            continue
        if clean_office and clean_status:
            office_match = any(
                o["office"] == clean_office and o["status"] == clean_status
                for o in summary["offices"]
            )
            if not office_match:
                continue
        elif clean_status and summary["overall_status"] != clean_status:
            continue
        results.append(summary)
    return results


def update_office_clearance(
    conn: sqlite3.Connection,
    student_id: str,
    office: str,
    status: str,
    reason: str,
    actor_username: str,
    actor_role: str,
    actor_office: str,
) -> dict[str, Any]:
    clean_id = validate_student_id(student_id)
    clean_office = validate_office(office)
    clean_status = validate_status(status)
    clean_reason = validate_safe_text(
        reason,
        field_name="reason",
        required=(clean_status == "HOLD"),
        max_len=250,
    )
    if not clean_reason and clean_status == "CLEARED":
        clean_reason = f"Cleared by {actor_username}"

    exists = conn.execute("SELECT 1 FROM students WHERE student_id = ?", (clean_id,)).fetchone()
    if exists is None:
        raise LookupError(f"Student '{clean_id}' not found")

    if clean_office == "registrar" and clean_status == "CLEARED":
        pending_rows = conn.execute(
            """
            SELECT office
            FROM clearances
            WHERE student_id = ?
              AND office IN ('library', 'accounting', 'student_affairs')
              AND status != 'CLEARED'
            """,
            (clean_id,),
        ).fetchall()
        if pending_rows:
            labels = {
                "library": "Main Library",
                "accounting": "Accounting & Cashier",
                "student_affairs": "Student Affairs (OSA)",
            }
            pending_names = ", ".join(labels.get(r["office"], r["office"]) for r in pending_rows)
            raise ValidationError(
                f"Registrar clearance requires all prerequisite offices to be cleared first (pending: {pending_names})."
            )

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO clearances
            (student_id, office, status, reason, source_ref, updated_by, updated_at)
        VALUES (?, ?, ?, ?, 'staff_action', ?, ?)
        ON CONFLICT(student_id, office) DO UPDATE SET
            status = excluded.status,
            reason = excluded.reason,
            source_ref = 'staff_action',
            updated_by = excluded.updated_by,
            updated_at = excluded.updated_at
        """,
        (clean_id, clean_office, clean_status, clean_reason, actor_username, now),
    )

    action = "SIGN_OFF" if clean_status == "CLEARED" else "HOLD"
    if clean_status == "HOLD":
        revoke_student_slips(conn, clean_id, f"{clean_office}: {clean_reason}")
    if clean_office != "registrar":
        refresh_registrar_handoff_for_student(conn, clean_id, actor_username=actor_username)
    append_audit_log(
        conn,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_office=actor_office,
        action=action,
        target_student_id=clean_id,
        office=clean_office,
        details=clean_reason,
    )
    summary = get_student_clearance_summary(conn, clean_id)
    assert summary is not None
    return summary


def upsert_student_affairs_entry(
    conn: sqlite3.Connection,
    student_id: str,
    org_memberships: str,
    unreturned_equipment: int,
    notes: str,
    actor_username: str,
    actor_role: str,
    actor_office: str,
) -> dict[str, Any]:
    clean_id = validate_student_id(student_id)
    if unreturned_equipment < 0 or unreturned_equipment > 100:
        raise ValidationError("unreturned_equipment must be between 0 and 100")

    orgs = validate_safe_text(org_memberships, field_name="org_memberships", required=False, max_len=200)
    clean_notes = validate_safe_text(notes, field_name="notes", required=False, max_len=250)

    exists = conn.execute("SELECT 1 FROM students WHERE student_id = ?", (clean_id,)).fetchone()
    if exists is None:
        raise LookupError(f"Student '{clean_id}' not found")

    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO student_affairs_records
            (student_id, org_memberships, unreturned_equipment, notes, updated_by, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(student_id) DO UPDATE SET
            org_memberships = excluded.org_memberships,
            unreturned_equipment = excluded.unreturned_equipment,
            notes = excluded.notes,
            updated_by = excluded.updated_by,
            updated_at = excluded.updated_at
        """,
        (clean_id, orgs, unreturned_equipment, clean_notes, actor_username, now),
    )

    if unreturned_equipment > 0:
        status = "HOLD"
        reason = f"{unreturned_equipment} unreturned OSA equipment item(s)"
        if clean_notes:
            reason = f"{reason}: {clean_notes}"
        revoke_student_slips(conn, clean_id, f"student_affairs: {reason}")
    else:
        status = "CLEARED"
        reason = clean_notes or (f"Cleared ({orgs})" if orgs else "No pending Student Affairs obligations")

    conn.execute(
        """
        INSERT INTO clearances
            (student_id, office, status, reason, source_ref, updated_by, updated_at)
        VALUES (?, 'student_affairs', ?, ?, 'osa_web_form', ?, ?)
        ON CONFLICT(student_id, office) DO UPDATE SET
            status = excluded.status,
            reason = excluded.reason,
            source_ref = 'osa_web_form',
            updated_by = excluded.updated_by,
            updated_at = excluded.updated_at
        """,
        (clean_id, status, reason, actor_username, now),
    )
    refresh_registrar_handoff_for_student(conn, clean_id, actor_username=actor_username)

    append_audit_log(
        conn,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_office=actor_office,
        action="STUDENT_AFFAIRS_UPDATE",
        target_student_id=clean_id,
        office="student_affairs",
        details=f"orgs='{orgs}', unreturned_equipment={unreturned_equipment}, status={status}",
    )
    summary = get_student_clearance_summary(conn, clean_id)
    assert summary is not None
    return summary
