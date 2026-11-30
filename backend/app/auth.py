"""Minimal bearer authentication and role-based authorization boundary."""
from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Callable
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


@dataclass(frozen=True)
class AuthenticatedUser:
    subject: str
    role: str


_bearer = HTTPBearer(auto_error=False)


def _secret() -> str:
    path = os.getenv("AUTH_SECRET_FILE")
    if path and os.path.exists(path):
        return open(path, encoding="utf-8").read().strip()
    return os.getenv("AUTH_SECRET", "development-only-change-me")


def issue_token(subject: str, role: str) -> str:
    """Issue a compact HMAC bearer token for trusted bootstrap/admin tooling."""
    payload = f"{subject}:{role}"
    signature = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{signature}"


def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> AuthenticatedUser:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer authentication required")
    parts = credentials.credentials.split(":")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    subject, role, signature = parts
    payload = f"{subject}:{role}"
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


require_authenticated = require_roles("admin", "teacher", "operator", "viewer")
require_administrator = require_roles("admin")
require_teacher = require_roles("admin", "teacher")
