"""FastAPI dependencies for DB sessions, bearer token auth, and RBAC enforcement (R12)."""

import sqlite3
from typing import Any, Callable, Generator
from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings
from app.db import get_connection
from app.security import AuthError, verify_signed_token


def get_app_settings() -> Settings:
    return get_settings()


def get_db(settings: Settings = Depends(get_app_settings)) -> Generator[sqlite3.Connection, None, None]:
    conn = get_connection(settings.db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_current_user(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization Bearer token",
        )
    token = authorization.removeprefix("Bearer ").strip()
    try:
        payload = verify_signed_token(token, settings.app_secret_key)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    if payload.get("typ") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token type",
        )
    return payload


def require_roles(*allowed_roles: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    allowed = frozenset(allowed_roles)

    def _checker(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user.get("role") not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.get('role')}' is not authorized for this action",
            )
        return user

    return _checker
