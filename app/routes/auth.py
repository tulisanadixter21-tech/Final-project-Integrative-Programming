"""Authentication and session endpoints (R12)."""

import os
import sqlite3
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.config import Settings
from app.deps import get_app_settings, get_current_user, get_db
from app.security import (
    ValidationError,
    append_audit_log,
    create_signed_token,
    hash_password,
    validate_username,
    verify_password,
)
from app.services.clearance_service import list_all_clearances

router = APIRouter(prefix="/api/auth", tags=["auth"])

QUICK_STAFF_PRESETS = {
    "admin": "hub_admin",
    "staff": "reg_staff",
    "staff_registrar": "reg_staff",
    "staff_library": "lib_staff",
    "staff_accounting": "acct_staff",
    "staff_osa": "osa_staff",
}
QUICK_STUDENT_PRESETS = {"student_cleared", "student_hold"}
PINNED_QUICK_HOLD_STUDENTS = {
    "": "2026-45942",       # Aquino, Ana L. (CRIM)
    "CRIM": "2026-45942",   # Aquino, Ana L.
    "IT": "2023-31976",     # Aquino, Jose E.
    "IS": "2024-45481",     # Dela Cruz, Mark C.
    "AGRI": "2023-65779",   # Aquino, Angelica S.
    "EDMATH": "2025-29266", # Bautista, Kevin P.
}


class LoginRequest(BaseModel):
    username: str
    password: str


class QuickLoginRequest(BaseModel):
    preset: str
    program_code: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


def _build_login_response(user: sqlite3.Row, settings: Settings) -> dict:
    token = create_signed_token(
        {
            "typ": "access",
            "sub": user["username"],
            "role": user["role"],
            "office": user["office"] or "",
            "student_id": user["student_id"] or "",
            "full_name": user["full_name"],
        },
        secret_key=settings.app_secret_key,
        ttl_seconds=settings.token_ttl_seconds,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.token_ttl_seconds,
        "user": {
            "username": user["username"],
            "role": user["role"],
            "office": user["office"],
            "student_id": user["student_id"],
            "full_name": user["full_name"],
        },
    }


def _find_quick_student_user(
    conn: sqlite3.Connection,
    want_cleared: bool,
    seed_pw: str,
    program_code: Optional[str] = None,
) -> Optional[sqlite3.Row]:
    clean_prog = (program_code or "").strip().upper()
    if not want_cleared and clean_prog in PINNED_QUICK_HOLD_STUDENTS:
        pinned_id = PINNED_QUICK_HOLD_STUDENTS[clean_prog]
        pinned_user = conn.execute(
            "SELECT * FROM users WHERE username = ? AND role = 'student'",
            (pinned_id,),
        ).fetchone()
        if pinned_user is not None and verify_password(seed_pw, pinned_user["password_hash"]):
            return pinned_user

    summaries = list_all_clearances(conn)
    if not want_cleared:
        # Prefer an ENROLLED student on HOLD so office holds are clearly illustrated, then fallback.
        summaries.sort(key=lambda s: 0 if s.get("registrar_status") == "ENROLLED" else 1)

    target_status = "CLEARED" if want_cleared else "HOLD"
    for summary in summaries:
        if summary["overall_status"] != target_status:
            continue
        if clean_prog and str(summary.get("program_code", "")).upper() != clean_prog:
            continue
        user = conn.execute(
            "SELECT * FROM users WHERE username = ? AND role = 'student'",
            (summary["student_id"],),
        ).fetchone()
        if user is not None and verify_password(seed_pw, user["password_hash"]):
            return user
    return None


@router.post("/login")
def login(
    body: LoginRequest,
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    try:
        username = validate_username(body.username)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    return _build_login_response(user, settings)


@router.post("/quick-login")
def quick_login(
    body: QuickLoginRequest,
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    preset = body.preset.strip().lower()
    if preset not in QUICK_STUDENT_PRESETS and preset not in QUICK_STAFF_PRESETS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported quick sign-in preset",
        )

    seed_pw = os.environ.get("SEED_DEFAULT_PASSWORD", "")
    if not settings.enable_quick_login or not seed_pw:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Quick sign-in is disabled",
        )

    if preset in QUICK_STAFF_PRESETS:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (QUICK_STAFF_PRESETS[preset],),
        ).fetchone()
    else:
        user = _find_quick_student_user(
            conn,
            want_cleared=(preset == "student_cleared"),
            seed_pw=seed_pw,
            program_code=body.program_code,
        )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No matching account is currently available for this preset",
        )

    if not verify_password(seed_pw, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Quick sign-in unavailable for this account",
        )

    return _build_login_response(user, settings)


@router.get("/me")
def me(
    user: dict = Depends(get_current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    role = user["role"]
    office = user.get("office") or None
    student_id = user.get("student_id") or None
    full_name = user.get("full_name", "")
    first_name = ""
    last_name = ""
    email = ""
    program_code = ""
    program_name = ""
    year_level = None
    registrar_status = ""

    if role == "student" and student_id:
        st = conn.execute(
            "SELECT * FROM students WHERE student_id = ?",
            (student_id,),
        ).fetchone()
        if st is not None:
            first_name = st["first_name"]
            last_name = st["last_name"]
            mi = f" {st['middle_initial']}." if st["middle_initial"] else ""
            full_name = f"{last_name}, {first_name}{mi}"
            email = st["email"]
            program_code = st["program_code"]
            program_name = st["program_name"]
            year_level = int(st["year_level"])
            registrar_status = st["registrar_status"]

    return {
        "username": user["sub"],
        "role": role,
        "office": office,
        "student_id": student_id,
        "full_name": full_name,
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "program_code": program_code,
        "program_name": program_name,
        "year_level": year_level,
        "registrar_status": registrar_status,
    }


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    user: dict = Depends(get_current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    username = user["sub"]
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if row is None or not verify_password(body.current_password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )
    try:
        new_hash = hash_password(body.new_password)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    conn.execute(
        "UPDATE users SET password_hash = ? WHERE username = ?",
        (new_hash, username),
    )
    append_audit_log(
        conn,
        actor_username=username,
        actor_role=user["role"],
        actor_office=user.get("office") or "",
        action="PASSWORD_CHANGED",
        target_student_id=user.get("student_id") or "",
        details="Account password updated by user",
    )
    return {"updated": True}
