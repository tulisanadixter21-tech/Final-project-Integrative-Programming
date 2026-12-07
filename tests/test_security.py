"""Security tests (R11-R17): auth, RBAC, SQLi, tampered/replayed files, signed QR slips, masking, hash chain."""

import shutil
import time

from app.db import db_session
from app.security import create_signed_token, verify_audit_chain, verify_password
from scripts.process_drop_folder import process_drop_folder
from tests.conftest import STARTER_DIR, copy_starter_drops


def _login(client, username: str, password: str = "TestPass!2026") -> str:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_salted_password_hashing_and_wrong_password(client, seeded_db):
    with db_session(seeded_db["db_path"]) as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE username = 'hub_admin'").fetchone()
    assert row["password_hash"].startswith("pbkdf2_sha256$")
    assert verify_password("TestPass!2026", row["password_hash"])
    assert not verify_password("WrongPassword", row["password_hash"])

    bad_login = client.post("/api/auth/login", json={"username": "hub_admin", "password": "WrongPassword"})
    assert bad_login.status_code == 401


def test_expired_and_tampered_tokens_rejected(client):
    expired = create_signed_token(
        {"typ": "access", "sub": "hub_admin", "role": "admin", "office": "all"},
        secret_key="test-app-secret-key-0123456789abcdef",
        ttl_seconds=-10,
    )
    resp_exp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert resp_exp.status_code == 401
    assert "expired" in resp_exp.json()["detail"].lower()

    resp_bad = client.get("/api/auth/me", headers={"Authorization": "Bearer abc.def"})
    assert resp_bad.status_code == 401


def test_rbac_wrong_role_and_wrong_office_blocked(client):
    student_tok = _login(client, "2026-29417")
    assert client.get("/api/staff/students", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403
    assert client.post("/api/admin/run-imports", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403
    assert client.get("/api/clearance/me?student_id=2023-59928", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403

    lib_tok = _login(client, "lib_staff")
    resp_wrong_office = client.post(
        "/api/staff/clearances/2026-29417",
        headers={"Authorization": f"Bearer {lib_tok}"},
        json={"office": "accounting", "status": "CLEARED", "reason": "Bypass attempt"},
    )
    assert resp_wrong_office.status_code == 403


def test_sql_injection_inputs_rejected_safely(client):
    admin_tok = _login(client, "hub_admin")
    # SQLi in login username
    r1 = client.post("/api/auth/login", json={"username": "admin' OR '1'='1", "password": "x"})
    assert r1.status_code == 400

    # SQLi in path student_id
    r2 = client.post(
        "/api/staff/clearances/2026-29417' OR 1=1--",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"office": "library", "status": "CLEARED", "reason": "test"},
    )
    assert r2.status_code == 400

    # SQLi in query filter
    r3 = client.get(
        "/api/staff/students?office=library' OR 1=1--",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert r3.status_code == 400


def test_tampered_drop_file_rejected_before_import(seeded_db):
    tamper_src = STARTER_DIR / "tamper_tests"
    for f in tamper_src.iterdir():
        if f.is_file():
            shutil.copy2(f, seeded_db["drop_dir"] / f.name)

    with db_session(seeded_db["db_path"]) as conn:
        result = process_drop_folder(
            drop_dir=seeded_db["drop_dir"],
            conn=conn,
            hmac_key="it312-starter-demo-key-change-me",
            log_dir=seeded_db["log_dir"],
        )
        # Ensure accounting clearance was NOT updated to CLEARED for tampered student
        reject_rows = conn.execute("SELECT status, reason FROM processed_manifests").fetchall()

    assert len(result["processed"]) == 0
    assert len(result["rejected_files"]) == 1
    assert "tampered" in result["rejected_files"][0]["reason"].lower()
    assert (seeded_db["drop_dir"] / "rejected" / "accounting_balances_2026-11-20.csv").exists()
    assert reject_rows[0]["status"] == "REJECTED"


def test_replayed_manifest_rejected(seeded_db):
    copy_starter_drops(seeded_db["drop_dir"])
    with db_session(seeded_db["db_path"]) as conn:
        first = process_drop_folder(
            drop_dir=seeded_db["drop_dir"],
            conn=conn,
            hmac_key="it312-starter-demo-key-change-me",
            log_dir=seeded_db["log_dir"],
        )
    assert len(first["processed"]) == 2

    # Replay the exact same signed drop files again
    copy_starter_drops(seeded_db["drop_dir"])
    with db_session(seeded_db["db_path"]) as conn:
        second = process_drop_folder(
            drop_dir=seeded_db["drop_dir"],
            conn=conn,
            hmac_key="it312-starter-demo-key-change-me",
            log_dir=seeded_db["log_dir"],
        )
    assert len(second["processed"]) == 0
    assert len(second["rejected_files"]) == 2
    assert all("replayed" in r["reason"].lower() for r in second["rejected_files"])


def test_clearance_slip_issuance_and_verification(client):
    student_tok = _login(client, "2026-29417")

    # Locked while Accounting is still on HOLD
    locked_resp = client.get("/api/clearance/slip", headers={"Authorization": f"Bearer {student_tok}"})
    assert locked_resp.status_code == 403

    # Clear Accounting so all 4 offices are CLEARED -> slip turns ON
    acct_tok = _login(client, "acct_staff")
    client.post(
        "/api/staff/clearances/2026-29417",
        headers={"Authorization": f"Bearer {acct_tok}"},
        json={"office": "accounting", "status": "CLEARED", "reason": "Tuition settled"},
    )

    slip_resp = client.get("/api/clearance/slip", headers={"Authorization": f"Bearer {student_tok}"})
    assert slip_resp.status_code == 200
    slip = slip_resp.json()
    assert slip["short_code"].startswith("DNSC-")
    assert slip["qr_image_data_url"].startswith("data:image/png;base64,")

    staff_tok = _login(client, "lib_staff")
    verify_resp = client.post(
        "/api/clearance/verify",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={"token": slip["token"]},
    )
    assert verify_resp.status_code == 200
    assert verify_resp.json()["valid"] is True
    assert verify_resp.json()["revoked"] is False

    # Tampered slip fails
    bad_verify = client.post(
        "/api/clearance/verify",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={"token": slip["token"] + "tamper"},
    )
    assert bad_verify.status_code == 400

    # A later hold automatically revokes the previously issued slip
    hold_resp = client.post(
        "/api/staff/clearances/2026-29417",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={"office": "library", "status": "HOLD", "reason": "Unreturned reference book"},
    )
    assert hold_resp.status_code == 200

    revoked_check = client.post(
        "/api/clearance/verify",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={"token": slip["short_code"]},
    )
    assert revoked_check.status_code == 200
    assert revoked_check.json()["valid"] is False
    assert revoked_check.json()["revoked"] is True
    assert "Unreturned reference book" in revoked_check.json()["revoke_reason"]

    # Student slip is locked again
    assert client.get("/api/clearance/slip", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403


def test_public_report_masks_student_ids(client):
    student_tok = _login(client, "2026-29417")
    resp = client.get("/api/reports/public", headers={"Authorization": f"Bearer {student_tok}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["masked_ids"] is True
    assert len(data["records"]) == 40
    assert all("***" in r["student_id"] for r in data["records"])


def test_hash_chain_audit_ledger_detects_tampering(client, seeded_db):
    osa_tok = _login(client, "osa_staff")
    client.post(
        "/api/staff/student-affairs/2026-29417",
        headers={"Authorization": f"Bearer {osa_tok}"},
        json={"org_memberships": "SSG", "unreturned_equipment": 0, "notes": "All good"},
    )
    admin_tok = _login(client, "hub_admin")
    audit_resp = client.get("/api/admin/audit-log", headers={"Authorization": f"Bearer {admin_tok}"})
    assert audit_resp.status_code == 200
    assert audit_resp.json()["chain_integrity"]["valid"] is True

    # Simulate direct DB tampering on an audit row
    with db_session(seeded_db["db_path"]) as conn:
        conn.execute("UPDATE audit_log SET details = 'TAMPERED' WHERE seq_no = 1")
        check = verify_audit_chain(conn)
    assert check["valid"] is False
    assert "Tampered" in check["error"]


def test_quick_login_presets_and_controls(client, seeded_db, monkeypatch):
    # Disabled by default when ENABLE_QUICK_LOGIN is not set
    disabled = client.post("/api/auth/quick-login", json={"preset": "staff_library"})
    assert disabled.status_code == 403

    monkeypatch.setenv("ENABLE_QUICK_LOGIN", "1")

    # Disallowed/SQLi presets rejected by allow-list
    for bad in ("unknown_role", "superadmin", "student_cleared' OR 1=1--"):
        assert client.post("/api/auth/quick-login", json={"preset": bad}).status_code == 400

    # Import drop files so some students become fully CLEARED and others stay on HOLD
    copy_starter_drops(seeded_db["drop_dir"])
    with db_session(seeded_db["db_path"]) as conn:
        process_drop_folder(
            drop_dir=seeded_db["drop_dir"],
            conn=conn,
            hmac_key="it312-starter-demo-key-change-me",
            log_dir=seeded_db["log_dir"],
        )

    cleared_resp = client.post("/api/auth/quick-login", json={"preset": "student_cleared"})
    assert cleared_resp.status_code == 200
    cleared_data = cleared_resp.json()
    assert cleared_data["user"]["role"] == "student"
    cleared_hdr = {"Authorization": f"Bearer {cleared_data['access_token']}"}
    assert client.get("/api/clearance/me", headers=cleared_hdr).json()["overall_status"] == "CLEARED"
    assert client.get("/api/clearance/slip", headers=cleared_hdr).status_code == 200

    hold_resp = client.post("/api/auth/quick-login", json={"preset": "student_hold"})
    assert hold_resp.status_code == 200
    hold_data = hold_resp.json()
    assert hold_data["user"]["role"] == "student"
    hold_hdr = {"Authorization": f"Bearer {hold_data['access_token']}"}
    assert client.get("/api/clearance/me", headers=hold_hdr).json()["overall_status"] == "HOLD"
    assert client.get("/api/clearance/slip", headers=hold_hdr).status_code == 403

    for preset, office in (
        ("staff_registrar", "registrar"),
        ("staff_library", "library"),
        ("staff_accounting", "accounting"),
        ("staff_osa", "student_affairs"),
    ):
        r = client.post("/api/auth/quick-login", json={"preset": preset})
        assert r.status_code == 200
        assert r.json()["user"]["role"] == "staff"
        assert r.json()["user"]["office"] == office

    admin_q = client.post("/api/auth/quick-login", json={"preset": "admin"})
    assert admin_q.status_code == 200
    assert admin_q.json()["user"]["role"] == "admin"
    assert admin_q.json()["user"]["username"] == "hub_admin"

    # Course-filtered not-cleared student quick sign-in
    it_hold = client.post("/api/auth/quick-login", json={"preset": "student_hold", "program_code": "IT"})
    assert it_hold.status_code == 200
    it_me = client.get("/api/clearance/me", headers={"Authorization": f"Bearer {it_hold.json()['access_token']}"})
    assert it_me.status_code == 200
    assert it_me.json()["program_code"] == "IT"
    assert it_me.json()["overall_status"] == "HOLD"

    # If a staff account changes its password, quick sign-in stops working for it
    lib_tok = _login(client, "lib_staff")
    client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {lib_tok}"},
        json={"current_password": "TestPass!2026", "new_password": "RotatedPass!99"},
    )
    assert client.post("/api/auth/quick-login", json={"preset": "staff_library"}).status_code == 401


def test_strict_office_module_isolation(client):
    lib_hdr = {"Authorization": f"Bearer {_login(client, 'lib_staff')}"}
    acct_hdr = {"Authorization": f"Bearer {_login(client, 'acct_staff')}"}
    osa_hdr = {"Authorization": f"Bearer {_login(client, 'osa_staff')}"}
    reg_hdr = {"Authorization": f"Bearer {_login(client, 'reg_staff')}"}
    admin_hdr = {"Authorization": f"Bearer {_login(client, 'hub_admin')}"}

    # 1. Roster redaction & cross-office query blocking
    assert client.get("/api/staff/students?office=accounting", headers=lib_hdr).status_code == 403
    lib_roster = client.get("/api/staff/students", headers=lib_hdr).json()
    assert lib_roster["office_scope"] == "library"
    assert all(
        len(s["offices"]) == 1 and s["offices"][0]["office"] == "library" and s["student_affairs_detail"] is None
        for s in lib_roster["students"]
    )

    # 2. Analytics isolation (Librarian never receives Accounting unpaid_tuition_php;
    #    Registrar receives read-only 4-office counts without other offices' financial amounts)
    lib_ov = client.get("/api/analytics/overview", headers=lib_hdr).json()
    assert lib_ov["scope_office"] == "library"
    assert len(lib_ov["office_summary"]) == 1
    assert "unpaid_tuition_php" not in lib_ov["obligation_metrics"]
    assert "unreturned_books_count" in lib_ov["obligation_metrics"]

    reg_ov = client.get("/api/analytics/overview", headers=reg_hdr).json()
    assert reg_ov["scope_office"] == "registrar"
    assert len(reg_ov["office_summary"]) == 4
    assert "loa_students_count" in reg_ov["obligation_metrics"]
    assert "unpaid_tuition_php" not in reg_ov["obligation_metrics"]
    assert "unpaid_library_fines_php" not in reg_ov["obligation_metrics"]
    assert "unreturned_books_count" not in reg_ov["obligation_metrics"]

    # 3. Official Registrar CSV/JSON/XML exports restricted to Registrar & Admin
    assert client.get("/api/reports/export?format=csv", headers=lib_hdr).status_code == 403
    assert client.get("/api/reports/export?format=csv", headers=acct_hdr).status_code == 403
    assert client.get("/api/reports/export?format=csv", headers=osa_hdr).status_code == 403
    assert client.get("/api/reports/export?format=csv", headers=reg_hdr).status_code == 200
    assert client.get("/api/reports/export?format=csv", headers=admin_hdr).status_code == 200

    # 4. Office-scoped signed file imports & reject logs
    xml_path = STARTER_DIR / "drop_folder" / "library_export_2026-11-20.xml"
    xml_man = STARTER_DIR / "drop_folder" / "library_export_2026-11-20.xml.manifest.json"
    csv_path = STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv"
    csv_man = STARTER_DIR / "drop_folder" / "accounting_balances_2026-11-20.csv.manifest.json"

    # Librarian blocked from uploading Accounting CSV, allowed for Library XML
    assert (
        client.post(
            "/api/admin/upload-import",
            headers=lib_hdr,
            files={
                "data_file": (csv_path.name, csv_path.read_bytes(), "text/csv"),
                "manifest_file": (csv_man.name, csv_man.read_bytes(), "application/json"),
            },
        ).status_code
        == 403
    )
    lib_imp = client.post(
        "/api/admin/upload-import",
        headers=lib_hdr,
        files={
            "data_file": (xml_path.name, xml_path.read_bytes(), "application/xml"),
            "manifest_file": (xml_man.name, xml_man.read_bytes(), "application/json"),
        },
    )
    assert lib_imp.status_code == 200
    assert len(lib_imp.json()["processed"]) == 1

    # Accounting blocked from uploading Library XML, allowed for Accounting CSV
    assert (
        client.post(
            "/api/admin/upload-import",
            headers=acct_hdr,
            files={
                "data_file": (xml_path.name, xml_path.read_bytes(), "application/xml"),
                "manifest_file": (xml_man.name, xml_man.read_bytes(), "application/json"),
            },
        ).status_code
        == 403
    )
    acct_imp = client.post(
        "/api/admin/upload-import",
        headers=acct_hdr,
        files={
            "data_file": (csv_path.name, csv_path.read_bytes(), "text/csv"),
            "manifest_file": (csv_man.name, csv_man.read_bytes(), "application/json"),
        },
    )
    assert acct_imp.status_code == 200
    assert acct_imp.json()["processed"][0]["accepted"] == 40

    # Scoped reject logs & blocked audit ledger for non-admin staff
    lib_rej = client.get("/api/admin/reject-log", headers=lib_hdr).json()
    assert all(r["source"] == "library" for r in lib_rej["rejects"])
    acct_rej = client.get("/api/admin/reject-log", headers=acct_hdr).json()
    assert all(r["source"] == "accounting" for r in acct_rej["rejects"])
    assert client.get("/api/admin/reject-log", headers=osa_hdr).status_code == 403
    assert client.get("/api/admin/audit-log", headers=lib_hdr).status_code == 403

    # 5. Counter QR slip verification redacts other offices' private financial remarks
    assert (
        client.post(
            "/api/staff/clearances/2025-40073",
            headers=reg_hdr,
            json={"office": "registrar", "status": "CLEARED", "reason": "Final sign-off"},
        ).status_code
        == 200
    )
    student_hdr = {"Authorization": f"Bearer {_login(client, '2025-40073')}"}
    slip = client.get("/api/clearance/slip", headers=student_hdr).json()
    client.post(
        "/api/staff/clearances/2025-40073",
        headers=acct_hdr,
        json={"office": "accounting", "status": "HOLD", "reason": "Unpaid tuition PHP 9,500.00"},
    )
    lib_ver = client.post("/api/clearance/verify", headers=lib_hdr, json={"token": slip["short_code"]}).json()
    assert lib_ver["revoked"] is True
    assert "9,500.00" not in lib_ver["revoke_reason"]
    assert len(lib_ver["student"]["offices"]) == 1
    assert lib_ver["student"]["offices"][0]["office"] == "library"


def test_registrar_sequential_gate_requires_other_offices_cleared(client):
    reg_hdr = {"Authorization": f"Bearer {_login(client, 'reg_staff')}"}
    acct_hdr = {"Authorization": f"Bearer {_login(client, 'acct_staff')}"}

    # Place Accounting hold on a cleared student (2025-40073)
    hold_res = client.post(
        "/api/staff/clearances/2025-40073",
        headers=acct_hdr,
        json={"office": "accounting", "status": "HOLD", "reason": "Pending tuition balance"},
    )
    assert hold_res.status_code == 200

    # Registrar cannot clear student while Accounting (or Library/OSA) is on HOLD
    blocked = client.post(
        "/api/staff/clearances/2025-40073",
        headers=reg_hdr,
        json={"office": "registrar", "status": "CLEARED", "reason": "Final registrar sign-off"},
    )
    assert blocked.status_code == 400
    assert "Accounting & Cashier" in blocked.json()["detail"]

    # Once Accounting clears, Registrar sign-off succeeds
    clear_acct = client.post(
        "/api/staff/clearances/2025-40073",
        headers=acct_hdr,
        json={"office": "accounting", "status": "CLEARED", "reason": "Paid in full"},
    )
    assert clear_acct.status_code == 200

    allowed = client.post(
        "/api/staff/clearances/2025-40073",
        headers=reg_hdr,
        json={"office": "registrar", "status": "CLEARED", "reason": "Final registrar sign-off"},
    )
    assert allowed.status_code == 200


def test_sync_registrar_prerequisite_holds_aligns_seeded_data(seeded_db):
    from app.db import db_session
    from app.services.clearance_service import sync_registrar_prerequisite_holds

    with db_session(seeded_db["db_path"]) as conn:
        updated = sync_registrar_prerequisite_holds(conn, actor_username="test_gate")
        assert updated > 0
        inconsistent = conn.execute(
            """
            SELECT r.student_id
            FROM clearances r
            JOIN clearances p ON r.student_id = p.student_id
            WHERE r.office = 'registrar' AND r.status = 'CLEARED'
              AND p.office IN ('library', 'accounting', 'student_affairs')
              AND p.status != 'CLEARED'
            """
        ).fetchall()
        assert inconsistent == []


def test_office_scoped_masked_report_export_for_staff(client):
    for uname, office in (
        ("lib_staff", "library"),
        ("acct_staff", "accounting"),
        ("osa_staff", "student_affairs"),
    ):
        tok = _login(client, uname)
        hdr = {"Authorization": f"Bearer {tok}"}

        csv_res = client.get("/api/reports/office-export?format=csv", headers=hdr)
        assert csv_res.status_code == 200
        assert "***" in csv_res.text

        json_res = client.get("/api/reports/office-export?format=json", headers=hdr)
        assert json_res.status_code == 200
        payload = json_res.json()
        assert payload["office"] == office
        assert payload["masked_ids"] is True
        assert payload["records"]
        first = payload["records"][0]
        assert "***" in first["student_id"]
        assert set(first.keys()) == {
            "student_id",
            "name",
            "program_code",
            "year_level",
            "office",
            "status",
            "reason",
            "updated_at",
        }


def test_registrar_announcements_and_student_visibility(client):
    reg_hdr = {"Authorization": f"Bearer {_login(client, 'reg_staff')}"}
    lib_hdr = {"Authorization": f"Bearer {_login(client, 'lib_staff')}"}
    stu_hdr = {"Authorization": f"Bearer {_login(client, '2025-40073')}"}

    # Non-Registrar staff cannot post announcements
    forbidden = client.post(
        "/api/staff/announcements",
        headers=lib_hdr,
        json={"title": "Test Notice", "message": "Should be blocked"},
    )
    assert forbidden.status_code == 403

    # Registrar posts an announcement
    created = client.post(
        "/api/staff/announcements",
        headers=reg_hdr,
        json={"title": "Signing Week", "message": "Clearance signing starts Monday."},
    )
    assert created.status_code == 201
    ann_id = created.json()["id"]

    # Student sees it in /api/clearance/me
    me = client.get("/api/clearance/me", headers=stu_hdr)
    assert me.status_code == 200
    assert any(a["title"] == "Signing Week" for a in me.json()["announcements"])

    # Registrar deletes it
    deleted = client.delete(f"/api/staff/announcements/{ann_id}", headers=reg_hdr)
    assert deleted.status_code == 200


def test_unique_persistent_qr_slip_and_smart_handoff_revert(client):
    acct_hdr = {"Authorization": f"Bearer {_login(client, 'acct_staff')}"}
    reg_hdr = {"Authorization": f"Bearer {_login(client, 'reg_staff')}"}
    admin_hdr = {"Authorization": f"Bearer {_login(client, 'hub_admin')}"}

    # Clear 2025-40073 across Accounting & Registrar (Library & OSA already cleared in starter)
    client.post(
        "/api/staff/clearances/2025-40073",
        headers=acct_hdr,
        json={"office": "accounting", "status": "CLEARED", "reason": "Paid"},
    )
    client.post(
        "/api/staff/clearances/2025-40073",
        headers=reg_hdr,
        json={"office": "registrar", "status": "CLEARED", "reason": "Final sign-off"},
    )
    stu_hdr = {"Authorization": f"Bearer {_login(client, '2025-40073')}"}

    # 1. Repeated /api/clearance/slip calls return the exact same unique short_code & token
    s1 = client.get("/api/clearance/slip", headers=stu_hdr).json()
    s2 = client.get("/api/clearance/slip", headers=stu_hdr).json()
    assert s1["short_code"] == s2["short_code"]
    assert s1["token"] == s2["token"]

    # 2. New Accounting hold revokes slip AND reverts Registrar to HOLD
    client.post(
        "/api/staff/clearances/2025-40073",
        headers=acct_hdr,
        json={"office": "accounting", "status": "HOLD", "reason": "Late lab fee"},
    )
    me_held = client.get("/api/clearance/me", headers=stu_hdr).json()
    reg_office = next(o for o in me_held["offices"] if o["office"] == "registrar")
    assert reg_office["status"] == "HOLD"
    assert "Accounting & Cashier" in reg_office["reason"]

    # 3. Clearing Accounting updates Registrar reason to "Ready for Final Registrar Sign-Off"
    client.post(
        "/api/staff/clearances/2025-40073",
        headers=acct_hdr,
        json={"office": "accounting", "status": "CLEARED", "reason": "Paid"},
    )
    me_ready = client.get("/api/clearance/me", headers=stu_hdr).json()
    reg_ready = next(o for o in me_ready["offices"] if o["office"] == "registrar")
    assert reg_ready["status"] == "HOLD"
    assert reg_ready["reason"] == "Ready for Final Registrar Sign-Off"

    # 4. Reset demo data is admin-only
    assert client.post("/api/admin/reset-demo", headers=reg_hdr).status_code == 403
    reset_res = client.post("/api/admin/reset-demo", headers=admin_hdr)
    assert reset_res.status_code == 200
    assert reset_res.json()["reset"] is True


def test_quick_login_hold_sticks_to_same_student_after_clearing(client, monkeypatch):
    monkeypatch.setenv("ENABLE_QUICK_LOGIN", "1")
    acct_hdr = {"Authorization": f"Bearer {_login(client, 'acct_staff')}"}
    reg_hdr = {"Authorization": f"Bearer {_login(client, 'reg_staff')}"}

    first = client.post("/api/auth/quick-login", json={"preset": "student_hold"}).json()
    sid = first["user"]["student_id"]
    assert sid == "2026-45942"

    # Clear Accounting & Registrar for this student so they become CLEARED overall
    assert (
        client.post(
            f"/api/staff/clearances/{sid}",
            headers=acct_hdr,
            json={"office": "accounting", "status": "CLEARED", "reason": "Paid"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/staff/clearances/{sid}",
            headers=reg_hdr,
            json={"office": "registrar", "status": "CLEARED", "reason": "Final sign-off"},
        ).status_code
        == 200
    )

    # Clicking Student · Not Cleared again still logs into the exact same student (now CLEARED!)
    second = client.post("/api/auth/quick-login", json={"preset": "student_hold"}).json()
    assert second["user"]["student_id"] == sid
    me = client.get("/api/clearance/me", headers={"Authorization": f"Bearer {second['access_token']}"}).json()
    assert me["overall_status"] == "CLEARED"

