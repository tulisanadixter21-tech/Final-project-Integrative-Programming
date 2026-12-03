"""Registrar export (CSV, JSON, XML) and masked public report endpoints (R10, R16)."""

import sqlite3
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.deps import get_current_user, get_db, require_roles
from app.exporters.reports import build_report_rows, export_office_report, export_report
from app.security import ValidationError

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/export")
def download_report(
    format: str = Query(default="json"),
    masked: bool = Query(default=True),
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    staff_office = (user.get("office") or "").lower()
    if user["role"] == "staff" and staff_office != "registrar":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Official Registrar report exports (CSV/JSON/XML) are restricted to Registrar staff and Administrators",
        )

    try:
        content_type, body = export_report(conn, fmt=format, masked=masked)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    ext = format.strip().lower()
    filename = f"dnsc_clearance_report.{'masked.' if masked else ''}{ext}"
    return Response(
        content=body,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/office-export")
def download_office_report(
    format: str = Query(default="csv"),
    user: dict = Depends(require_roles("staff")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Per-office masked CSV/JSON clearance report scoped strictly to the staff member's office."""
    staff_office = (user.get("office") or "").lower()
    try:
        content_type, body = export_office_report(conn, office=staff_office, fmt=format, masked=True)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    ext = format.strip().lower()
    filename = f"dnsc_{staff_office}_report.masked.{ext}"
    return Response(
        content=body,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/public")
def public_posted_report(
    _user: dict = Depends(get_current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Posted summary report: always masks student IDs (R16)."""
    rows = build_report_rows(conn, masked=True)
    return {
        "masked_ids": True,
        "total_students": len(rows),
        "cleared_count": sum(1 for r in rows if r["overall_status"] == "CLEARED"),
        "hold_count": sum(1 for r in rows if r["overall_status"] == "HOLD"),
        "records": rows,
    }
