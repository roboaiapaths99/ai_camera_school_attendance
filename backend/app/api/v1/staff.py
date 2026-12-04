"""Staff administration and class-scoped teacher attendance."""
from datetime import date
import asyncio
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.production_api import db_session, daily_attendance, save_daily_attendance, DailyAttendanceUpdate
from app.auth import AuthenticatedUser, authenticate, require_administrator
from app.models.models import Class, StaffAccount, StaffClassAssignment
from app.staff_passwords import hash_password
from app.config import read_secret

router = APIRouter(tags=["staff"])


class StaffCreate(BaseModel):
    username: str = Field(min_length=3, max_length=100, pattern=r"^[a-zA-Z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=255)


class StaffUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    password: str | None = Field(default=None, min_length=12, max_length=255)
    is_active: bool | None = None


class Assignments(BaseModel):
    class_ids: list[int]


async def teacher(user: AuthenticatedUser = Depends(authenticate), db: AsyncSession = Depends(db_session)):
    if user.role != "teacher_staff":
        raise HTTPException(status_code=403, detail="Teacher account required")
    try:
        staff_id, version = map(int, user.subject.split("-"))
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid teacher session")
    account = await db.get(StaffAccount, staff_id)
    if not account or not account.is_active or account.credential_version != version:
        raise HTTPException(status_code=401, detail="Teacher session is no longer valid")
    return account


async def assigned(class_id: int, account: StaffAccount, db: AsyncSession):
    if not await db.get(StaffClassAssignment, (account.id, class_id)):
        raise HTTPException(status_code=403, detail="Class is not assigned to this teacher")


@router.get("/staff", dependencies=[Depends(require_administrator)])
async def list_staff(db: AsyncSession = Depends(db_session)):
    rows = (await db.scalars(select(StaffAccount).order_by(StaffAccount.id))).all()
    assignments = (await db.execute(select(StaffClassAssignment.staff_id, StaffClassAssignment.class_id))).all()
    by_staff: dict[int, list[int]] = {}
    for staff_id, class_id in assignments:
        by_staff.setdefault(staff_id, []).append(class_id)
    return [{"id": row.id, "username": row.username, "display_name": row.display_name,
             "is_active": row.is_active, "class_ids": by_staff.get(row.id, [])} for row in rows]


@router.post("/staff", dependencies=[Depends(require_administrator)], status_code=201)
async def create_staff(request: StaffCreate, db: AsyncSession = Depends(db_session)):
    bootstrap_name = read_secret("AUTH_USERNAME")
    if request.username == bootstrap_name:
        raise HTTPException(status_code=409, detail="Username is reserved for the administrator")
    row = StaffAccount(username=request.username, display_name=request.display_name,
                       password_hash=await asyncio.to_thread(hash_password, request.password))
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Username already exists")
    await db.refresh(row)
    return {"id": row.id, "username": row.username}


@router.patch("/staff/{staff_id}", dependencies=[Depends(require_administrator)])
async def update_staff(staff_id: int, request: StaffUpdate, db: AsyncSession = Depends(db_session)):
    row = await db.get(StaffAccount, staff_id)
    if not row:
        raise HTTPException(status_code=404, detail="Staff account not found")
    if request.display_name is not None:
        row.display_name = request.display_name
    if request.password is not None:
        row.password_hash = await asyncio.to_thread(hash_password, request.password)
        row.credential_version += 1
    if request.is_active is not None and row.is_active != request.is_active:
        row.is_active = request.is_active
        row.credential_version += 1
    await db.commit()
    return {"updated": True}


@router.put("/staff/{staff_id}/classes", dependencies=[Depends(require_administrator)])
async def assign_classes(staff_id: int, request: Assignments, db: AsyncSession = Depends(db_session)):
    if not await db.get(StaffAccount, staff_id):
        raise HTTPException(status_code=404, detail="Staff account not found")
    ids = set(request.class_ids)
    existing = set((await db.scalars(select(Class.id).where(Class.id.in_(ids)))).all())
    if existing != ids:
        raise HTTPException(status_code=422, detail="One or more classes do not exist")
    try:
        await db.execute(delete(StaffClassAssignment).where(StaffClassAssignment.staff_id == staff_id))
        db.add_all([StaffClassAssignment(staff_id=staff_id, class_id=class_id) for class_id in ids])
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Conflicting staff class assignment") from exc
    return {"class_ids": sorted(ids)}


@router.get("/teacher/classes")
async def teacher_classes(account: StaffAccount = Depends(teacher), db: AsyncSession = Depends(db_session)):
    rows = (await db.scalars(select(Class).join(StaffClassAssignment, Class.id == StaffClassAssignment.class_id)
                             .where(StaffClassAssignment.staff_id == account.id).order_by(Class.name))).all()
    return {"display_name": account.display_name, "items": [{"id": row.id, "name": row.name, "section": row.section} for row in rows]}


@router.get("/teacher/classes/{class_id}/attendance/{day}")
async def teacher_register(class_id: int, day: date, account: StaffAccount = Depends(teacher), db: AsyncSession = Depends(db_session)):
    await assigned(class_id, account, db)
    return await daily_attendance(class_id, day, db)


@router.put("/teacher/classes/{class_id}/attendance/{day}")
async def teacher_save(class_id: int, day: date, request: DailyAttendanceUpdate,
                       account: StaffAccount = Depends(teacher), db: AsyncSession = Depends(db_session)):
    await assigned(class_id, account, db)
    return await save_daily_attendance(class_id, day, request, AuthenticatedUser(account.username, "teacher"), db)
