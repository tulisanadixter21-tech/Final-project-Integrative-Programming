"""R2: Scheduled script producing a daily 'students on HOLD' summary per office."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from app.config import get_settings
from app.db import db_session, init_db
from app.security import mask_student_id
from app.services.clearance_service import OFFICE_ORDER


def generate_hold_summary(
    conn: sqlite3.Connection,
    reports_dir: Path,
    log_dir: Path,
) -> dict[str, Any]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    date_slug = now.strftime("%Y-%m-%d")

    by_office: dict[str, list[dict[str, str]]] = {office: [] for office in OFFICE_ORDER}
    rows = conn.execute(
        """
        SELECT c.office, c.student_id, s.last_name, s.first_name, s.program_code, c.reason
        FROM clearances c
        JOIN students s ON s.student_id = c.student_id
        WHERE c.status = 'HOLD'
        ORDER BY c.office ASC, s.last_name ASC, s.first_name ASC
        """
    ).fetchall()

    for r in rows:
        office = r["office"]
        by_office.setdefault(office, []).append(
            {
                "masked_student_id": mask_student_id(r["student_id"]),
                "name": f"{r['last_name']}, {r['first_name']}",
                "program_code": r["program_code"],
                "reason": r["reason"],
            }
        )

    payload = {
        "generated_at": now.replace(microsecond=0).isoformat(),
        "report_date": date_slug,
        "counts": {office: len(items) for office, items in by_office.items()},
        "holds_by_office": by_office,
    }

    json_path = reports_dir / f"hold_summary_{date_slug}.json"
    txt_path = reports_dir / f"hold_summary_{date_slug}.txt"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        f"DNSC e-Clearance Hub - Daily Students on HOLD Summary ({date_slug})",
        f"Generated at: {payload['generated_at']}",
        "-" * 70,
    ]
    for office in OFFICE_ORDER:
        items = by_office[office]
        lines.append(f"\n[{office.upper()}] Total on HOLD: {len(items)}")
        for item in items:
            lines.append(
                f"  - {item['masked_student_id']} | {item['name']} ({item['program_code']}) | {item['reason']}"
            )
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    log_path = log_dir / f"hold_summary_{date_slug}.log"
    log_path.write_text(
        f"[{payload['generated_at']}] Generated daily HOLD summary: {payload['counts']}\n",
        encoding="utf-8",
    )

    return {
        "json_path": str(json_path),
        "txt_path": str(txt_path),
        "log_path": str(log_path),
        "counts": payload["counts"],
    }


def main() -> None:
    settings = get_settings()
    init_db(settings.db_path)
    with db_session(settings.db_path) as conn:
        result = generate_hold_summary(conn, settings.reports_dir, settings.log_dir)
    print(f"Daily HOLD summary written to {result['txt_path']} and {result['json_path']}")
    print(f"Counts: {result['counts']}")


if __name__ == "__main__":
    main()
