"""Campus and office-scoped clearance analytics endpoints for dashboards, charts, and pipeline health."""

from decimal import Decimal, InvalidOperation
import re
import sqlite3
from typing import Any
from fastapi import APIRouter, Depends

from app.clients.holidays_client import get_or_refresh_deadline
from app.config import Settings
from app.deps import get_app_settings, get_db, require_roles
from app.security import mask_student_id, verify_audit_chain
from app.services.clearance_service import OFFICE_ORDER, list_all_clearances

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

OFFICE_LABELS = {
    "registrar": "Registrar",
    "library": "Main Library",
    "accounting": "Accounting & Cashier",
    "student_affairs": "Student Affairs (OSA)",
}

PHP_AMOUNT_RE = re.compile(r"PHP\s+([0-9,]+(?:\.[0-9]{2})?)")
BOOKS_RE = re.compile(r"(\d+)\s+unreturned book")
EQUIP_RE = re.compile(r"(\d+)\s+unreturned OSA equipment")


def _resolve_analytics_scope(user: dict) -> str:
    if user.get("role") == "admin":
        return "all"
    off = (user.get("office") or "").lower()
    return off if off in OFFICE_ORDER else "registrar"


def _compute_core_metrics(
    conn: sqlite3.Connection, settings: Settings, scope_office: str = "all"
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    summaries = list_all_clearances(conn)
    total = len(summaries)
    include_campus_counts = scope_office in ("all", "registrar")

    target_offices = list(OFFICE_ORDER) if include_campus_counts else [scope_office]
    office_counts: dict[str, dict[str, int]] = {
        off: {"cleared": 0, "hold": 0} for off in target_offices
    }
    for st in summaries:
        for o in st["offices"]:
            off = o["office"]
            if off in office_counts:
                if o["status"] == "CLEARED":
                    office_counts[off]["cleared"] += 1
                else:
                    office_counts[off]["hold"] += 1

    if include_campus_counts:
        cleared = sum(1 for s in summaries if s["overall_status"] == "CLEARED")
    else:
        cleared = office_counts[scope_office]["cleared"]

    hold = total - cleared
    rate_pct = round((cleared / total * 100.0), 1) if total > 0 else 0.0

    office_summary = []
    for off in target_offices:
        c = office_counts[off]["cleared"]
        h = office_counts[off]["hold"]
        denom = c + h
        office_summary.append(
            {
                "office": off,
                "label": OFFICE_LABELS.get(off, off.title()),
                "cleared": c,
                "hold": h,
                "rate_pct": round((c / denom * 100.0), 1) if denom > 0 else 0.0,
            }
        )

    deadline = get_or_refresh_deadline(
        conn,
        api_url=settings.holidays_api_url,
        working_days=settings.clearance_working_days,
        timeout_seconds=settings.registrar_timeout_seconds,
    )
    chain = verify_audit_chain(conn)

    public_payload = {
        "scope_office": scope_office,
        "scope_label": (
            "All DNSC Offices"
            if scope_office == "all"
            else OFFICE_LABELS.get(scope_office, scope_office.title())
        ),
        "total_students": total,
        "overall_cleared": cleared,
        "overall_hold": hold,
        "clearance_rate_pct": rate_pct,
        "office_summary": office_summary,
        "deadline": deadline,
        "audit_entries_count": chain["checked"],
        "audit_chain_valid": chain["valid"],
    }
    return summaries, public_payload


@router.get("/public-stats")
def get_public_stats(
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    """Clearance metrics scoped to the caller's office module (or campus-wide for Admin)."""
    _, payload = _compute_core_metrics(conn, settings, scope_office=_resolve_analytics_scope(user))
    return payload


@router.get("/overview")
def get_analytics_overview(
    user: dict = Depends(require_roles("staff", "admin")),
    conn: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    """Detailed module analytics scoped strictly to the staff member's office (or campus-wide for Admin)."""
    scope_office = _resolve_analytics_scope(user)
    is_all = scope_office == "all"
    include_campus_counts = scope_office in ("all", "registrar")
    summaries, core = _compute_core_metrics(conn, settings, scope_office=scope_office)

    loa_count = sum(1 for s in summaries if s["registrar_status"] != "ENROLLED")

    prog_buckets: dict[str, dict[str, Any]] = {}
    year_buckets: dict[int, dict[str, int]] = {
        1: {"total": 0, "cleared": 0, "hold": 0},
        2: {"total": 0, "cleared": 0, "hold": 0},
        3: {"total": 0, "cleared": 0, "hold": 0},
        4: {"total": 0, "cleared": 0, "hold": 0},
    }

    unpaid_tuition_total = Decimal("0.00")
    unpaid_library_fines_total = Decimal("0.00")
    unreturned_books_total = 0
    unreturned_osa_items_total = 0

    for st in summaries:
        if include_campus_counts:
            is_st_cleared = st["overall_status"] == "CLEARED"
        else:
            st_off = next((o for o in st["offices"] if o["office"] == scope_office), None)
            is_st_cleared = bool(st_off and st_off["status"] == "CLEARED")

        pcode = st["program_code"]
        b = prog_buckets.setdefault(
            pcode,
            {"program_code": pcode, "program_name": st["program_name"], "total": 0, "cleared": 0, "hold": 0},
        )
        b["total"] += 1
        if is_st_cleared:
            b["cleared"] += 1
        else:
            b["hold"] += 1

        yl = int(st["year_level"])
        yb = year_buckets.setdefault(yl, {"total": 0, "cleared": 0, "hold": 0})
        yb["total"] += 1
        if is_st_cleared:
            yb["cleared"] += 1
        else:
            yb["hold"] += 1

        for o in st["offices"]:
            if not is_all and o["office"] != scope_office:
                continue
            if o["status"] != "HOLD":
                continue
            reason = o["reason"] or ""
            if o["office"] == "accounting":
                m = PHP_AMOUNT_RE.search(reason)
                if m:
                    try:
                        unpaid_tuition_total += Decimal(m.group(1).replace(",", ""))
                    except InvalidOperation:
                        pass
            elif o["office"] == "library":
                mb = BOOKS_RE.search(reason)
                if mb:
                    unreturned_books_total += int(mb.group(1))
                mf = PHP_AMOUNT_RE.search(reason)
                if mf:
                    try:
                        unpaid_library_fines_total += Decimal(mf.group(1).replace(",", ""))
                    except InvalidOperation:
                        pass
            elif o["office"] == "student_affairs":
                me = EQUIP_RE.search(reason)
                if me:
                    unreturned_osa_items_total += int(me.group(1))

    by_program = []
    for pcode in sorted(prog_buckets.keys()):
        item = prog_buckets[pcode]
        t = item["total"]
        by_program.append(
            {
                **item,
                "rate_pct": round((item["cleared"] / t * 100.0), 1) if t > 0 else 0.0,
            }
        )

    by_year_level = []
    for yl in sorted(year_buckets.keys()):
        yb = year_buckets[yl]
        t = yb["total"]
        by_year_level.append(
            {
                "year_level": yl,
                "label": f"Year {yl}",
                "total": t,
                "cleared": yb["cleared"],
                "hold": yb["hold"],
                "rate_pct": round((yb["cleared"] / t * 100.0), 1) if t > 0 else 0.0,
            }
        )

    if is_all:
        reject_rows = conn.execute(
            "SELECT source, COUNT(*) AS cnt FROM reject_log GROUP BY source"
        ).fetchall()
        rejected_by_source = {r["source"]: int(r["cnt"]) for r in reject_rows}

        manifest_rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM processed_manifests GROUP BY status"
        ).fetchall()
        manifest_counts = {r["status"]: int(r["cnt"]) for r in manifest_rows}

        recent_audit = conn.execute(
            "SELECT seq_no, actor_username, actor_role, action, target_student_id, office, details, created_at, entry_hash "
            "FROM audit_log ORDER BY seq_no DESC LIMIT 10"
        ).fetchall()
    else:
        if scope_office in ("library", "accounting"):
            reject_rows = conn.execute(
                "SELECT source, COUNT(*) AS cnt FROM reject_log WHERE source = ? GROUP BY source",
                (scope_office,),
            ).fetchall()
            rejected_by_source = {r["source"]: int(r["cnt"]) for r in reject_rows}

            manifest_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM processed_manifests WHERE source = ? GROUP BY status",
                (scope_office,),
            ).fetchall()
            manifest_counts = {r["status"]: int(r["cnt"]) for r in manifest_rows}
        else:
            rejected_by_source = {}
            manifest_counts = {}

        recent_audit = conn.execute(
            "SELECT seq_no, actor_username, actor_role, action, target_student_id, office, details, created_at, entry_hash "
            "FROM audit_log WHERE office = ? OR actor_username = ? ORDER BY seq_no DESC LIMIT 10",
            (scope_office, user.get("sub", "")),
        ).fetchall()

    slips_issued = int(conn.execute("SELECT COUNT(*) FROM issued_slips WHERE revoked = 0").fetchone()[0])

    recent_activity = [
        {
            **dict(r),
            "masked_student_id": mask_student_id(r["target_student_id"]) if r["target_student_id"] else "",
        }
        for r in recent_audit
    ]

    obligation_metrics: dict[str, Any] = {}
    if is_all or scope_office == "accounting":
        obligation_metrics["unpaid_tuition_php"] = float(unpaid_tuition_total)
    if is_all or scope_office == "library":
        obligation_metrics["unpaid_library_fines_php"] = float(unpaid_library_fines_total)
        obligation_metrics["unreturned_books_count"] = unreturned_books_total
    if is_all or scope_office == "student_affairs":
        obligation_metrics["unreturned_osa_equipment_count"] = unreturned_osa_items_total
    if is_all or scope_office == "registrar":
        obligation_metrics["loa_students_count"] = loa_count

    return {
        **core,
        "loa_count": loa_count if (is_all or scope_office == "registrar") else 0,
        "slips_issued": slips_issued,
        "by_program": by_program,
        "by_year_level": by_year_level,
        "obligation_metrics": obligation_metrics,
        "data_pipeline": {
            "manifests_accepted": manifest_counts.get("ACCEPTED", 0),
            "manifests_rejected": manifest_counts.get("REJECTED", 0),
            "rejected_rows_total": sum(rejected_by_source.values()),
            "rejected_by_source": (
                {
                    "library": rejected_by_source.get("library", 0),
                    "accounting": rejected_by_source.get("accounting", 0),
                }
                if is_all
                else rejected_by_source
            ),
        },
        "recent_activity": recent_activity,
    }
