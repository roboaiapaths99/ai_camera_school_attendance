"""Authentication endpoints for the dashboard."""
from __future__ import annotations

import os
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.auth import issue_token, AuthenticatedUser, authenticate
from app.api.v1.production_api import db_session
from app.models.models import StaffAccount
from app.staff_passwords import verify_password
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
import asyncio
import hmac

router = APIRouter(prefix="/auth", tags=["authentication"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1, max_length=255)


@router.post("/token")
async def login(request: LoginRequest, db: AsyncSession = Depends(db_session)):
    """Issue a token from deployment-provided bootstrap credentials."""
    expected_username = os.getenv("AUTH_USERNAME")
    expected_password = os.getenv("AUTH_PASSWORD")
    if (not expected_username or not expected_password) and os.getenv("ENVIRONMENT", "development") == "development":
        expected_username = "admin"
        expected_password = "admin"
    if expected_username and expected_password and hmac.compare_digest(request.username.encode(), expected_username.encode()) and hmac.compare_digest(request.password.encode(), expected_password.encode()):
        return {"access_token": issue_token(request.username, "admin"), "token_type": "bearer"}
    account = await db.scalar(select(StaffAccount).where(StaffAccount.username == request.username))
    if not account or not account.is_active or not await asyncio.to_thread(verify_password, request.password, account.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"access_token": issue_token(f"{account.id}-{account.credential_version}", "teacher_staff"), "token_type": "bearer"}


@router.get("/me")
async def current_user(user: AuthenticatedUser = Depends(authenticate)):
    return {"subject": user.subject, "role": user.role}
