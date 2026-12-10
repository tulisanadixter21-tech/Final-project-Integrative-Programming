"""Pytest fixtures for isolated DB, starter kit paths, and FastAPI TestClient."""

import json
from pathlib import Path
import shutil
import pytest
from fastapi.testclient import TestClient

from app.clients.registrar_client import sync_students_to_db
from app.db import db_session, init_db
from app.main import app
from scripts.seed_demo import seed_users

STARTER_DIR = Path(__file__).resolve().parent.parent / "starter_kit"


@pytest.fixture()
def env_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "test_hub.db"
    drop_dir = tmp_path / "drop_folder"
    log_dir = tmp_path / "logs"
    reports_dir = tmp_path / "reports_out"
    drop_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("APP_SECRET_KEY", "test-app-secret-key-0123456789abcdef")
    monkeypatch.setenv("SLIP_HMAC_KEY", "test-slip-hmac-key-0123456789abcdef")
    monkeypatch.setenv("IMPORT_HMAC_KEY", "it312-starter-demo-key-change-me")
    monkeypatch.setenv("HUB_DB_PATH", str(db_path))
    monkeypatch.setenv("DROP_FOLDER_PATH", str(drop_dir))
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    monkeypatch.setenv("REPORTS_DIR", str(reports_dir))
    monkeypatch.setenv("REGISTRAR_API_KEY", "test-registrar-key")
    monkeypatch.setenv("SEED_DEFAULT_PASSWORD", "TestPass!2026")
    monkeypatch.setenv("TOKEN_TTL_SECONDS", "3600")
    monkeypatch.setenv("SLIP_TTL_SECONDS", "3600")
    monkeypatch.setenv("CLEARANCE_WORKING_DAYS", "10")
    monkeypatch.delenv("ENABLE_QUICK_LOGIN", raising=False)

    init_db(db_path)
    return {
        "tmp_path": tmp_path,
        "db_path": db_path,
        "drop_dir": drop_dir,
        "log_dir": log_dir,
        "reports_dir": reports_dir,
    }


@pytest.fixture()
def seeded_db(env_setup):
    students = json.loads((STARTER_DIR / "registrar_students.json").read_text(encoding="utf-8"))["students"]
    with db_session(env_setup["db_path"]) as conn:
        sync_students_to_db(conn, students)
        seed_users(conn, "TestPass!2026")
    return env_setup


@pytest.fixture()
def client(seeded_db) -> TestClient:
    with TestClient(app) as tc:
        yield tc


def copy_starter_drops(dest_dir: Path) -> None:
    src_drop = STARTER_DIR / "drop_folder"
    for item in src_drop.iterdir():
        if item.is_file():
            shutil.copy2(item, dest_dir / item.name)
