"""Class-scoped camera attendance with durable, idempotent marks."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time

import cv2
import numpy as np
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.camera_lifecycle import get_camera_manager
from app.api.v1.production_api import _audit, _daily_session_id, db_session
from app.config import get_settings
from app.auth import AuthenticatedUser, require_administrator, require_teacher
from app.database import get_database
from app.face_recognition import EmbeddingCipher, LocalFaceModel, get_local_face_model
from app.logging import get_logger
from app.models.models import AttendanceRecord, AttendanceSessionRecord, Class, Enrollment, StaffAccount, StaffClassAssignment, Student, StudentFaceEmbedding

router = APIRouter(prefix="/classes", tags=["automatic-attendance"], dependencies=[Depends(require_teacher)])
logger = get_logger(__name__)
CONFIRMATIONS = 3
MIN_SIMILARITY = 0.50
MIN_MARGIN = 0.08


class AutomaticAttendanceRequest(BaseModel):
    camera_id: int = Field(gt=0)


@dataclass
class AttendanceRun:
    camera_id: int
    roster_size: int
    marked: int = 0
    error: str | None = None
    task: asyncio.Task | None = None
    stop: asyncio.Event = field(default_factory=asyncio.Event)

    def status(self):
        return {"camera_id": self.camera_id, "roster_size": self.roster_size,
                "marked": self.marked, "error": self.error,
                "running": bool(self.task and not self.task.done() and not self.stop.is_set())}


runs: dict[tuple[int, date], AttendanceRun] = {}
start_lock = asyncio.Lock()


def confirmed_candidates(vectors, roster):
    candidates = Counter()
    for vector in vectors:
        scores = sorted((float(np.dot(vector, known)), student_id)
                        for student_id, known in roster.items())
        if not scores:
            break
        score, student_id = scores[-1]
        if score >= MIN_SIMILARITY and (len(scores) == 1 or score - scores[-2][0] >= MIN_MARGIN):
            candidates[student_id] += 1
    return {student_id for student_id, count in candidates.items() if count == 1}


async def _record_marks(class_id, day, matches, templates):
    database = get_database()
    async with database.async_session_maker() as db:
        current = (await db.execute(
            select(StudentFaceEmbedding.student_id, StudentFaceEmbedding.embedding)
            .join(Student, Student.id == StudentFaceEmbedding.student_id)
            .join(Enrollment, Enrollment.student_id == Student.id)
            .where(Enrollment.class_id == class_id, Student.is_active.is_(True),
                   StudentFaceEmbedding.student_id.in_(matches),
                   StudentFaceEmbedding.model_name == LocalFaceModel.name)
        )).all()
        allowed = {student_id for student_id, template in current if template == templates[student_id]}
        if not allowed:
            return 0
        existing = set((await db.scalars(
            select(AttendanceRecord.student_id).join(AttendanceSessionRecord)
            .where(AttendanceRecord.class_id == class_id, AttendanceRecord.student_id.in_(allowed),
                   AttendanceSessionRecord.starts_at >= datetime.combine(day, time.min),
                   AttendanceSessionRecord.starts_at <= datetime.combine(day, time.max))
        )).all())
        pending = allowed - existing
        if not pending:
            return 0
        session_id = _daily_session_id(class_id, day)
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
        await db.execute(insert(AttendanceSessionRecord).values(
            id=session_id, class_id=class_id, starts_at=datetime.combine(day, time.min), status="closed",
        ).on_conflict_do_nothing(index_elements=["id"]))
        statement = insert(AttendanceRecord).values([
            {"session_id": session_id, "class_id": class_id, "student_id": student_id,
             "state": "PRESENT", "source": "camera", "recorded_at": datetime.utcnow()}
            for student_id in sorted(pending)
        ]).on_conflict_do_nothing(index_elements=["session_id", "student_id"])
        result = await db.execute(statement.returning(AttendanceRecord.student_id))
        count = len(result.scalars().all())
        await db.commit()
        return count


async def _scan(run, class_id, day, manager, model, roster, templates):
    evidence: dict[int, int] = {}
    processed = set()
    last_frame_id = None
    try:
        while not run.stop.is_set() and date.today() == day:
            if await get_camera_manager(run.camera_id) is not manager:
                run.error = "The camera was disconnected."
                return
            frame = await manager.get_latest_frame()
            if frame is not None and frame.frame_id != last_frame_id:
                last_frame_id = frame.frame_id
                image = frame.data
                if isinstance(image, bytes):
                    image = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR)
                if isinstance(image, np.ndarray) and image.size:
                    vectors = await asyncio.to_thread(model.embeddings, image)
                    current = confirmed_candidates(vectors, roster) - processed
                    evidence = {student_id: evidence.get(student_id, 0) + 1 for student_id in current}
                    confirmed = {student_id for student_id, count in evidence.items() if count >= CONFIRMATIONS}
                    if confirmed and not run.stop.is_set():
                        run.marked += await _record_marks(class_id, day, confirmed, templates)
                        processed.update(confirmed)
            try:
                await asyncio.wait_for(run.stop.wait(), timeout=0.4)
            except asyncio.TimeoutError:
                pass
    except Exception:
        run.error = "Camera attendance stopped after a processing error."
        logger.exception("Automatic attendance failed for class %s", class_id)


async def _ensure_class_access(db: AsyncSession, user: AuthenticatedUser, class_id: int) -> None:
    if user.role in {"admin", "teacher"}:
        return
    try:
        staff_id_str, version_str = user.subject.split("-", 1)
        staff_id, version = int(staff_id_str), int(version_str)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid staff token") from exc
    account = await db.get(StaffAccount, staff_id)
    if not account or not account.is_active or account.credential_version != version:
        raise HTTPException(status_code=401, detail="Staff credentials have been revoked")
    assignment = (await db.execute(
        select(StaffClassAssignment).where(
            StaffClassAssignment.staff_id == staff_id,
            StaffClassAssignment.class_id == class_id,
        )
    )).scalar_one_or_none()
    if not assignment:
        raise HTTPException(status_code=403, detail="Not assigned to this class")


@router.get("/{class_id}/attendance/{day}/automatic")
async def automatic_status(
    class_id: int,
    day: date,
    user: AuthenticatedUser = Depends(require_teacher),
    db: AsyncSession = Depends(db_session),
):
    await _ensure_class_access(db, user, class_id)
    run = runs.get((class_id, day))
    if run:
        return run.status()
    return {"running": False, "marked": 0, "enabled": get_settings().biometric_attendance_allowed}


@router.post("/{class_id}/attendance/{day}/automatic")
async def start_automatic_attendance(
    class_id: int,
    day: date,
    request: AutomaticAttendanceRequest,
    user: AuthenticatedUser = Depends(require_teacher),
    db: AsyncSession = Depends(db_session),
):
    await _ensure_class_access(db, user, class_id)
    if not get_settings().biometric_attendance_allowed:
        raise HTTPException(status_code=403, detail="Biometric attendance is disabled. Use the manual register.")
    if day != date.today():
        raise HTTPException(status_code=422, detail="Camera attendance can run for today only.")
    async with start_lock:
        for key, run in list(runs.items()):
            if not run.status()["running"]:
                del runs[key]
            elif key == (class_id, day) or run.camera_id == request.camera_id:
                raise HTTPException(status_code=409, detail="This class or camera already has an active attendance run.")
        manager = await get_camera_manager(request.camera_id)
        if not manager:
            raise HTTPException(status_code=409, detail="Connect the camera on Live Cameras before starting.")
        database = get_database()
        async with database.async_session_maker() as session:
            templates = dict((await session.execute(
                select(StudentFaceEmbedding.student_id, StudentFaceEmbedding.embedding)
                .join(Student, Student.id == StudentFaceEmbedding.student_id)
                .join(Enrollment, Enrollment.student_id == Student.id)
                .where(Enrollment.class_id == class_id, Student.is_active.is_(True),
                       StudentFaceEmbedding.model_name == LocalFaceModel.name)
            )).all())
        if not templates:
            raise HTTPException(status_code=422, detail="Enroll at least one student with a face template in this class.")
        try:
            model = await asyncio.to_thread(get_local_face_model)
            cipher = EmbeddingCipher()
            roster = {}
            for student_id, encrypted in templates.items():
                item = json.loads(encrypted)
                vector = cipher.decrypt(item["ciphertext"], item["dimensions"])
                if vector.shape != (128,) or not np.isfinite(vector).all():
                    raise ValueError("Invalid face template")
                roster[student_id] = vector
        except (RuntimeError, ValueError, KeyError, InvalidToken) as exc:
            logger.exception("Failed to open face templates for class %s: %s", class_id, exc)
            raise HTTPException(status_code=503, detail="Face templates could not be opened. Check the models and encryption key.") from exc
        run = AttendanceRun(request.camera_id, len(roster))
        run.task = asyncio.create_task(_scan(run, class_id, day, manager, model, roster, templates))
        runs[(class_id, day)] = run
        return run.status()


@router.delete("/{class_id}/attendance/{day}/automatic")
async def stop_automatic_attendance(
    class_id: int,
    day: date,
    user: AuthenticatedUser = Depends(require_teacher),
    db: AsyncSession = Depends(db_session),
):
    await _ensure_class_access(db, user, class_id)
    async with start_lock:
        run = runs.get((class_id, day))
        if not run:
            return {"running": False, "marked": 0}
        run.stop.set()
        if run.task:
            await run.task
        return run.status()


@router.delete("/{class_id}/attendance/{day}")
async def clear_daily_marks(
    class_id: int, day: date, user: AuthenticatedUser = Depends(require_administrator),
    db: AsyncSession = Depends(db_session),
):
    async with start_lock:
        if not await db.get(Class, class_id):
            raise HTTPException(status_code=404, detail="Class not found.")
        key = (class_id, day)
        run = runs.get(key)
        if run and run.status()["running"]:
            raise HTTPException(status_code=409, detail="Stop camera attendance for this class before clearing marks.")
        sessions = select(AttendanceSessionRecord.id).where(
            AttendanceSessionRecord.class_id == class_id,
            AttendanceSessionRecord.starts_at >= datetime.combine(day, time.min),
            AttendanceSessionRecord.starts_at <= datetime.combine(day, time.max),
        )
        session_ids = (await db.scalars(sessions)).all()
        result = await db.execute(delete(AttendanceRecord).where(
            AttendanceRecord.class_id == class_id, AttendanceRecord.session_id.in_(session_ids),
        ).returning(
            AttendanceRecord.id, AttendanceRecord.session_id, AttendanceRecord.student_id, AttendanceRecord.state,
            AttendanceRecord.source, AttendanceRecord.recorded_at, AttendanceRecord.corrected_by,
        ))
        removed = [
            {**dict(row), "recorded_at": row["recorded_at"].isoformat()}
            for row in result.mappings()
        ]
        if removed:
            await _audit(db, user, "clear_marks", "attendance", f"{class_id}/{day}",
                         {"class_id": class_id, "date": day.isoformat(), "marks": removed})
        await db.commit()
        runs.pop(key, None)
        return {"cleared": len(removed)}


async def stop_all_runs():
    for run in runs.values():
        run.stop.set()
    await asyncio.gather(*(run.task for run in runs.values() if run.task is not None), return_exceptions=True)
    runs.clear()
