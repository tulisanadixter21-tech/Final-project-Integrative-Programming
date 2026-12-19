# DNSC e-Clearance Hub (IT312 Final Project — Track A, Group of 5)

An integrated end-of-semester clearance system for **Davao del Norte State College (DNSC)** built with **Python 3**, **FastAPI**, **SQLite**, and a **Mobile-Friendly Progressive Web App (PWA)**.

It connects four separate office systems into one unified clearance hub:
1. **Registrar** — Read-only JSON REST API (`starter_kit/registrar_mock_api.py`), master record for all students.
2. **Library** — Nightly XML export (`library_export_*.xml`) verified by HMAC-SHA256 manifest.
3. **Accounting / Cashier** — Daily CSV export (`accounting_balances_*.csv`) verified by HMAC-SHA256 manifest.
4. **Student Affairs (OSA)** — Staff manual entry form inside the Hub UI.
5. **Nager.Date Public Holidays API** — Sets the clearance deadline (`N` working days, skipping weekends and Philippine public holidays).

---

## Emerging Technologies (Module 2 — R4)
1. **Mobile-Friendly Progressive Web App (PWA)** (`manifest.webmanifest` + `sw.js`): Responsive mobile-first interface installable on phones with offline app-shell & last-status caching so students and raters can check clearance status from any phone.
2. **Tamper-Evident Hash-Chain Sign-Off Ledger** (`app/security.py`): Every clearance import, manual OSA entry, staff sign-off/hold, and slip verification is chained via SHA-256 (`prev_hash` -> `entry_hash`) and verifiable via `/api/admin/audit-log`.
*(Plus **Verifiable QR Clearance Slip** with HMAC-signed token & short code for R15.)*

---

## Environment Variables (Names Only — Do NOT Commit `.env`)
Copy `.env.example` to `.env` and fill in your own keys:
- `APP_SECRET_KEY` — Secret key for signing bearer auth tokens
- `SLIP_HMAC_KEY` — Secret key for signing QR clearance slip tokens
- `IMPORT_HMAC_KEY` — Secret key for verifying drop-folder `.manifest.json` HMAC signatures
- `TOKEN_TTL_SECONDS` — Auth token lifetime in seconds
- `SLIP_TTL_SECONDS` — QR clearance slip token lifetime in seconds
- `CLEARANCE_WORKING_DAYS` — Working days used to compute clearance deadline
- `HUB_DB_PATH` — Path to SQLite database (`data/clearance_hub.db`)
- `DROP_FOLDER_PATH` — Path to drop folder (`drop_folder`)
- `LOG_DIR` — Path to timestamped automation logs (`logs`)
- `REPORTS_DIR` — Path to daily HOLD summary outputs (`reports_out`)
- `REGISTRAR_BASE_URL` — Base URL of the Registrar REST API
- `REGISTRAR_API_KEY` — `X-API-Key` sent to the Registrar API
- `REGISTRAR_TIMEOUT_SECONDS` — HTTP timeout in seconds
- `REGISTRAR_MAX_RETRIES` — Retry count on `503` / transient failures
- `HOLIDAYS_API_URL` — Nager.Date endpoint (`https://date.nager.at/api/v3/PublicHolidays/2026/PH`)
- `SEED_DEFAULT_PASSWORD` — Initial password used when running `scripts/seed_demo.py`

---

## Quick Setup & Run Guide

### 1. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env with your own secret keys and REGISTRAR_API_KEY
```

### 2. Start the Mock Registrar API (Terminal 1)
```powershell
$env:REGISTRAR_API_KEY="dev-registrar-api-key-2026"
python starter_kit/registrar_mock_api.py
```

### 3. Start the Hub Server & PWA Client (Terminal 2)
```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Open `http://127.0.0.1:8000` in your browser (or mobile browser on the same network).

### 4. Sync Registrar, Seed Demo Accounts, and Run Drop-Folder Importer
1. Copy starter drop files into `drop_folder/` (note: `.env` must use the matching `IMPORT_HMAC_KEY` when testing starter kit drops):
   ```powershell
   New-Item -ItemType Directory -Force drop_folder | Out-Null
   Copy-Item starter_kit\drop_folder\* drop_folder\
   ```
2. Run drop-folder importer & daily HOLD summary:
   ```powershell
   python -m scripts.process_drop_folder
   python -m scripts.daily_hold_summary
   ```
3. Or sign in as `hub_admin` in the web UI -> **Admin & Audit Ledger** tab -> click **Sync Registrar API & Holidays** and **Run Drop-Folder Importer**.

### 5. Run the Automated Test Suite (R17)
```powershell
python -m pytest -v
```
Good day everyone!
======================================================================











