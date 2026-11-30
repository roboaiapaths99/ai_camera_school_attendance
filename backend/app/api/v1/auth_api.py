"""Authentication endpoints for the dashboard."""
from __future__ import annotations

import os
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.auth import issue_token, AuthenticatedUser, authenticate

router = APIRouter(prefix="/auth", tags=["authentication"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1, max_length=255)


@router.post("/token")
async def login(request: LoginRequest):
    """Issue a token from deployment-provided bootstrap credentials."""
    expected_username = os.getenv("AUTH_USERNAME")
    expected_password = os.getenv("AUTH_PASSWORD")
    if (not expected_username or not expected_password) and os.getenv("ENVIRONMENT", "development") == "development":
        expected_username = "admin"
        expected_password = "admin"
    if not expected_username or not expected_password:
        raise HTTPException(status_code=503, detail="Token login is not configured; use an administrator-issued token")
    if request.username != expected_username or request.password != expected_password:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"access_token": issue_token(request.username, "admin"), "token_type": "bearer"}


@router.get("/me")
async def current_user(user: AuthenticatedUser = Depends(authenticate)):
    return {"subject": user.subject, "role": user.role}
