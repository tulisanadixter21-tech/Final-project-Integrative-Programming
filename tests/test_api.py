"""External API client, deadline calculator, Hub REST API, and drop-folder automation tests (R1, R5-R8)."""

from datetime import date
import json
import httpx
import pytest

from app.clients.holidays_client import compute_clearance_deadline, fetch_ph_holidays
from app.clients.registrar_client import RegistrarClient, RegistrarClientError, RegistrarNotFoundError
from app.db import db_session
from scripts.process_drop_folder import process_drop_folder
from tests.conftest import STARTER_DIR, copy_starter_drops


def _login(client, username: str, password: str = "TestPass!2026") -> str:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_registrar_client_paging_and_503_retry():
    all_students = json.loads((STARTER_DIR / "registrar_students.json").read_text(encoding="utf-8"))["students"]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 2:
            return httpx.Response(503, json={"error": "busy"}, headers={"Retry-After": "0"})
        page = int(request.url.params.get("page", "1"))
        size = int(request.url.params.get("size", "10"))
        start = (page - 1) * size
        chunk = all_students[start:start + size]
        return httpx.Response(
            200,
            json={"page": page, "size": size, "total": len(all_students), "has_next": start + size < len(all_students), "data": chunk},
        )

    rc = RegistrarClient(
        "http://mock",
        "key",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    fetched = rc.fetch_all_students(page_size=10)
    assert len(fetched) == 40
    assert calls["n"] == 5  # 4 pages + 1 retry on 503


@pytest.mark.parametrize(
    "status_code,body_text,expected_exc",
    [
        (401, '{"error":"bad key"}', RegistrarClientError),
        (404, '{"error":"not found"}', RegistrarNotFoundError),
        (400, '{"error":"bad paging"}', RegistrarClientError),
        (200, "NOT_JSON{{{", RegistrarClientError),
    ],
)
def test_registrar_client_handles_errors_and_bad_json(status_code, body_text, expected_exc):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text=body_text)

    rc = RegistrarClient("http://mock", "key", transport=httpx.MockTransport(handler), sleep_fn=lambda _: None)
    with pytest.raises(expected_exc):
        rc.fetch_student("2023-59928")


def test_registrar_client_handles_timeout():
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    rc = RegistrarClient(
        "http://mock", "key", max_retries=1, transport=httpx.MockTransport(handler), sleep_fn=lambda _: None
    )
    with pytest.raises(RegistrarClientError, match="timed out"):
        rc.health_check()


def test_holidays_client_and_deadline_skips_weekends_and_ph_holidays():
    sample_holidays = [
        {"date": "2026-11-30", "localName": "Bonifacio Day", "name": "Bonifacio Day"},
        {"date": "2026-12-08", "localName": "Immaculate Conception", "name": "Immaculate Conception"},
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=sample_holidays)

    holidays = fetch_ph_holidays("https://date.nager.at/api/v3/PublicHolidays/2026/PH", transport=httpx.MockTransport(handler))
    holiday_dates = {date.fromisoformat(h["date"]) for h in holidays}
    # Start Friday 2026-11-27, 5 working days -> skips Sat 28, Sun 29, Mon 30 (Bonifacio Day)
    # Working days: Dec 1 (1), Dec 2 (2), Dec 3 (3), Dec 4 (4), [Sat 5, Sun 6], Dec 7 (5)
    deadline, skipped = compute_clearance_deadline(date(2026, 11, 27), 5, holiday_dates)
    assert deadline == date(2026, 12, 7)
    assert any(s["date"] == "2026-11-30" and s["reason"] == "PH Public Holiday" for s in skipped)


def test_student_views_own_clearance_and_loa_student_is_held(client):
    # 2025-81367 is on LOA in starter_kit/registrar_students.json
    tok = _login(client, "2025-81367")
    resp = client.get("/api/clearance/me", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["registrar_status"] == "LOA"
    assert data["overall_status"] == "HOLD"
    assert any(o["office"] == "registrar" and o["status"] == "HOLD" for o in data["offices"])


def test_staff_signoff_and_student_affairs_manual_entry(client):
    osa_tok = _login(client, "osa_staff")
    resp = client.post(
        "/api/staff/student-affairs/2026-29417",
        headers={"Authorization": f"Bearer {osa_tok}"},
        json={"org_memberships": "ICPEP", "unreturned_equipment": 2, "notes": "2 sports jerseys unreturned"},
    )
    assert resp.status_code == 200
    assert resp.json()["overall_status"] == "HOLD"

    # Now return equipment and clear
    resp2 = client.post(
        "/api/staff/student-affairs/2026-29417",
        headers={"Authorization": f"Bearer {osa_tok}"},
        json={"org_memberships": "ICPEP", "unreturned_equipment": 0, "notes": "Returned all jerseys"},
    )
    assert resp2.status_code == 200
    assert any(o["office"] == "student_affairs" and o["status"] == "CLEARED" for o in resp2.json()["offices"])


def test_process_drop_folder_archives_and_writes_log(seeded_db):
    copy_starter_drops(seeded_db["drop_dir"])
    with db_session(seeded_db["db_path"]) as conn:
        result = process_drop_folder(
            drop_dir=seeded_db["drop_dir"],
            conn=conn,
            hmac_key="it312-starter-demo-key-change-me",
            log_dir=seeded_db["log_dir"],
        )

    assert len(result["processed"]) == 2
    assert len(result["rejected_files"]) == 0
    assert (seeded_db["drop_dir"] / "archive" / "library_export_2026-11-20.xml").exists()
    assert (seeded_db["drop_dir"] / "archive" / "accounting_balances_2026-11-20.csv").exists()
    assert len(list(seeded_db["log_dir"].glob("import_*.log"))) == 1


def test_analytics_public_and_staff_overview(client):
    # Unauthenticated and student access to analytics must be blocked
    assert client.get("/api/analytics/public-stats").status_code == 401
    assert client.get("/api/analytics/overview").status_code == 401

    student_tok = _login(client, "2026-29417")
    assert client.get("/api/analytics/public-stats", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403
    assert client.get("/api/analytics/overview", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403

    admin_tok = _login(client, "hub_admin")
    pub = client.get("/api/analytics/public-stats", headers={"Authorization": f"Bearer {admin_tok}"})
    assert pub.status_code == 200
    assert pub.json()["total_students"] == 40
    assert len(pub.json()["office_summary"]) == 4

    ov = client.get("/api/analytics/overview", headers={"Authorization": f"Bearer {admin_tok}"})
    assert ov.status_code == 200
    data = ov.json()
    assert data["loa_count"] == 1
    assert len(data["by_program"]) == 5
    assert len(data["by_year_level"]) == 4


def test_short_code_slip_verification_and_password_change(client):
    acct_tok = _login(client, "acct_staff")
    client.post(
        "/api/staff/clearances/2026-29417",
        headers={"Authorization": f"Bearer {acct_tok}"},
        json={"office": "accounting", "status": "CLEARED", "reason": "Paid in full"},
    )

    student_tok = _login(client, "2026-29417")
    slip = client.get("/api/clearance/slip", headers={"Authorization": f"Bearer {student_tok}"}).json()

    staff_tok = _login(client, "lib_staff")
    verify = client.post(
        "/api/clearance/verify",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={"token": slip["short_code"]},
    )
    assert verify.status_code == 200
    assert verify.json()["valid"] is True
    assert verify.json()["revoked"] is False

    # Change password and re-login
    bad_pw = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {student_tok}"},
        json={"current_password": "wrong", "new_password": "NewPassword!99"},
    )
    assert bad_pw.status_code == 401

    ok_pw = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {student_tok}"},
        json={"current_password": "TestPass!2026", "new_password": "NewPassword!99"},
    )
    assert ok_pw.status_code == 200
    assert _login(client, "2026-29417", "NewPassword!99")


def test_bulk_clearances_and_rbac(client):
    lib_tok = _login(client, "lib_staff")
    forbidden = client.post(
        "/api/staff/bulk-clearances",
        headers={"Authorization": f"Bearer {lib_tok}"},
        json={"student_ids": ["2026-29417"], "office": "accounting", "status": "CLEARED"},
    )
    assert forbidden.status_code == 403

    ok = client.post(
        "/api/staff/bulk-clearances",
        headers={"Authorization": f"Bearer {lib_tok}"},
        json={"student_ids": ["2026-29417", "2023-25851"], "office": "library", "status": "CLEARED", "reason": "Bulk OK"},
    )
    assert ok.status_code == 200
    assert ok.json()["updated_count"] == 2


def test_admin_upload_tamper_test_and_hold_summary(client):
    admin_tok = _login(client, "hub_admin")
    hdr = {"Authorization": f"Bearer {admin_tok}"}

    tamper = client.post("/api/admin/run-tamper-test", headers=hdr)
    assert tamper.status_code == 200
    assert tamper.json()["rejected"] is True

    csv_path = STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv"
    man_path = STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv.manifest.json"
    upload = client.post(
        "/api/admin/upload-import",
        headers=hdr,
        files={
            "data_file": (csv_path.name, csv_path.read_bytes(), "text/csv"),
            "manifest_file": (man_path.name, man_path.read_bytes(), "application/json"),
        },
    )
    assert upload.status_code == 200
    assert len(upload.json()["processed"]) == 1
    assert upload.json()["processed"][0]["accepted"] == 40

    hold_json = client.get("/api/admin/hold-summary", headers=hdr)
    assert hold_json.status_code == 200
    assert hold_json.json()["counts"]["accounting"] == 21

    hold_txt = client.get("/api/admin/hold-summary?download=txt", headers=hdr)
    assert hold_txt.status_code == 200
    assert "Daily Students on HOLD Summary" in hold_txt.text
