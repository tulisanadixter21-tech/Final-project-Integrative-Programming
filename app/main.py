"""DNSC e-Clearance Hub FastAPI application entrypoint."""

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.bootstrap import bootstrap_if_empty
from app.config import get_settings
from app.db import get_connection, init_db
from app.routes import admin, analytics, auth, clearance, reports, staff
from app.security import verify_audit_chain

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    init_db(settings.db_path)
    bootstrap_if_empty(settings)
    yield


app = FastAPI(
    title="DNSC e-Clearance Hub API",
    version="1.0.0",
    description="IT312 Final Project: Integrated clearance hub connecting Registrar, Library, Accounting, and Student Affairs.",
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(clearance.router)
app.include_router(staff.router)
app.include_router(reports.router)
app.include_router(admin.router)
app.include_router(analytics.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/api/health", tags=["system"])
def health_check():
    settings = get_settings()
    with get_connection(settings.db_path) as conn:
        student_count = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        chain = verify_audit_chain(conn)
    return {
        "status": "ok",
        "students_synced": int(student_count),
        "audit_chain_valid": chain["valid"],
    }


@app.get("/", include_in_schema=False)
def serve_index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.webmanifest", include_in_schema=False)
def serve_manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def serve_sw():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")
