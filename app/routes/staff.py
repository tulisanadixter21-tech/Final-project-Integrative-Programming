"""Staff & OSA endpoints for reviewing students, signing off, placing holds, and manual OSA entries (R7, R12, R16)."""

import sqlite3
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.deps import get_db, require_roles
from app.security import ValidationError, append_audit_log, utc_now_iso, validate_office, validate_safe_text
from app.services.clearance_service import (
    list_all_clearances,
    redact_student_for_office,
    update_office_clearance,
    upsert_student_affairs_entry,
)

router = APIRouter(prefix="/api/staff", tags=["staff"])


class ClearanceUpdateRequest(BaseModel):
    office: str
    status: str
    reason: str = ""


class BulkClearanceRequest(BaseModel):
    student_ids: list[str]
    office: str
    status: str
    reason: str = ""


class StudentAffairsRequest(BaseModel):
    org_memberships: str = ""
    unreturned_equipment: int = 0
    notes: str = ""


class AnnouncementRequest(BaseModel):
    title: str
    message: str


@router.get("/students")
def list_students(
    office: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    program: Optional[str] = Query(default=None),
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    is_staff = user["role"] == "staff"
    staff_office = (user.get("office") or "").lower()

    if office:
        try:
            requested_office = validate_office(office)
        except ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if is_staff and requested_office != staff_office:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Staff assigned to '{staff_office}' can only access the '{staff_office}' module",
            )
        effective_office: Optional[str] = requested_office
    else:
        effective_office = staff_office if is_staff else None

    try:
        records = list_all_clearances(
            conn,
            office_filter=effective_office,
            status_filter=status_filter,
            program_filter=program,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if is_staff:
        records = [redact_student_for_office(r, staff_office) for r in records]

    return {
        "count": len(records),
        "office_scope": staff_office if is_staff else "all",
        "students": records,
    }


@router.post("/clearances/{student_id}")
def sign_off_or_hold(
    student_id: str,
    body: ClearanceUpdateRequest,
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    try:
        requested_office = validate_office(body.office)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    staff_office = (user.get("office") or "").lower()
    if user["role"] == "staff" and staff_office != requested_office:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Staff assigned to '{staff_office}' cannot modify '{requested_office}' clearance",
        )

    try:
        updated = update_office_clearance(
            conn,
            student_id=student_id,
            office=requested_office,
            status=body.status,
            reason=body.reason,
            actor_username=user["sub"],
            actor_role=user["role"],
            actor_office=staff_office or "all",
        )
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if user["role"] == "staff":
        return redact_student_for_office(updated, staff_office)
    return updated


@router.post("/bulk-clearances")
def bulk_sign_off_or_hold(
    body: BulkClearanceRequest,
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    if not body.student_ids or len(body.student_ids) > 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide between 1 and 100 student_ids",
        )
    try:
        requested_office = validate_office(body.office)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    staff_office = (user.get("office") or "").lower()
    if user["role"] == "staff" and staff_office != requested_office:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Staff assigned to '{staff_office}' cannot modify '{requested_office}' clearance",
        )

    updated_ids: list[str] = []
    for sid in body.student_ids:
        try:
            update_office_clearance(
                conn,
                student_id=sid,
                office=requested_office,
                status=body.status,
                reason=body.reason,
                actor_username=user["sub"],
                actor_role=user["role"],
                actor_office=staff_office or "all",
            )
            updated_ids.append(sid)
        except ValidationError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return {"updated_count": len(updated_ids), "office": requested_office, "status": body.status.upper(), "student_ids": updated_ids}


@router.post("/student-affairs/{student_id}")
def update_student_affairs(
    student_id: str,
    body: StudentAffairsRequest,
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    staff_office = (user.get("office") or "").lower()
    if user["role"] == "staff" and staff_office != "student_affairs":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Student Affairs (OSA) staff or admin can submit OSA records",
        )

    try:
        updated = upsert_student_affairs_entry(
            conn,
            student_id=student_id,
            org_memberships=body.org_memberships,
            unreturned_equipment=body.unreturned_equipment,
            notes=body.notes,
            actor_username=user["sub"],
            actor_role=user["role"],
            actor_office=staff_office or "all",
        )
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if user["role"] == "staff":
        return redact_student_for_office(updated, staff_office)
    return updated


def _require_registrar_or_admin(user: dict) -> str:
    staff_office = (user.get("office") or "").lower()
    if user["role"] == "staff" and staff_office != "registrar":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Registrar staff or Admin can manage announcements",
        )
    return staff_office or "all"


@router.get("/announcements")
def list_announcements(
    _user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    rows = conn.execute(
        "SELECT id, title, message, posted_by, created_at FROM announcements ORDER BY id DESC LIMIT 50"
    ).fetchall()
    return {"announcements": [dict(r) for r in rows]}


@router.post("/announcements", status_code=status.HTTP_201_CREATED)
def create_announcement(
    body: AnnouncementRequest,
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    actor_office = _require_registrar_or_admin(user)
    try:
        title = validate_safe_text(body.title, "title", max_len=120)
        message = validate_safe_text(body.message, "message", max_len=500)
        if len(title) < 3 or len(message) < 3:
            raise ValidationError("Title and message must be at least 3 characters")
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    now = utc_now_iso()
    cur = conn.execute(
        "INSERT INTO announcements (title, message, posted_by, created_at) VALUES (?, ?, ?, ?)",
        (title, message, user["sub"], now),
    )
    append_audit_log(
        conn,
        actor_username=user["sub"],
        actor_role=user["role"],
        actor_office=actor_office,
        action="ANNOUNCEMENT_POSTED",
        office="registrar",
        details=f"id={cur.lastrowid}, title='{title[:60]}'",
    )
    return {
        "id": cur.lastrowid,
        "title": title,
        "message": message,
        "posted_by": user["sub"],
        "created_at": now,
    }


@router.delete("/announcements/{announcement_id}")
def delete_announcement(
    announcement_id: int,
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    actor_office = _require_registrar_or_admin(user)
    cur = conn.execute("DELETE FROM announcements WHERE id = ?", (announcement_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Announcement not found")
    append_audit_log(
        conn,
        actor_username=user["sub"],
        actor_role=user["role"],
        actor_office=actor_office,
        action="ANNOUNCEMENT_DELETED",
        office="registrar",
        details=f"id={announcement_id}",
    )
    return {"deleted": True, "id": announcement_id}
