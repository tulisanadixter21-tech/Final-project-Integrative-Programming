"""Export clearance reports in CSV, JSON, and XML formats with optional ID masking (R10, R16)."""

import csv
import io
import json
import sqlite3
from typing import Any
import xml.etree.ElementTree as ET

from app.security import ValidationError, mask_student_id, utc_now_iso, validate_export_format, validate_office
from app.services.clearance_service import list_all_clearances


def build_report_rows(conn: sqlite3.Connection, masked: bool = True) -> list[dict[str, Any]]:
    summaries = list_all_clearances(conn)
    rows: list[dict[str, Any]] = []
    for item in summaries:
        office_map = {o["office"]: o for o in item["offices"]}
        display_id = mask_student_id(item["student_id"]) if masked else item["student_id"]
        rows.append(
            {
                "student_id": display_id,
                "name": item["full_name"],
                "program_code": item["program_code"],
                "year_level": item["year_level"],
                "registrar_status": item["registrar_status"],
                "registrar": office_map["registrar"]["status"],
                "library": office_map["library"]["status"],
                "accounting": office_map["accounting"]["status"],
                "student_affairs": office_map["student_affairs"]["status"],
                "overall_status": item["overall_status"],
                "hold_reasons": "; ".join(item["hold_reasons"]),
            }
        )
    return rows


def export_report(
    conn: sqlite3.Connection,
    fmt: str,
    masked: bool = True,
) -> tuple[str, str]:
    """Return (content_type, body) in CSV, JSON, or XML."""
    clean_fmt = validate_export_format(fmt)
    rows = build_report_rows(conn, masked=masked)
    generated_at = utc_now_iso()

    if clean_fmt == "json":
        payload = {
            "generated_at": generated_at,
            "masked_ids": masked,
            "total_students": len(rows),
            "cleared_count": sum(1 for r in rows if r["overall_status"] == "CLEARED"),
            "hold_count": sum(1 for r in rows if r["overall_status"] == "HOLD"),
            "records": rows,
        }
        return "application/json; charset=utf-8", json.dumps(payload, indent=2)

    if clean_fmt == "csv":
        buf = io.StringIO()
        fieldnames = [
            "student_id",
            "name",
            "program_code",
            "year_level",
            "registrar_status",
            "registrar",
            "library",
            "accounting",
            "student_affairs",
            "overall_status",
            "hold_reasons",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        return "text/csv; charset=utf-8", buf.getvalue()

    root = ET.Element(
        "clearanceReport",
        attrib={
            "generatedAt": generated_at,
            "maskedIds": str(masked).lower(),
            "totalStudents": str(len(rows)),
        },
    )
    for row in rows:
        student_el = ET.SubElement(root, "student", attrib={"id": str(row["student_id"])})
        for key in (
            "name",
            "program_code",
            "year_level",
            "registrar_status",
            "registrar",
            "library",
            "accounting",
            "student_affairs",
            "overall_status",
            "hold_reasons",
        ):
            child = ET.SubElement(student_el, key)
            child.text = str(row[key])

    ET.indent(root, space="  ")
    xml_body = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
    return "application/xml; charset=utf-8", xml_body


def build_office_report_rows(
    conn: sqlite3.Connection,
    office: str,
    masked: bool = True,
) -> list[dict[str, Any]]:
    clean_office = validate_office(office)
    summaries = list_all_clearances(conn)
    rows: list[dict[str, Any]] = []
    for item in summaries:
        office_map = {o["office"]: o for o in item["offices"]}
        rec = office_map[clean_office]
        display_id = mask_student_id(item["student_id"]) if masked else item["student_id"]
        rows.append(
            {
                "student_id": display_id,
                "name": item["full_name"],
                "program_code": item["program_code"],
                "year_level": item["year_level"],
                "office": clean_office,
                "status": rec["status"],
                "reason": rec["reason"],
                "updated_at": rec["updated_at"],
            }
        )
    return rows


def export_office_report(
    conn: sqlite3.Connection,
    office: str,
    fmt: str,
    masked: bool = True,
) -> tuple[str, str]:
    """Return (content_type, body) in CSV or JSON scoped strictly to one office."""
    clean_office = validate_office(office)
    clean_fmt = validate_export_format(fmt)
    if clean_fmt not in ("csv", "json"):
        raise ValidationError("Office report export supports 'csv' or 'json' only")

    rows = build_office_report_rows(conn, clean_office, masked=masked)
    generated_at = utc_now_iso()

    if clean_fmt == "json":
        payload = {
            "generated_at": generated_at,
            "office": clean_office,
            "masked_ids": masked,
            "total_students": len(rows),
            "cleared_count": sum(1 for r in rows if r["status"] == "CLEARED"),
            "hold_count": sum(1 for r in rows if r["status"] != "CLEARED"),
            "records": rows,
        }
        return "application/json; charset=utf-8", json.dumps(payload, indent=2)

    buf = io.StringIO()
    fieldnames = [
        "student_id",
        "name",
        "program_code",
        "year_level",
        "office",
        "status",
        "reason",
        "updated_at",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return "text/csv; charset=utf-8", buf.getvalue()
