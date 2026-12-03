"""Optional cloud cold-start bootstrap from synthetic starter_kit data when DB is empty."""

import json
import os
from pathlib import Path
import shutil

from app.clients.holidays_client import get_or_refresh_deadline
from app.clients.registrar_client import sync_students_to_db
from app.config import BASE_DIR, Settings
from app.db import db_session
from app.services.clearance_service import sync_registrar_prerequisite_holds
from scripts.process_drop_folder import process_drop_folder
from scripts.seed_demo import seed_users


def bootstrap_if_empty(settings: Settings) -> None:
    """Populate synthetic starter data on ephemeral environments (e.g. Vercel /tmp) if empty."""
    should_bootstrap = os.environ.get("VERCEL") == "1" or os.environ.get("AUTO_BOOTSTRAP") == "1"
    if not should_bootstrap:
        return

    starter_dir = BASE_DIR / "starter_kit"
    students_file = starter_dir / "registrar_students.json"
    if not students_file.exists():
        return

    with db_session(settings.db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        if int(count) > 0:
            return

        students = json.loads(students_file.read_text(encoding="utf-8"))["students"]
        sync_students_to_db(conn, students, actor_username="cloud_bootstrap", actor_role="admin")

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
                actor_username="cloud_bootstrap",
            )

        sync_registrar_prerequisite_holds(conn, actor_username="cloud_bootstrap")

        get_or_refresh_deadline(
            conn,
            api_url=settings.holidays_api_url,
            working_days=settings.clearance_working_days,
            timeout_seconds=settings.registrar_timeout_seconds,
            force_refresh=True,
        )
