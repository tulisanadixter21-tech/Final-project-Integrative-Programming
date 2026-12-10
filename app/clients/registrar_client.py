"""Registrar REST API client (R5) with paging, Retry-After on 503, 4xx/5xx & bad JSON handling."""

import sqlite3
import time
from typing import Any, Callable, Optional
import httpx

from app.security import append_audit_log, utc_now_iso, validate_student_id


class RegistrarClientError(Exception):
    """Raised when the Registrar API fails or returns an invalid payload."""

    def __init__(self, message: str, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RegistrarNotFoundError(RegistrarClientError):
    """Raised when a requested student ID does not exist in Registrar."""


class RegistrarClient:
    """Resilient client for the read-only Registrar REST API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_seconds: float = 5.0,
        max_retries: int = 5,
        transport: Optional[httpx.BaseTransport] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.transport = transport
        self.sleep_fn = sleep_fn

    def _request_json(self, path: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"X-API-Key": self.api_key}
        last_error: Optional[Exception] = None

        with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = client.get(url, headers=headers, params=params)
                except httpx.TimeoutException as exc:
                    last_error = exc
                    if attempt < self.max_retries:
                        self.sleep_fn(min(1.0 * (attempt + 1), 3.0))
                        continue
                    raise RegistrarClientError(f"Registrar API timed out on {path}") from exc
                except httpx.RequestError as exc:
                    raise RegistrarClientError(f"Registrar API connection error: {exc}") from exc

                if resp.status_code == 503:
                    retry_after_raw = resp.headers.get("Retry-After", "1")
                    try:
                        delay = max(0.0, min(float(retry_after_raw), 10.0))
                    except ValueError:
                        delay = 1.0
                    if attempt < self.max_retries:
                        self.sleep_fn(delay)
                        continue
                    raise RegistrarClientError("Registrar API returned 503 after max retries", status_code=503)

                if resp.status_code == 401:
                    raise RegistrarClientError("Registrar API rejected X-API-Key (401 Unauthorized)", status_code=401)
                if resp.status_code == 404:
                    raise RegistrarNotFoundError(f"Registrar resource not found: {path}", status_code=404)
                if 400 <= resp.status_code < 500:
                    raise RegistrarClientError(
                        f"Registrar API client error {resp.status_code}: {resp.text}",
                        status_code=resp.status_code,
                    )
                if resp.status_code >= 500:
                    if attempt < self.max_retries:
                        self.sleep_fn(1.0)
                        continue
                    raise RegistrarClientError(
                        f"Registrar API server error {resp.status_code}",
                        status_code=resp.status_code,
                    )

                try:
                    payload = resp.json()
                except ValueError as exc:
                    raise RegistrarClientError("Registrar API returned malformed JSON", status_code=resp.status_code) from exc

                if not isinstance(payload, dict):
                    raise RegistrarClientError("Registrar API JSON root must be an object", status_code=resp.status_code)
                return payload

        raise RegistrarClientError(f"Registrar API failed: {last_error}")

    def health_check(self) -> dict[str, Any]:
        return self._request_json("/api/v1/health")

    def fetch_all_students(self, page_size: int = 10) -> list[dict[str, Any]]:
        if not 1 <= page_size <= 20:
            raise ValueError("page_size must be between 1 and 20")
        students: list[dict[str, Any]] = []
        page = 1
        while True:
            payload = self._request_json("/api/v1/students", params={"page": page, "size": page_size})
            items = payload.get("data")
            if not isinstance(items, list):
                raise RegistrarClientError("Registrar paging response missing 'data' list")
            students.extend(items)
            if not payload.get("has_next"):
                break
            page += 1
        return students

    def fetch_student(self, student_id: str) -> dict[str, Any]:
        clean_id = validate_student_id(student_id)
        return self._request_json(f"/api/v1/students/{clean_id}")


def sync_students_to_db(
    conn: sqlite3.Connection,
    students: list[dict[str, Any]],
    actor_username: str = "system_sync",
    actor_role: str = "admin",
) -> dict[str, int]:
    """Upsert Registrar masterlist into SQLite and initialize per-office clearance rows."""
    now = utc_now_iso()
    synced = 0
    loa_holds = 0

    for item in students:
        student_id = validate_student_id(str(item["student_id"]))
        reg_status = str(item.get("status", "UNKNOWN")).strip().upper()
        conn.execute(
            """
            INSERT INTO students
                (student_id, last_name, first_name, middle_initial, program_code,
                 program_name, year_level, email, registrar_status, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(student_id) DO UPDATE SET
                last_name = excluded.last_name,
                first_name = excluded.first_name,
                middle_initial = excluded.middle_initial,
                program_code = excluded.program_code,
                program_name = excluded.program_name,
                year_level = excluded.year_level,
                email = excluded.email,
                registrar_status = excluded.registrar_status,
                synced_at = excluded.synced_at
            """,
            (
                student_id,
                str(item["last_name"]).strip(),
                str(item["first_name"]).strip(),
                str(item.get("middle_initial", "")).strip(),
                str(item["program_code"]).strip().upper(),
                str(item["program_name"]).strip(),
                int(item["year_level"]),
                str(item["email"]).strip().lower(),
                reg_status,
                now,
            ),
        )

        # Registrar clearance rule: ENROLLED -> CLEARED; LOA or other -> HOLD
        if reg_status == "ENROLLED":
            reg_clearance = "CLEARED"
            reg_reason = "Officially enrolled in Registrar masterlist"
        else:
            reg_clearance = "HOLD"
            reg_reason = f"Registrar status is {reg_status}; Registrar clearance required"
            loa_holds += 1
            conn.execute(
                """
                UPDATE issued_slips
                SET revoked = 1, revoked_at = ?, revoke_reason = ?
                WHERE student_id = ? AND revoked = 0
                """,
                (now, f"registrar: {reg_reason}"[:250], student_id),
            )

        conn.execute(
            """
            INSERT INTO clearances
                (student_id, office, status, reason, source_ref, updated_by, updated_at)
            VALUES (?, 'registrar', ?, ?, 'registrar_api', ?, ?)
            ON CONFLICT(student_id, office) DO UPDATE SET
                status = excluded.status,
                reason = excluded.reason,
                source_ref = excluded.source_ref,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (student_id, reg_clearance, reg_reason, actor_username, now),
        )

        # Ensure default rows exist for other offices without overwriting existing assessments
        defaults = [
            ("library", "CLEARED", "No library borrowing record on file"),
            ("accounting", "HOLD", "Awaiting Accounting balance import"),
            ("student_affairs", "CLEARED", "No pending Student Affairs obligations"),
        ]
        for office, default_status, default_reason in defaults:
            conn.execute(
                """
                INSERT OR IGNORE INTO clearances
                    (student_id, office, status, reason, source_ref, updated_by, updated_at)
                VALUES (?, ?, ?, ?, 'default_init', ?, ?)
                """,
                (student_id, office, default_status, default_reason, actor_username, now),
            )
        synced += 1

    append_audit_log(
        conn,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_office="registrar",
        action="REGISTRAR_SYNC",
        office="registrar",
        details=f"Synced {synced} students from Registrar API ({loa_holds} non-ENROLLED HOLDs)",
    )
    return {"synced": synced, "non_enrolled_holds": loa_holds}
