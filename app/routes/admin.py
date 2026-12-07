"""Admin endpoints for Registrar sync, drop-folder & browser uploads, tamper check, HOLD summary, and audit logs."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status

from app.clients.holidays_client import get_or_refresh_deadline
from app.clients.registrar_client import RegistrarClient, RegistrarClientError, sync_students_to_db
from app.config import BASE_DIR, Settings
from app.deps import get_app_settings, get_db, require_roles
from app.security import ManifestError, verify_audit_chain, verify_import_manifest
from app.services.clearance_service import sync_all_registrar_handoffs, sync_registrar_prerequisite_holds
from scripts.daily_hold_summary import generate_hold_summary
from scripts.process_drop_folder import process_drop_folder
from scripts.seed_demo import seed_users

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.post("/sync-registrar")
def sync_registrar(
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    staff_office = (user.get("office") or "").lower()
    if user["role"] == "staff" and staff_office != "registrar":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registrar masterlist synchronization is restricted to Registrar staff and Administrators",
        )

    students = None
    sync_source = "registrar_api"

    if settings.registrar_api_key and not (
        os.environ.get("VERCEL") == "1" and "127.0.0.1" in settings.registrar_base_url
    ):
        client = RegistrarClient(
            base_url=settings.registrar_base_url,
            api_key=settings.registrar_api_key,
            timeout_seconds=settings.registrar_timeout_seconds,
            max_retries=settings.registrar_max_retries,
        )
        try:
            students = client.fetch_all_students(page_size=10)
        except RegistrarClientError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Registrar sync failed: {exc}",
            ) from exc
    elif os.environ.get("VERCEL") == "1":
        starter_students = BASE_DIR / "starter_kit" / "registrar_students.json"
        if starter_students.exists():
            students = json.loads(starter_students.read_text(encoding="utf-8"))["students"]
            sync_source = "starter_snapshot"

    if students is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="REGISTRAR_API_KEY is not configured or Registrar API unavailable",
        )

    sync_stats = sync_students_to_db(conn, students, actor_username=user["sub"], actor_role=user["role"])
    sync_registrar_prerequisite_holds(conn, actor_username=user["sub"])
    seed_pw = os.environ.get("SEED_DEFAULT_PASSWORD", "")
    seeded = seed_users(conn, seed_pw) if seed_pw else {"staff_admin_created": 0, "students_created": 0}
    deadline = get_or_refresh_deadline(
        conn,
        api_url=settings.holidays_api_url,
        working_days=settings.clearance_working_days,
        timeout_seconds=settings.registrar_timeout_seconds,
        force_refresh=True,
    )
    return {"source": sync_source, "sync": sync_stats, "accounts_seeded": seeded, "deadline": deadline}


@router.post("/run-imports")
def run_imports(
    user: dict = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    result = process_drop_folder(
        drop_dir=settings.drop_folder_path,
        conn=conn,
        hmac_key=settings.import_hmac_key,
        log_dir=settings.log_dir,
        actor_username=user["sub"],
    )
    if result.get("processed"):
        sync_all_registrar_handoffs(conn, actor_username=user["sub"])
    return result


@router.post("/upload-import")
async def upload_and_import(
    data_file: UploadFile = File(...),
    manifest_file: UploadFile = File(...),
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    """Upload an XML/CSV export and its .manifest.json directly from the UI and run R14+R9 import."""
    is_staff = user["role"] == "staff"
    staff_office = (user.get("office") or "").lower()
    if is_staff and staff_office not in ("library", "accounting"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Library (.xml), Accounting (.csv), or Administrators can upload export files",
        )

    safe_data_name = Path(data_file.filename or "").name
    safe_manifest_name = Path(manifest_file.filename or "").name
    if not safe_data_name.lower().endswith((".xml", ".csv")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="data_file must be .xml or .csv")
    if safe_manifest_name != f"{safe_data_name}.manifest.json":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"manifest_file must be named '{safe_data_name}.manifest.json'",
        )

    data_bytes = await data_file.read()
    manifest_bytes = await manifest_file.read()
    if len(data_bytes) > 2_000_000 or len(manifest_bytes) > 200_000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file exceeds 2 MB limit")

    if is_staff:
        if staff_office == "library" and not safe_data_name.lower().endswith(".xml"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Library staff module can only import signed Library .xml files",
            )
        if staff_office == "accounting" and not safe_data_name.lower().endswith(".csv"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Accounting staff module can only import signed Accounting .csv files",
            )
        try:
            manifest_obj = json.loads(manifest_bytes.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid manifest JSON") from exc
        manifest_source = str(manifest_obj.get("source", "")).strip().lower()
        if manifest_source and manifest_source != staff_office:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Staff assigned to '{staff_office}' cannot import '{manifest_source}' manifest files",
            )

    target_drop_dir = (
        settings.drop_folder_path / f"module_{staff_office}"
        if is_staff
        else settings.drop_folder_path
    )
    target_drop_dir.mkdir(parents=True, exist_ok=True)
    (target_drop_dir / safe_data_name).write_bytes(data_bytes)
    (target_drop_dir / safe_manifest_name).write_bytes(manifest_bytes)

    result = process_drop_folder(
        drop_dir=target_drop_dir,
        conn=conn,
        hmac_key=settings.import_hmac_key,
        log_dir=settings.log_dir,
        actor_username=user["sub"],
    )
    if result.get("processed"):
        sync_all_registrar_handoffs(conn, actor_username=user["sub"])
    return result


@router.post("/run-tamper-test")
def run_tamper_test(
    _user: dict = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    """Run starter_kit/tamper_tests verification to prove tampered exports are rejected before import (R14)."""
    tamper_dir = BASE_DIR / "starter_kit" / "tamper_tests"
    csv_path = tamper_dir / "accounting_balances_2026-11-20.csv"
    manifest_path = tamper_dir / "accounting_balances_2026-11-20.csv.manifest.json"
    if not csv_path.exists() or not manifest_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Starter tamper_tests files missing")

    try:
        verify_import_manifest(csv_path, manifest_path, settings.import_hmac_key, conn)
        return {"rejected": False, "file": csv_path.name, "reason": "Unexpectedly accepted"}
    except ManifestError as exc:
        return {"rejected": True, "file": csv_path.name, "reason": str(exc)}


@router.post("/reset-demo")
def reset_demo_data(
    user: dict = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    """Restore clean 40-student starter state for demonstrations and rater evaluations."""
    starter_dir = BASE_DIR / "starter_kit"
    students_file = starter_dir / "registrar_students.json"
    if not students_file.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Starter student dataset missing")

    for table in (
        "issued_slips",
        "announcements",
        "student_affairs_records",
        "clearances",
        "reject_log",
        "processed_manifests",
        "students",
        "audit_log",
    ):
        conn.execute(f"DELETE FROM {table}")

    students = json.loads(students_file.read_text(encoding="utf-8"))["students"]
    sync_students_to_db(conn, students, actor_username=user["sub"], actor_role="admin")

    seed_pw = os.environ.get("SEED_DEFAULT_PASSWORD", "")
    if seed_pw:
        seed_users(conn, seed_pw)

    starter_drop = starter_dir / "drop_folder"
    if starter_drop.exists():
        settings.drop_folder_path.mkdir(parents=True, exist_ok=True)
        for item in starter_drop.iterdir():
            if item.is_file():
                shutil.copy2(item, settings.drop_folder_path / item.name)
        process_drop_folder(
            drop_dir=settings.drop_folder_path,
            conn=conn,
            hmac_key=settings.import_hmac_key,
            log_dir=settings.log_dir,
            actor_username=user["sub"],
        )

    sync_registrar_prerequisite_holds(conn, actor_username=user["sub"])
    get_or_refresh_deadline(
        conn,
        api_url=settings.holidays_api_url,
        working_days=settings.clearance_working_days,
        timeout_seconds=settings.registrar_timeout_seconds,
        force_refresh=True,
    )
    return {"reset": True, "students_synced": len(students)}


@router.get("/hold-summary")
def get_hold_summary(
    download: str = Query(default=""),
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    """Generate and return or download the daily 'students on HOLD' summary (office-scoped for staff, full for admin)."""
    is_staff = user["role"] == "staff"
    staff_office = (user.get("office") or "").lower()
    if is_staff and download in ("txt", "json"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Campus-wide HOLD summary file downloads are restricted to Administrators",
        )

    res = generate_hold_summary(conn, settings.reports_dir, settings.log_dir)
    if download == "txt":
        body = Path(res["txt_path"]).read_text(encoding="utf-8")
        return Response(
            content=body,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{Path(res["txt_path"]).name}"'},
        )
    if download == "json":
        body = Path(res["json_path"]).read_text(encoding="utf-8")
        return Response(
            content=body,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{Path(res["json_path"]).name}"'},
        )

    payload = json.loads(Path(res["json_path"]).read_text(encoding="utf-8"))
    if is_staff:
        return {
            "generated_at": payload.get("generated_at", ""),
            "office_scope": staff_office,
            "counts": {staff_office: payload.get("counts", {}).get(staff_office, 0)},
        }
    return payload


@router.get("/audit-log")
def get_audit_log(
    limit: int = 100,
    _user: dict = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    safe_limit = max(1, min(limit, 500))
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY seq_no DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    chain_check = verify_audit_chain(conn)
    return {
        "chain_integrity": chain_check,
        "count": len(rows),
        "entries": [dict(r) for r in rows],
    }


@router.get("/reject-log")
def get_reject_log(
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    is_staff = user["role"] == "staff"
    staff_office = (user.get("office") or "").lower()
    if is_staff and staff_office not in ("library", "accounting"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Import reject logs are restricted to Library, Accounting, and Administrators",
        )

    if is_staff:
        rejects = conn.execute(
            "SELECT * FROM reject_log WHERE source = ? ORDER BY id DESC LIMIT 200",
            (staff_office,),
        ).fetchall()
        manifests = conn.execute(
            "SELECT * FROM processed_manifests WHERE source = ? ORDER BY id DESC LIMIT 50",
            (staff_office,),
        ).fetchall()
    else:
        rejects = conn.execute(
            "SELECT * FROM reject_log ORDER BY id DESC LIMIT 200"
        ).fetchall()
        manifests = conn.execute(
            "SELECT * FROM processed_manifests ORDER BY id DESC LIMIT 50"
        ).fetchall()

    return {
        "reject_count": len(rejects),
        "rejects": [dict(r) for r in rejects],
        "manifests": [dict(m) for m in manifests],
    }
