"""Application configuration loaded from environment variables and .env."""

from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    """Runtime settings sourced exclusively from environment variables."""

    app_secret_key: str
    slip_hmac_key: str
    import_hmac_key: str
    token_ttl_seconds: int
    slip_ttl_seconds: int
    clearance_working_days: int
    db_path: Path
    drop_folder_path: Path
    log_dir: Path
    reports_dir: Path
    registrar_base_url: str
    registrar_api_key: str
    registrar_timeout_seconds: float
    registrar_max_retries: int
    holidays_api_url: str
    enable_quick_login: bool


def _resolve_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (BASE_DIR / p)


def get_settings() -> Settings:
    """Read fresh settings from environment variables."""
    app_secret = os.environ.get("APP_SECRET_KEY", "")
    slip_secret = os.environ.get("SLIP_HMAC_KEY", "")
    import_secret = os.environ.get("IMPORT_HMAC_KEY", "")
    if not app_secret or not slip_secret or not import_secret:
        raise RuntimeError(
            "Missing required security secrets (APP_SECRET_KEY, SLIP_HMAC_KEY, IMPORT_HMAC_KEY). "
            "Configure them in .env or Vercel Environment Variables."
        )

    is_vercel = os.environ.get("VERCEL") == "1"
    default_db = "/tmp/clearance_hub.db" if is_vercel else "data/clearance_hub.db"
    default_drop = "/tmp/drop_folder" if is_vercel else "drop_folder"
    default_logs = "/tmp/logs" if is_vercel else "logs"
    default_reports = "/tmp/reports_out" if is_vercel else "reports_out"

    return Settings(
        app_secret_key=app_secret,
        slip_hmac_key=slip_secret,
        import_hmac_key=import_secret,
        token_ttl_seconds=int(os.environ.get("TOKEN_TTL_SECONDS", "3600")),
        slip_ttl_seconds=int(os.environ.get("SLIP_TTL_SECONDS", "86400")),
        clearance_working_days=int(os.environ.get("CLEARANCE_WORKING_DAYS", "10")),
        db_path=_resolve_path(os.environ.get("HUB_DB_PATH", default_db)),
        drop_folder_path=_resolve_path(os.environ.get("DROP_FOLDER_PATH", default_drop)),
        log_dir=_resolve_path(os.environ.get("LOG_DIR", default_logs)),
        reports_dir=_resolve_path(os.environ.get("REPORTS_DIR", default_reports)),
        registrar_base_url=os.environ.get("REGISTRAR_BASE_URL", "http://127.0.0.1:8001").rstrip("/"),
        registrar_api_key=os.environ.get("REGISTRAR_API_KEY", ""),
        registrar_timeout_seconds=float(os.environ.get("REGISTRAR_TIMEOUT_SECONDS", "5")),
        registrar_max_retries=int(os.environ.get("REGISTRAR_MAX_RETRIES", "5")),
        holidays_api_url=os.environ.get(
            "HOLIDAYS_API_URL", "https://date.nager.at/api/v3/PublicHolidays/2026/PH"
        ),
        enable_quick_login=os.environ.get("ENABLE_QUICK_LOGIN", "0").strip().lower()
        in ("1", "true", "yes"),
    )
