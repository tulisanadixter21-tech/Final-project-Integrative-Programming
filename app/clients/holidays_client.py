"""Nager.Date Public Holidays API client & working-day deadline calculator (R6)."""

from datetime import date, timedelta
import json
import sqlite3
from typing import Any, Optional
import httpx

from app.security import utc_now_iso


class HolidaysClientError(Exception):
    """Raised when the public holidays API fails and no cached data exists."""


def fetch_ph_holidays(
    api_url: str,
    timeout_seconds: float = 5.0,
    transport: Optional[httpx.BaseTransport] = None,
) -> list[dict[str, Any]]:
    """Fetch Philippine public holidays from Nager.Date."""
    try:
        with httpx.Client(timeout=timeout_seconds, transport=transport) as client:
            resp = client.get(api_url)
    except httpx.RequestError as exc:
        raise HolidaysClientError(f"Failed to reach holidays API: {exc}") from exc

    if resp.status_code != 200:
        raise HolidaysClientError(f"Holidays API returned status {resp.status_code}")

    try:
        data = resp.json()
    except ValueError as exc:
        raise HolidaysClientError("Holidays API returned malformed JSON") from exc

    if not isinstance(data, list):
        raise HolidaysClientError("Holidays API response must be a JSON array")

    cleaned: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict) and "date" in item:
            # Validate ISO date
            date.fromisoformat(str(item["date"]))
            cleaned.append(
                {
                    "date": str(item["date"]),
                    "localName": str(item.get("localName", item.get("name", "Holiday"))),
                    "name": str(item.get("name", "Holiday")),
                }
            )
    return cleaned


def compute_clearance_deadline(
    start_date: date,
    working_days: int,
    holiday_dates: set[date],
) -> tuple[date, list[dict[str, str]]]:
    """Advance N working days from start_date, skipping weekends and PH public holidays."""
    if working_days < 1:
        raise ValueError("working_days must be >= 1")

    current = start_date
    counted = 0
    skipped: list[dict[str, str]] = []

    while counted < working_days:
        current += timedelta(days=1)
        if current.weekday() >= 5:
            skipped.append({"date": current.isoformat(), "reason": "Weekend"})
            continue
        if current in holiday_dates:
            skipped.append({"date": current.isoformat(), "reason": "PH Public Holiday"})
            continue
        counted += 1

    return current, skipped


def get_or_refresh_deadline(
    conn: sqlite3.Connection,
    api_url: str,
    term: str = "1S 2026-2027",
    start_date: Optional[date] = None,
    working_days: int = 10,
    timeout_seconds: float = 5.0,
    transport: Optional[httpx.BaseTransport] = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return clearance deadline, fetching Nager.Date PH holidays or falling back to DB cache."""
    effective_start = start_date or date.today()
    cached = conn.execute(
        "SELECT * FROM clearance_deadlines WHERE term = ?",
        (term,),
    ).fetchone()

    if cached and not force_refresh:
        holidays = json.loads(cached["holidays_json"])
        holiday_dates = {date.fromisoformat(h["date"]) for h in holidays}
        deadline_dt = date.fromisoformat(cached["deadline_date"])
        return {
            "term": cached["term"],
            "start_date": cached["start_date"],
            "working_days": int(cached["working_days"]),
            "deadline_date": deadline_dt.isoformat(),
            "holidays_in_window": [
                h for h in holidays
                if date.fromisoformat(cached["start_date"]) < date.fromisoformat(h["date"]) <= deadline_dt
            ],
            "total_holidays_loaded": len(holiday_dates),
            "source": "cache",
            "computed_at": cached["computed_at"],
        }

    source = "nager.date"
    try:
        holidays = fetch_ph_holidays(api_url, timeout_seconds=timeout_seconds, transport=transport)
    except HolidaysClientError:
        if cached:
            holidays = json.loads(cached["holidays_json"])
            source = "cache_fallback"
        else:
            # Known 2026 PH holidays fallback only if offline & uncached
            holidays = [
                {"date": "2026-11-01", "localName": "All Saints' Day", "name": "All Saints' Day"},
                {"date": "2026-11-30", "localName": "Bonifacio Day", "name": "Bonifacio Day"},
                {"date": "2026-12-08", "localName": "Feast of the Immaculate Conception", "name": "Feast of the Immaculate Conception"},
                {"date": "2026-12-25", "localName": "Christmas Day", "name": "Christmas Day"},
                {"date": "2026-12-30", "localName": "Rizal Day", "name": "Rizal Day"},
            ]
            source = "offline_fallback"

    holiday_dates = {date.fromisoformat(h["date"]) for h in holidays}
    deadline_dt, skipped = compute_clearance_deadline(effective_start, working_days, holiday_dates)
    now = utc_now_iso()

    conn.execute(
        """
        INSERT INTO clearance_deadlines
            (term, start_date, working_days, deadline_date, holidays_json, computed_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(term) DO UPDATE SET
            start_date = excluded.start_date,
            working_days = excluded.working_days,
            deadline_date = excluded.deadline_date,
            holidays_json = excluded.holidays_json,
            computed_at = excluded.computed_at
        """,
        (term, effective_start.isoformat(), working_days, deadline_dt.isoformat(), json.dumps(holidays), now),
    )

    return {
        "term": term,
        "start_date": effective_start.isoformat(),
        "working_days": working_days,
        "deadline_date": deadline_dt.isoformat(),
        "holidays_in_window": [
            h for h in holidays
            if effective_start < date.fromisoformat(h["date"]) <= deadline_dt
        ],
        "skipped_days": skipped,
        "total_holidays_loaded": len(holiday_dates),
        "source": source,
        "computed_at": now,
    }
