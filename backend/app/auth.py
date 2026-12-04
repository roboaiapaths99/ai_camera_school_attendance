"""Minimal bearer authentication and role-based authorization boundary."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from time import time
from dataclasses import dataclass
from typing import Callable
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import read_secret


@dataclass(frozen=True)
class AuthenticatedUser:
    subject: str
    role: str


_bearer = HTTPBearer(auto_error=False)
_development_secret = secrets.token_hex(32)


def _secret() -> str:
    secret = read_secret("AUTH_SECRET")
    if secret:
        return secret
    if os.getenv("ENVIRONMENT", "development") == "production":
        raise RuntimeError("AUTH_SECRET or AUTH_SECRET_FILE must be configured in production")
    return _development_secret


def issue_token(subject: str, role: str) -> str:
    """Issue a compact HMAC bearer token for trusted bootstrap/admin tooling."""
    if ":" in subject or ":" in role:
        raise ValueError("Token subject and role must not contain ':'")
    expires_at = int(time()) + 8 * 60 * 60
    payload = f"{subject}:{role}:{expires_at}"
    signature = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{signature}"


def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> AuthenticatedUser:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer authentication required")
    parts = credentials.credentials.split(":")
    if len(parts) != 4:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    subject, role, expires_at, signature = parts
    if not expires_at.isascii() or not expires_at.isdecimal() or len(expires_at) > 12 or int(expires_at) <= time():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Expired or invalid bearer token")
    payload = f"{subject}:{role}:{expires_at}"
    expected = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    return AuthenticatedUser(subject, role)


def require_roles(*roles: str) -> Callable:
    def dependency(user: AuthenticatedUser = Depends(authenticate)) -> AuthenticatedUser:
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return user
    return dependency


require_authenticated = require_roles("admin", "teacher", "teacher_staff", "operator", "viewer")
require_administrator = require_roles("admin")
require_teacher = require_roles("admin", "teacher", "teacher_staff")
