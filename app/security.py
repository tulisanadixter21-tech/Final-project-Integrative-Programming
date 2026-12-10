"""Security controls (R11-R16): hashing, tokens, RBAC, allow-lists, HMAC manifests, QR slips, masking, hash-chain audit."""

import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Optional

STUDENT_ID_RE = re.compile(r"^\d{4}-\d{5}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
VALID_OFFICES = frozenset({"registrar", "library", "accounting", "student_affairs"})
VALID_STATUSES = frozenset({"CLEARED", "HOLD"})
VALID_ROLES = frozenset({"student", "staff", "admin"})
VALID_EXPORT_FORMATS = frozenset({"csv", "json", "xml"})

PROGRAM_CODE_MAP = {
    "AGRI": "AGRI",
    "BSA": "AGRI",
    "CRIM": "CRIM",
    "BSCRIM": "CRIM",
    "EDMATH": "EDMATH",
    "BSED-MATH": "EDMATH",
    "BSEDMATH": "EDMATH",
    "IS": "IS",
    "BSIS": "IS",
    "IT": "IT",
    "BSIT": "IT",
}


class ValidationError(ValueError):
    """Raised when an input fails allow-list validation."""


class AuthError(Exception):
    """Raised on authentication or token verification failure."""


class ManifestError(Exception):
    """Raised when an import manifest fails HMAC, hash, or replay verification."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# R11: Allow-list Input Validators
# ---------------------------------------------------------------------------

def validate_student_id(value: str) -> str:
    cleaned = (value or "").strip()
    if not STUDENT_ID_RE.fullmatch(cleaned):
        raise ValidationError(f"Invalid student_id '{value}': expected YYYY-NNNNN")
    return cleaned


def validate_username(value: str) -> str:
    cleaned = (value or "").strip()
    if not USERNAME_RE.fullmatch(cleaned):
        raise ValidationError("Invalid username format")
    return cleaned


def validate_office(value: str) -> str:
    cleaned = (value or "").strip().lower()
    if cleaned not in VALID_OFFICES:
        raise ValidationError(f"Unsupported office '{value}'")
    return cleaned


def validate_status(value: str) -> str:
    cleaned = (value or "").strip().upper()
    if cleaned not in VALID_STATUSES:
        raise ValidationError(f"Unsupported status '{value}': must be CLEARED or HOLD")
    return cleaned


def validate_export_format(value: str) -> str:
    cleaned = (value or "").strip().lower()
    if cleaned not in VALID_EXPORT_FORMATS:
        raise ValidationError(f"Unsupported export format '{value}': must be csv, json, or xml")
    return cleaned


def validate_safe_text(value: str, field_name: str = "text", required: bool = False, max_len: int = 250) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", (value or "")).strip()
    if required and not cleaned:
        raise ValidationError(f"{field_name} is required")
    if len(cleaned) > max_len:
        raise ValidationError(f"{field_name} exceeds maximum length of {max_len}")
    return cleaned


def map_program_code(raw_code: str) -> Optional[str]:
    """Map an office-specific program code onto the Registrar canonical code, or None if unknown."""
    if not raw_code:
        return None
    return PROGRAM_CODE_MAP.get(raw_code.strip().upper())


# ---------------------------------------------------------------------------
# R12: Salted Password Hashing (PBKDF2-HMAC-SHA256) & Signed Tokens
# ---------------------------------------------------------------------------

def hash_password(password: str, iterations: int = 200_000) -> str:
    if not password or len(password) < 6:
        raise ValidationError("Password must be at least 6 characters")
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iter_str, salt_hex, hash_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_signed_token(payload: dict[str, Any], secret_key: str, ttl_seconds: int) -> str:
    now = int(time.time())
    body = dict(payload)
    body.setdefault("iat", now)
    body["exp"] = now + ttl_seconds
    raw_body = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    encoded_body = _b64url_encode(raw_body)
    sig = hmac.new(secret_key.encode("utf-8"), encoded_body.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded_body}.{_b64url_encode(sig)}"


def verify_signed_token(token: str, secret_key: str) -> dict[str, Any]:
    if not token or "." not in token:
        raise AuthError("Malformed token")
    try:
        encoded_body, encoded_sig = token.split(".", 1)
        expected_sig = hmac.new(
            secret_key.encode("utf-8"), encoded_body.encode("ascii"), hashlib.sha256
        ).digest()
        provided_sig = _b64url_decode(encoded_sig)
    except Exception as exc:
        raise AuthError("Invalid token encoding") from exc

    if not hmac.compare_digest(expected_sig, provided_sig):
        raise AuthError("Invalid token signature")

    try:
        payload = json.loads(_b64url_decode(encoded_body).decode("utf-8"))
    except Exception as exc:
        raise AuthError("Corrupted token payload") from exc

    if int(payload.get("exp", 0)) < int(time.time()):
        raise AuthError("Token expired")
    return payload


# ---------------------------------------------------------------------------
# R14: Signed Import Manifest Verification + Anti-Replay
# ---------------------------------------------------------------------------

def sign_manifest_dict(manifest_without_sig: dict[str, Any], hmac_key: str) -> str:
    canonical = json.dumps(manifest_without_sig, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(hmac_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_import_manifest(
    file_path: Path,
    manifest_path: Path,
    hmac_key: str,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    """Verify HMAC signature, SHA-256 integrity, and anti-replay nonce before importing."""
    if not file_path.exists():
        raise ManifestError(f"Import file not found: {file_path.name}")
    if not manifest_path.exists():
        raise ManifestError(f"Missing manifest file for {file_path.name}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ManifestError(f"Invalid manifest JSON for {file_path.name}") from exc

    required = {"file", "source", "sha256", "record_count", "created_at", "nonce", "signature"}
    if not required.issubset(manifest.keys()):
        raise ManifestError(f"Manifest for {file_path.name} missing required fields")

    if manifest["file"] != file_path.name:
        raise ManifestError(f"Manifest filename mismatch: {manifest['file']} != {file_path.name}")

    body = {k: v for k, v in manifest.items() if k != "signature"}
    expected_sig = sign_manifest_dict(body, hmac_key)
    if not hmac.compare_digest(expected_sig, str(manifest["signature"])):
        raise ManifestError(f"Manifest HMAC signature invalid for {file_path.name}")

    actual_sha256 = hashlib.sha256(file_path.read_bytes()).hexdigest()
    if not hmac.compare_digest(actual_sha256, str(manifest["sha256"])):
        raise ManifestError(f"File tampered after signing (SHA-256 mismatch): {file_path.name}")

    nonce = str(manifest["nonce"])
    existing = conn.execute(
        "SELECT id, status FROM processed_manifests WHERE nonce = ?",
        (nonce,),
    ).fetchone()
    if existing is not None:
        raise ManifestError(f"Replayed manifest nonce '{nonce}' for {file_path.name}")

    return manifest


def record_manifest_outcome(
    conn: sqlite3.Connection,
    nonce: str,
    file_name: str,
    source: str,
    file_sha256: str,
    record_count: int,
    status: str,
    reason: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO processed_manifests
            (nonce, file_name, source, file_sha256, record_count, status, reason, processed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (nonce, file_name, source, file_sha256, record_count, status, reason, utc_now_iso()),
    )


# ---------------------------------------------------------------------------
# R15: Verifiable Signed Clearance Slip Token & Short Code
# ---------------------------------------------------------------------------

def derive_short_code(token: str) -> str:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:8].upper()
    return f"DNSC-{digest[:4]}-{digest[4:]}"


def issue_clearance_slip(
    student_id: str,
    overall_status: str,
    deadline_date: str,
    slip_hmac_key: str,
    ttl_seconds: int,
) -> dict[str, Any]:
    token = create_signed_token(
        {
            "typ": "clearance_slip",
            "student_id": student_id,
            "overall_status": overall_status,
            "deadline_date": deadline_date,
        },
        secret_key=slip_hmac_key,
        ttl_seconds=ttl_seconds,
    )
    return {
        "token": token,
        "short_code": derive_short_code(token),
        "student_id": student_id,
        "overall_status": overall_status,
        "deadline_date": deadline_date,
    }


def verify_clearance_slip_token(token: str, slip_hmac_key: str) -> dict[str, Any]:
    payload = verify_signed_token(token, slip_hmac_key)
    if payload.get("typ") != "clearance_slip":
        raise AuthError("Token is not a clearance slip")
    return payload


# ---------------------------------------------------------------------------
# R16: Student ID Masking & M2 Tamper-Evident Hash-Chain Audit Ledger
# ---------------------------------------------------------------------------

def mask_student_id(student_id: str) -> str:
    """Mask middle digits of student ID for public/posted reports (e.g. 2023-59928 -> 2023-***28)."""
    cleaned = (student_id or "").strip()
    if "-" in cleaned and len(cleaned) >= 7:
        prefix, suffix = cleaned.split("-", 1)
        if len(suffix) >= 2:
            return f"{prefix}-{'*' * (len(suffix) - 2)}{suffix[-2:]}"
    if len(cleaned) > 4:
        return f"{cleaned[:2]}{'*' * (len(cleaned) - 4)}{cleaned[-2:]}"
    return "****"


def _compute_audit_hash(
    seq_no: int,
    prev_hash: str,
    actor_username: str,
    actor_role: str,
    actor_office: str,
    action: str,
    target_student_id: str,
    office: str,
    details: str,
    created_at: str,
) -> str:
    material = "|".join(
        [
            str(seq_no),
            prev_hash,
            actor_username,
            actor_role,
            actor_office,
            action,
            target_student_id,
            office,
            details,
            created_at,
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def append_audit_log(
    conn: sqlite3.Connection,
    actor_username: str,
    actor_role: str,
    action: str,
    target_student_id: str = "",
    office: str = "",
    actor_office: str = "",
    details: str = "",
) -> dict[str, Any]:
    """Append an entry to the tamper-evident SHA-256 hash-chained audit ledger."""
    last = conn.execute(
        "SELECT seq_no, entry_hash FROM audit_log ORDER BY seq_no DESC LIMIT 1"
    ).fetchone()
    seq_no = 1 if last is None else int(last["seq_no"]) + 1
    prev_hash = "0" * 64 if last is None else str(last["entry_hash"])
    created_at = utc_now_iso()
    entry_hash = _compute_audit_hash(
        seq_no=seq_no,
        prev_hash=prev_hash,
        actor_username=actor_username,
        actor_role=actor_role,
        actor_office=actor_office,
        action=action,
        target_student_id=target_student_id,
        office=office,
        details=details,
        created_at=created_at,
    )
    conn.execute(
        """
        INSERT INTO audit_log
            (seq_no, actor_username, actor_role, actor_office, action, target_student_id,
             office, details, created_at, prev_hash, entry_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            seq_no,
            actor_username,
            actor_role,
            actor_office,
            action,
            target_student_id,
            office,
            details,
            created_at,
            prev_hash,
            entry_hash,
        ),
    )
    return {"seq_no": seq_no, "prev_hash": prev_hash, "entry_hash": entry_hash, "created_at": created_at}


def verify_audit_chain(conn: sqlite3.Connection) -> dict[str, Any]:
    """Verify integrity of every record in the hash-chained audit ledger."""
    rows = conn.execute("SELECT * FROM audit_log ORDER BY seq_no ASC").fetchall()
    expected_prev = "0" * 64
    for idx, row in enumerate(rows, start=1):
        if int(row["seq_no"]) != idx:
            return {"valid": False, "checked": idx - 1, "error": f"Sequence gap at seq_no {row['seq_no']}"}
        if row["prev_hash"] != expected_prev:
            return {"valid": False, "checked": idx - 1, "error": f"Broken prev_hash link at seq_no {idx}"}
        recomputed = _compute_audit_hash(
            seq_no=int(row["seq_no"]),
            prev_hash=str(row["prev_hash"]),
            actor_username=str(row["actor_username"]),
            actor_role=str(row["actor_role"]),
            actor_office=str(row["actor_office"]),
            action=str(row["action"]),
            target_student_id=str(row["target_student_id"]),
            office=str(row["office"]),
            details=str(row["details"]),
            created_at=str(row["created_at"]),
        )
        if not hmac.compare_digest(recomputed, str(row["entry_hash"])):
            return {"valid": False, "checked": idx - 1, "error": f"Tampered entry_hash at seq_no {idx}"}
        expected_prev = str(row["entry_hash"])
    return {"valid": True, "checked": len(rows), "head_hash": expected_prev}
