"""Library XML adapter -> common clearance schema with strict validation and reject logging (R9)."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3
import xml.etree.ElementTree as ET

from app.importers.common_schema import (
    ClearanceImportRecord,
    apply_clearance_record,
    log_reject,
    student_exists,
)
from app.security import ValidationError, map_program_code, validate_student_id

NAME_FORMAT_RE = re.compile(r"^[A-Za-z][A-Za-z\s'.-]+,\s+[A-Za-z][A-Za-z\s'.-]+$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _xml_text(elem: ET.Element, tag: str) -> str:
    child = elem.find(tag)
    return (child.text or "").strip() if child is not None and child.text is not None else ""


def _parse_library_borrower(
    borrower: ET.Element,
    conn: sqlite3.Connection,
    seen_students: set[str],
) -> tuple[ClearanceImportRecord | None, str | None]:
    card = borrower.attrib.get("card", "").strip() or "UNKNOWN_CARD"
    raw_name = _xml_text(borrower, "name")
    raw_student_no = _xml_text(borrower, "studentNo")
    raw_program = _xml_text(borrower, "program")
    raw_year = _xml_text(borrower, "yearLevel")
    raw_email = _xml_text(borrower, "email")
    raw_last_borrowed = _xml_text(borrower, "lastBorrowed")
    raw_unreturned = _xml_text(borrower, "unreturnedBooks")
    raw_fines = _xml_text(borrower, "unpaidFines")

    errors: list[str] = []

    student_id = ""
    try:
        student_id = validate_student_id(raw_student_no)
    except ValidationError:
        errors.append(f"malformed studentNo '{raw_student_no}'")

    if not NAME_FORMAT_RE.fullmatch(raw_name):
        errors.append(f"name '{raw_name}' not in 'LAST, First M.' format")

    if map_program_code(raw_program) is None:
        errors.append(f"unknown program code '{raw_program}'")

    try:
        year_val = int(raw_year)
        if not 1 <= year_val <= 6:
            errors.append(f"yearLevel '{raw_year}' out of range 1-6")
    except ValueError:
        errors.append(f"invalid yearLevel '{raw_year}'")

    if not EMAIL_RE.fullmatch(raw_email):
        errors.append(f"invalid email '{raw_email}'")

    try:
        datetime.strptime(raw_last_borrowed, "%m/%d/%Y")
    except ValueError:
        errors.append(f"invalid date '{raw_last_borrowed}' (expected MM/DD/YYYY)")

    unreturned = 0
    try:
        unreturned = int(raw_unreturned)
        if unreturned < 0:
            errors.append(f"negative unreturnedBooks '{raw_unreturned}'")
    except ValueError:
        errors.append(f"non-integer unreturnedBooks '{raw_unreturned}'")

    fines = Decimal("0.00")
    try:
        fines = Decimal(raw_fines)
        if fines < Decimal("0.00"):
            errors.append(f"negative unpaidFines '{raw_fines}'")
    except (InvalidOperation, ValueError):
        errors.append(f"invalid unpaidFines '{raw_fines}'")

    if student_id:
        if not student_exists(conn, student_id):
            errors.append(f"student_id '{student_id}' not found in Registrar masterlist")
        elif student_id in seen_students:
            errors.append(f"duplicate borrower record for student_id '{student_id}'")

    if errors:
        return None, "; ".join(errors)

    seen_students.add(student_id)
    if unreturned == 0 and fines == Decimal("0.00"):
        status = "CLEARED"
        reason = "No unreturned books or unpaid fines"
    else:
        status = "HOLD"
        parts = []
        if unreturned > 0:
            parts.append(f"{unreturned} unreturned book(s)")
        if fines > Decimal("0.00"):
            parts.append(f"unpaid fines PHP {fines:,.2f}")
        reason = "; ".join(parts)

    return (
        ClearanceImportRecord(
            student_id=student_id,
            office="library",
            status=status,
            reason=reason,
            source_ref=card,
        ),
        None,
    )


def import_library_xml(
    file_path: Path,
    conn: sqlite3.Connection,
    batch_id: str,
    actor_username: str = "automation_importer",
) -> dict[str, int]:
    """Import a verified Library XML export into SQLite clearances, logging every rejected record."""
    tree = ET.parse(file_path)
    root = tree.getroot()
    if root.tag != "borrowers":
        raise ValueError(f"Unexpected Library XML root tag '{root.tag}'")

    seen_students: set[str] = set()
    accepted = 0
    rejected = 0

    for idx, borrower in enumerate(root.findall("borrower"), start=1):
        card = borrower.attrib.get("card", "").strip() or f"row-{idx}"
        record, err = _parse_library_borrower(borrower, conn, seen_students)
        if err or record is None:
            raw_xml = ET.tostring(borrower, encoding="unicode")
            log_reject(
                conn,
                batch_id=batch_id,
                source="library",
                file_name=file_path.name,
                row_ref=card,
                raw_data=raw_xml,
                reason=err or "Unknown validation error",
            )
            rejected += 1
            continue

        apply_clearance_record(conn, record, actor_username=actor_username)
        accepted += 1

    return {"total": accepted + rejected, "accepted": accepted, "rejected": rejected}
