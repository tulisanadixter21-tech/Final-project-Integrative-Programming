"""Mapping, validation, reject-log, export format, and daily summary tests (R2, R9, R10)."""

import csv
import io
import json
import xml.etree.ElementTree as ET

from app.db import db_session
from app.exporters.reports import export_report
from app.importers.accounting_csv import import_accounting_csv
from app.importers.library_xml import import_library_xml
from app.security import map_program_code
from scripts.daily_hold_summary import generate_hold_summary
from tests.conftest import STARTER_DIR


def test_program_code_mapping_rules():
    assert map_program_code("BSA") == "AGRI"
    assert map_program_code("BSCRIM") == "CRIM"
    assert map_program_code("BSED-MATH") == "EDMATH"
    assert map_program_code("BSIS") == "IS"
    assert map_program_code("BSIT") == "IT"
    assert map_program_code("BSHM") is None


def test_library_xml_import_and_reject_log(seeded_db):
    xml_path = STARTER_DIR / "drop_folder" / "library_export_2026-11-20.xml"
    with db_session(seeded_db["db_path"]) as conn:
        stats = import_library_xml(xml_path, conn, batch_id="test-lib")
        rejects = conn.execute("SELECT row_ref, reason FROM reject_log ORDER BY id").fetchall()

    assert stats["total"] == 29
    assert stats["accepted"] == 25
    assert stats["rejected"] == 4
    rejected_refs = {r["row_ref"]: r["reason"] for r in rejects}
    assert "LIB-0026" in rejected_refs
    assert "LIB-0027" in rejected_refs
    assert "LIB-0028" in rejected_refs
    assert "LIB-0029" in rejected_refs
    assert "unknown program" in rejected_refs["LIB-0028"]
    assert "negative unpaidFines" in rejected_refs["LIB-0029"]


def test_accounting_csv_import_and_reject_log(seeded_db):
    csv_path = STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv"
    with db_session(seeded_db["db_path"]) as conn:
        stats = import_accounting_csv(csv_path, conn, batch_id="test-acct")
        rejects = conn.execute("SELECT row_ref, reason FROM reject_log ORDER BY id").fetchall()
        nicole = conn.execute(
            "SELECT status, reason FROM clearances WHERE student_id = '2025-93355' AND office = 'accounting'"
        ).fetchone()
        mark = conn.execute(
            "SELECT status FROM clearances WHERE student_id = '2026-29417' AND office = 'accounting'"
        ).fetchone()

    assert stats["total"] == 42
    assert stats["accepted"] == 40
    assert stats["rejected"] == 2
    assert len(rejects) == 2
    assert nicole["status"] == "HOLD"
    assert "10,450.50" in nicole["reason"]
    assert mark["status"] == "CLEARED"


def test_export_reports_csv_json_xml_with_masking(seeded_db):
    with db_session(seeded_db["db_path"]) as conn:
        import_library_xml(STARTER_DIR / "drop_folder" / "library_export_2026-11-20.xml", conn, "b1")
        import_accounting_csv(STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv", conn, "b1")

        ct_csv, body_csv = export_report(conn, "csv", masked=True)
        ct_json, body_json = export_report(conn, "json", masked=True)
        ct_xml, body_xml = export_report(conn, "xml", masked=True)

    assert "text/csv" in ct_csv
    rows = list(csv.DictReader(io.StringIO(body_csv)))
    assert len(rows) == 40
    assert all("***" in r["student_id"] for r in rows)

    assert "application/json" in ct_json
    parsed_json = json.loads(body_json)
    assert parsed_json["total_students"] == 40
    assert parsed_json["masked_ids"] is True

    assert "application/xml" in ct_xml
    root = ET.fromstring(body_xml)
    assert root.tag == "clearanceReport"
    assert len(root.findall("student")) == 40


def test_daily_hold_summary_script(seeded_db):
    with db_session(seeded_db["db_path"]) as conn:
        import_accounting_csv(STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv", conn, "b1")
        res = generate_hold_summary(conn, seeded_db["reports_dir"], seeded_db["log_dir"])

    assert res["counts"]["registrar"] == 1  # LOA student
    assert res["counts"]["accounting"] > 0
    assert (seeded_db["reports_dir"] / res["json_path"].split("\\")[-1].split("/")[-1]).exists()
