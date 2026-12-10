"""Accounting CSV adapter -> common clearance schema with strict validation and reject logging (R9)."""

import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3

from app.importers.common_schema import (
    ClearanceImportRecord,
    apply_clearance_record,
    log_reject,
    student_exists,
)
from app.security import ValidationError, validate_safe_text, validate_student_id

NAME_FORMAT_RE = re.compile(r"^[A-Za-z][A-Za-z\s'.-]+,\s+[A-Za-z][A-Za-z\s'.-]+$")
EXPECTED_HEADERS = ["StudentNo", "Name", "Term", "Assessed", "Paid", "Balance", "LastPaymentDate"]


def _parse_money(raw: str) -> Decimal:
    cleaned = (raw or "").strip().replace(",", "")
    if not cleaned:
        raise ValueError("empty amount")
    val = Decimal(cleaned)
    if val < Decimal("0.00"):
        raise ValueError(f"negative amount '{raw}'")
    return val


def _parse_accounting_row(
    row: dict[str, str],
    conn: sqlite3.Connection,
    row_num: int,
    seen_students: set[str],
) -> tuple[ClearanceImportRecord | None, str | None]:
    raw_student_no = (row.get("StudentNo") or "").strip()
    raw_name = (row.get("Name") or "").strip()
    raw_term = (row.get("Term") or "").strip()
    raw_assessed = (row.get("Assessed") or "").strip()
    raw_paid = (row.get("Paid") or "").strip()
    raw_balance = (row.get("Balance") or "").strip()
    raw_last_payment = (row.get("LastPaymentDate") or "").strip()

    errors: list[str] = []

    student_id = ""
    try:
        student_id = validate_student_id(raw_student_no)
    except ValidationError:
        errors.append(f"malformed StudentNo '{raw_student_no}'")

    if not NAME_FORMAT_RE.fullmatch(raw_name):
        errors.append(f"name '{raw_name}' not in 'Last, First' format")

    try:
        term = validate_safe_text(raw_term, field_name="Term", required=True, max_len=40)
    except ValidationError as exc:
        term = ""
        errors.append(str(exc))

    assessed = Decimal("0.00")
    paid = Decimal("0.00")
    balance = Decimal("0.00")

    try:
        assessed = _parse_money(raw_assessed)
    except (ValueError, InvalidOperation):
        errors.append(f"invalid Assessed amount '{raw_assessed}'")

    try:
        paid = _parse_money(raw_paid)
    except (ValueError, InvalidOperation):
        errors.append(f"invalid Paid amount '{raw_paid}'")

    try:
        balance = _parse_money(raw_balance)
    except (ValueError, InvalidOperation):
        errors.append(f"invalid Balance amount '{raw_balance}'")

    if raw_last_payment:
        try:
            datetime.strptime(raw_last_payment, "%Y-%m-%d")
        except ValueError:
            errors.append(f"invalid LastPaymentDate '{raw_last_payment}' (expected YYYY-MM-DD)")

    if student_id:
        if not student_exists(conn, student_id):
            errors.append(f"student_id '{student_id}' not found in Registrar masterlist")
        elif student_id in seen_students:
            errors.append(f"duplicate accounting row for student_id '{student_id}'")

    if errors:
        return None, "; ".join(errors)

    seen_students.add(student_id)
    if balance == Decimal("0.00"):
        status = "CLEARED"
        reason = f"Tuition and fees settled ({term}; assessed PHP {assessed:,.2f})"
    else:
        status = "HOLD"
        reason = f"Outstanding tuition/fee balance: PHP {balance:,.2f} ({term})"

    return (
        ClearanceImportRecord(
            student_id=student_id,
            office="accounting",
            status=status,
            reason=reason,
            source_ref=f"CSV-row-{row_num}",
        ),
        None,
    )


def import_accounting_csv(
    file_path: Path,
    conn: sqlite3.Connection,
    batch_id: str,
    actor_username: str = "automation_importer",
) -> dict[str, int]:
    """Import a verified Accounting CSV export into SQLite clearances, logging every rejected row."""
    seen_students: set[str] = set()
    accepted = 0
    rejected = 0

    with file_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != EXPECTED_HEADERS:
            raise ValueError(f"Unexpected CSV headers {reader.fieldnames}; expected {EXPECTED_HEADERS}")

        for idx, row in enumerate(reader, start=1):
            if None in row:
                log_reject(
                    conn,
                    batch_id=batch_id,
                    source="accounting",
                    file_name=file_path.name,
                    row_ref=f"row-{idx}",
                    raw_data=str(row),
                    reason="Corrupted CSV row with extra columns",
                )
                rejected += 1
                continue

            record, err = _parse_accounting_row(row, conn, idx, seen_students)
            if err or record is None:
                log_reject(
                    conn,
                    batch_id=batch_id,
                    source="accounting",
                    file_name=file_path.name,
                    row_ref=f"row-{idx}",
                    raw_data=",".join(str(row.get(h, "")) for h in EXPECTED_HEADERS),
                    reason=err or "Unknown validation error",
                )
                rejected += 1
                continue

            apply_clearance_record(conn, record, actor_username=actor_username)
            accepted += 1

    return {"total": accepted + rejected, "accepted": accepted, "rejected": rejected}
