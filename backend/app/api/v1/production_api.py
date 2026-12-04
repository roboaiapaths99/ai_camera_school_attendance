"""Authenticated, paginated production resource APIs."""
from __future__ import annotations

import asyncio
import json
import os
from datetime import date, datetime, time
from io import BytesIO
from typing import Any, Literal, Optional
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthenticatedUser, require_administrator, require_authenticated, require_teacher
from app.api.v1.detection_runtime import _workers as detection_workers
from app.config import get_settings
from app.database import get_database
from app.face_recognition import EmbeddingCipher, LocalFaceModel, get_local_face_model
from app.models.models import (
    AttendanceAuditRecord, AttendanceEventRecord, AttendanceSessionRecord, AttendanceRecord,
    AuditLog, Camera, CameraHealthEvent, CameraStream, Class, Classroom, Student, StudentPhoto,
    StudentFaceEmbedding, Enrollment, RecognitionEvent,
    School, Campus, Building,
)
from app.redis_client import get_redis
from app.models.schemas import public_stream_url

router = APIRouter(tags=["production-api"])


async def db_session() -> AsyncSession:
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


class StudentCreate(BaseModel):
    student_number: str = Field(..., min_length=1, max_length=100)
    first_name: str = Field(..., min_length=1, max_length=120)
    last_name: str = Field(..., min_length=1, max_length=120)


class ClassCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    section: Optional[str] = Field(None, max_length=100)


class ClassroomCreate(BaseModel):
    building_id: int
    name: str = Field(..., min_length=1, max_length=100)
    capacity: Optional[int] = Field(None, gt=0, le=500)


class StreamCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    stream_url: str = Field(..., min_length=1, max_length=1024)
    is_main: bool = False


class StudentUpdate(BaseModel):
    first_name: Optional[str] = Field(None, min_length=1, max_length=120)
    last_name: Optional[str] = Field(None, min_length=1, max_length=120)
    is_active: Optional[bool] = None


class EnrollmentCreate(BaseModel):
    student_id: int
    class_id: int


class DailyAttendanceUpdate(BaseModel):
    marks: dict[int, Literal["PRESENT", "ABSENT", "LATE"]]


class StudentTransfer(BaseModel):
    from_class_id: int
    to_class_id: int


PHOTO_LIMIT = 16 * 1024 * 1024
MAX_DECODED_PHOTO_PIXELS = 48_000_000
photo_resize_slots = asyncio.Semaphore(1)


def _resize_student_photo(data: bytes) -> bytes:
    with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
        if image.format == "JPEG":
            image.draft("RGB", (1024, 1024))
        if image.width * image.height > MAX_DECODED_PHOTO_PIXELS:
            raise ValueError("This image resolution is too large. Reload the dashboard to resize the photo before uploading.")
        image.thumbnail((512, 512), Image.Resampling.LANCZOS)
        portrait = ImageOps.exif_transpose(image)
        output = BytesIO()
        portrait.convert("RGB").save(output, "JPEG", quality=85, optimize=True)
        return output.getvalue()


async def _read_student_photo(photo: UploadFile) -> bytes:
    data = await photo.read(PHOTO_LIMIT + 1)
    if len(data) > PHOTO_LIMIT:
        raise HTTPException(status_code=413, detail="Student photo must be 16 MB or smaller.")
    try:
        async with photo_resize_slots:
            return await asyncio.to_thread(_resize_student_photo, data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Image.DecompressionBombError as exc:
        raise HTTPException(status_code=422, detail="This image resolution is too large. Reload the dashboard to resize the photo before uploading.") from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail="Upload a valid JPG, PNG, or WebP photo.") from exc


async def _prepare_face_template(photo: bytes, consent: bool) -> str | None:
    if not consent:
        return None
    if not get_settings().biometric_attendance_allowed:
        raise HTTPException(status_code=403, detail="Biometric enrollment is disabled. Add the student without a face photo.")
    import cv2
    import numpy as np

    def extract():
        image = cv2.imdecode(np.frombuffer(photo, dtype=np.uint8), cv2.IMREAD_COLOR)
        vector, = get_local_face_model().embeddings(image, enrollment=True)
        return json.dumps({"dimensions": int(vector.size), "ciphertext": EmbeddingCipher().encrypt(vector)})

    try:
        return await asyncio.to_thread(extract)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RuntimeError, cv2.error) as exc:
        raise HTTPException(status_code=503, detail="Face enrollment is unavailable. Check the backend face model and key.") from exc


async def _audit(db: AsyncSession, user: AuthenticatedUser, action: str, resource: str, resource_id: Any, details: dict) -> None:
    db.add(AuditLog(actor_id=user.subject, action=action, resource_type=resource, resource_id=str(resource_id), details=json.dumps(details)))


async def _page(db: AsyncSession, model: Any, skip: int, limit: int) -> dict:
    total = int((await db.execute(select(func.count()).select_from(model))).scalar_one())
    rows = (await db.execute(select(model).order_by(model.id).offset(skip).limit(limit))).scalars().all()
    return {"total": total, "skip": skip, "limit": limit, "items": [_clean(row) for row in rows]}


def _clean(row: Any) -> dict:
    result = {key: value for key, value in row.__dict__.items() if not key.startswith("_") and key not in {"embedding", "password", "password_hash"}}
    if "stream_url" in result:
        result["stream_url"] = public_stream_url(result["stream_url"])
    return result


@router.get("/students", dependencies=[Depends(require_authenticated)])
async def list_students(
    skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
    include_photo: bool = False, active_only: bool = False, db: AsyncSession = Depends(db_session),
):
    if active_only:
        where = Student.is_active.is_(True)
        students = (await db.scalars(select(Student).where(where).order_by(Student.id).offset(skip).limit(limit))).all()
        total = await db.scalar(select(func.count()).select_from(Student).where(where))
        result = {"items": [_clean(student) for student in students], "total": total, "skip": skip, "limit": limit}
    else:
        result = await _page(db, Student, skip, limit)
    items = result["items"]
    if include_photo and items:
        photo_ids = set((await db.scalars(
            select(StudentPhoto.student_id).where(StudentPhoto.student_id.in_([row["id"] for row in items]))
        )).all())
        face_ids = set((await db.scalars(
            select(StudentFaceEmbedding.student_id).where(
                StudentFaceEmbedding.student_id.in_([row["id"] for row in items]),
                StudentFaceEmbedding.model_name == LocalFaceModel.name,
            )
        )).all())
        for student in items:
            student["has_photo"] = student["id"] in photo_ids
            student["face_enrolled"] = student["id"] in face_ids
    return result


@router.post("/students", dependencies=[Depends(require_administrator)])
async def create_student(request: StudentCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    return await _create_student(request, user, db)


async def _create_student(
    request: StudentCreate, user: AuthenticatedUser, db: AsyncSession,
    photo: bytes | None = None, template: str | None = None,
):
    student = Student(**request.model_dump())
    db.add(student)
    await _audit(db, user, "create", "student", request.student_number, request.model_dump())
    try:
        if photo is not None:
            await db.flush()
            db.add(StudentPhoto(student_id=student.id, image=photo))
            if template is not None:
                db.add(StudentFaceEmbedding(student_id=student.id, embedding=template, model_name=LocalFaceModel.name))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        existing = await db.scalar(select(Student.is_active).where(Student.student_number == request.student_number))
        detail = ("That ID belongs to a deleted student. Open Deleted students and choose Restore."
                  if existing is False else "That student ID already exists.")
        raise HTTPException(status_code=409, detail=detail) from exc
    await db.refresh(student)
    return _clean(student)


@router.post("/students/profile", status_code=201)
async def create_student_profile(
    student_number: str = Form(..., min_length=1, max_length=100),
    first_name: str = Form(..., min_length=1, max_length=120),
    last_name: str = Form(..., min_length=1, max_length=120),
    photo: UploadFile = File(...),
    consent_confirmed: bool = Form(False),
    user: AuthenticatedUser = Depends(require_administrator),
    db: AsyncSession = Depends(db_session),
):
    request = StudentCreate(student_number=student_number, first_name=first_name, last_name=last_name)
    portrait = await _read_student_photo(photo)
    template = await _prepare_face_template(portrait, consent_confirmed)
    return await _create_student(request, user, db, portrait, template)


@router.get("/students/{student_id}/photo", dependencies=[Depends(require_teacher)])
async def get_student_photo(student_id: int, db: AsyncSession = Depends(db_session)):
    photo = await db.get(StudentPhoto, student_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Student photo not found.")
    return Response(photo.image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.put("/students/{student_id}/profile")
async def update_student_profile(
    student_id: int,
    first_name: str = Form(..., min_length=1, max_length=120),
    last_name: str = Form(..., min_length=1, max_length=120),
    photo: UploadFile = File(...),
    consent_confirmed: bool = Form(False),
    restore_deleted: bool = Form(False),
    user: AuthenticatedUser = Depends(require_administrator),
    db: AsyncSession = Depends(db_session),
):
    student = await db.get(Student, student_id)
    if student is None or (not student.is_active and not restore_deleted):
        raise HTTPException(status_code=404, detail="Student not found")
    if restore_deleted and student.is_active:
        raise HTTPException(status_code=409, detail="This student is already active. Reload the directory.")
    if restore_deleted and not consent_confirmed:
        raise HTTPException(status_code=422, detail="Confirm permission to enroll the student's face before restoring.")
    portrait = await _read_student_photo(photo)
    template = await _prepare_face_template(portrait, consent_confirmed)
    if restore_deleted:
        student.is_active = True
        db.add(student)
    student.first_name = first_name
    student.last_name = last_name
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
    statement = insert(StudentPhoto).values(student_id=student_id, image=portrait)
    await db.execute(statement.on_conflict_do_update(
        index_elements=["student_id"], set_={"image": statement.excluded.image},
    ))
    if template is not None:
        existing = await db.scalar(
            select(StudentFaceEmbedding).where(
                StudentFaceEmbedding.student_id == student_id,
                StudentFaceEmbedding.model_name == LocalFaceModel.name,
            )
        )
        if existing:
            existing.embedding = template
            existing.model_name = LocalFaceModel.name
        else:
            db.add(StudentFaceEmbedding(student_id=student_id, embedding=template, model_name=LocalFaceModel.name))
    else:
        await db.execute(delete(StudentFaceEmbedding).where(StudentFaceEmbedding.student_id == student_id))
    await _audit(db, user, "restore" if restore_deleted else "update", "student", student_id,
                 {"first_name": first_name, "last_name": last_name, "photo": True})
    await db.commit()
    await db.refresh(student)
    return _clean(student)


@router.get("/students/{student_id}", dependencies=[Depends(require_authenticated)])
async def get_student(student_id: int, db: AsyncSession = Depends(db_session)):
    student = (await db.execute(select(Student).where(Student.id == student_id))).scalar_one_or_none()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    return _clean(student)


@router.patch("/students/{student_id}", dependencies=[Depends(require_administrator)])
async def update_student(student_id: int, request: StudentUpdate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    student = (await db.execute(select(Student).where(Student.id == student_id))).scalar_one_or_none()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    changes = request.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(student, key, value)
    if changes.get("is_active") is False:
        await db.execute(delete(Enrollment).where(Enrollment.student_id == student_id))
        await db.execute(delete(StudentPhoto).where(StudentPhoto.student_id == student_id))
        await db.execute(delete(StudentFaceEmbedding).where(StudentFaceEmbedding.student_id == student_id))
    await _audit(db, user, "update", "student", student_id, changes)
    await db.commit()
    await db.refresh(student)
    return _clean(student)


@router.get("/students/{student_id}/enrollments", dependencies=[Depends(require_authenticated)])
async def student_enrollments(student_id: int, db: AsyncSession = Depends(db_session)):
    rows = (await db.execute(select(Enrollment).where(Enrollment.student_id == student_id))).scalars().all()
    return {"student_id": student_id, "items": [_clean(row) for row in rows]}


@router.post("/students/{student_id}/transfer")
async def transfer_student(
    student_id: int, request: StudentTransfer,
    user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session),
):
    if request.from_class_id == request.to_class_id:
        raise HTTPException(status_code=422, detail="Select a different destination class.")
    student = await db.get(Student, student_id)
    if not student or not student.is_active or not await db.get(Class, request.to_class_id):
        raise HTTPException(status_code=404, detail="Student or destination class not found.")
    membership = await db.scalar(select(Enrollment).where(
        Enrollment.student_id == student_id, Enrollment.class_id == request.from_class_id,
    ))
    if membership is None:
        raise HTTPException(status_code=404, detail="The student is no longer enrolled in the source class.")
    destination = await db.scalar(select(Enrollment).where(
        Enrollment.student_id == student_id, Enrollment.class_id == request.to_class_id,
    ))
    if destination:
        await db.delete(membership)
    else:
        membership.class_id = request.to_class_id
    await _audit(db, user, "transfer", "student", student_id, request.model_dump())
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="The roster changed. Reload and try again.") from exc
    return {"student_id": student_id, "class_id": request.to_class_id}


@router.delete("/students/{student_id}", status_code=204)
async def delete_student(
    student_id: int, user: AuthenticatedUser = Depends(require_administrator),
    db: AsyncSession = Depends(db_session),
):
    student = await db.get(Student, student_id)
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found.")
    if student.is_active:
        student.is_active = False
        for model in (Enrollment, StudentPhoto, StudentFaceEmbedding):
            await db.execute(delete(model).where(model.student_id == student_id))
        await _audit(db, user, "delete", "student", student_id, {"attendance_history_retained": True})
        await db.commit()


@router.delete("/students/{student_id}/permanent", status_code=204)
async def permanently_delete_student(
    student_id: int, user: AuthenticatedUser = Depends(require_administrator),
    db: AsyncSession = Depends(db_session),
):
    student = await db.get(Student, student_id)
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found.")
    if student.is_active:
        raise HTTPException(status_code=409, detail="Delete the student first before permanently removing the record.")

    event_ids = (await db.scalars(
        select(AttendanceEventRecord.id).where(AttendanceEventRecord.student_id == student_id)
    )).all()
    if event_ids:
        await db.execute(delete(AttendanceAuditRecord).where(AttendanceAuditRecord.event_id.in_(event_ids)))
    for model in (
        AttendanceEventRecord, AttendanceRecord, RecognitionEvent, Enrollment,
        StudentPhoto, StudentFaceEmbedding,
    ):
        await db.execute(delete(model).where(model.student_id == student_id))
    await db.delete(student)
    await _audit(db, user, "permanent_delete", "student", student_id, {"attendance_history_deleted": True})
    await db.commit()


@router.post("/enrollments", dependencies=[Depends(require_administrator)])
async def enroll_student(request: EnrollmentCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    student = await db.get(Student, request.student_id)
    if not student or not student.is_active or not await db.get(Class, request.class_id):
        raise HTTPException(status_code=404, detail="Student or class not found.")
    row = Enrollment(**request.model_dump())
    db.add(row)
    await _audit(db, user, "create", "enrollment", f"{request.student_id}:{request.class_id}", request.model_dump())
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This student is already enrolled in that class.") from exc
    await db.refresh(row)
    return _clean(row)


@router.get("/enrollments", dependencies=[Depends(require_authenticated)])
async def list_enrollments(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    return await _page(db, Enrollment, skip, limit)


@router.get("/classes", dependencies=[Depends(require_authenticated)])
async def list_classes(
    skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
    include_roster_count: bool = False, db: AsyncSession = Depends(db_session),
):
    result = await _page(db, Class, skip, limit)
    items = result["items"]
    if include_roster_count and items:
        counts = dict((await db.execute(
            select(Enrollment.class_id, func.count(Enrollment.student_id))
            .join(Student, Student.id == Enrollment.student_id)
            .where(Enrollment.class_id.in_([group["id"] for group in items]), Student.is_active.is_(True))
            .group_by(Enrollment.class_id)
        )).all())
        for group in items:
            group["active_student_count"] = counts.get(group["id"], 0)
    return result


@router.post("/classes", dependencies=[Depends(require_administrator)])
async def create_class(request: ClassCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    row = Class(**request.model_dump())
    db.add(row)
    await _audit(db, user, "create", "class", request.name, request.model_dump())
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Class already exists") from exc
    await db.refresh(row)
    return _clean(row)


@router.get("/classes/{class_id}", dependencies=[Depends(require_authenticated)])
async def get_class(class_id: int, db: AsyncSession = Depends(db_session)):
    row = (await db.execute(select(Class).where(Class.id == class_id))).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Class not found")
    return _clean(row)


@router.get("/classes/{class_id}/roster", dependencies=[Depends(require_authenticated)])
async def class_roster(class_id: int, db: AsyncSession = Depends(db_session)):
    rows = (await db.execute(select(Student).join(Enrollment, Enrollment.student_id == Student.id).where(
        Enrollment.class_id == class_id, Student.is_active.is_(True),
    ))).scalars().all()
    student_ids = [row.id for row in rows]
    enrolled_ids = set(
        (await db.scalars(select(StudentFaceEmbedding.student_id).where(StudentFaceEmbedding.student_id.in_(student_ids)))).all()
    ) if student_ids else set()
    return {"class_id": class_id, "items": [{**_clean(row), "face_enrolled": row.id in enrolled_ids} for row in rows]}


@router.get("/classrooms", dependencies=[Depends(require_authenticated)])
async def list_classrooms(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    return await _page(db, Classroom, skip, limit)


@router.post("/classrooms", dependencies=[Depends(require_administrator)])
async def create_classroom(request: ClassroomCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    if not await db.get(Building, request.building_id):
        raise HTTPException(status_code=404, detail="Building not found")
    row = Classroom(**request.model_dump())
    db.add(row)
    await _audit(db, user, "create", "classroom", request.name, request.model_dump())
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Classroom already exists in this building") from exc
    await db.refresh(row)
    return _clean(row)


@router.get("/cameras/{camera_id}/streams", dependencies=[Depends(require_authenticated)])
async def list_camera_streams(camera_id: int, db: AsyncSession = Depends(db_session)):
    rows = (await db.execute(select(CameraStream).where(CameraStream.camera_id == camera_id))).scalars().all()
    return {"camera_id": camera_id, "items": [_clean(row) for row in rows]}


@router.post("/cameras/{camera_id}/streams", dependencies=[Depends(require_administrator)])
async def create_camera_stream(camera_id: int, request: StreamCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    if not (await db.execute(select(Camera).where(Camera.id == camera_id))).scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Camera not found")
    row = CameraStream(camera_id=camera_id, **request.model_dump())
    db.add(row)
    await _audit(db, user, "create", "camera_stream", camera_id, {"name": request.name})
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Camera stream already exists") from exc
    await db.refresh(row)
    return _clean(row)


def _daily_session_id(class_id: int, day: date) -> str:
    return str(uuid5(NAMESPACE_URL, f"classroom-signal/manual-attendance/{class_id}/{day}"))


@router.get("/classes/{class_id}/attendance/{day}", dependencies=[Depends(require_teacher)])
async def daily_attendance(class_id: int, day: date, db: AsyncSession = Depends(db_session)):
    if not await db.get(Class, class_id):
        raise HTTPException(status_code=404, detail="Class not found.")
    roster = set((await db.scalars(
        select(Enrollment.student_id).join(Student).where(
            Enrollment.class_id == class_id, Student.is_active.is_(True),
        )
    )).all())
    start = datetime.combine(day, time.min)
    records = (await db.execute(
        select(AttendanceRecord).join(AttendanceSessionRecord)
        .where(
            AttendanceRecord.class_id == class_id,
            AttendanceSessionRecord.starts_at >= start,
            AttendanceSessionRecord.starts_at <= datetime.combine(day, time.max),
            AttendanceRecord.state.in_(("PRESENT", "ABSENT", "LATE")),
        )
        .order_by(
            (AttendanceRecord.session_id == _daily_session_id(class_id, day)).desc(),
            AttendanceRecord.recorded_at.desc(),
            AttendanceRecord.id.desc(),
        )
    )).scalars().all()
    marks = {}
    for record in records:
        marks.setdefault(record.student_id, record.state)
    student_ids = roster | marks.keys()
    students = (await db.scalars(
        select(Student).where(Student.id.in_(student_ids)).order_by(Student.last_name, Student.first_name, Student.id)
    )).all()
    return {"students": [
        {"id": student.id, "student_number": student.student_number,
         "name": f"{student.first_name} {student.last_name}", "mark": marks.get(student.id),
         "can_mark": student.id in roster}
        for student in students
    ]}


@router.put("/classes/{class_id}/attendance/{day}")
async def save_daily_attendance(
    class_id: int, day: date, request: DailyAttendanceUpdate,
    user: AuthenticatedUser = Depends(require_teacher), db: AsyncSession = Depends(db_session),
):
    if not await db.get(Class, class_id):
        raise HTTPException(status_code=404, detail="Class not found.")
    if not request.marks:
        return {"saved": 0}
    enrolled = set((await db.execute(
        select(Enrollment.student_id).join(Student).where(
            Enrollment.class_id == class_id, Enrollment.student_id.in_(request.marks),
            Student.is_active.is_(True),
        )
    )).scalars())
    if enrolled != request.marks.keys():
        raise HTTPException(status_code=422, detail="Each student must be enrolled in this class.")

    session_id = _daily_session_id(class_id, day)
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
    await db.execute(insert(AttendanceSessionRecord).values(
        id=session_id, class_id=class_id, starts_at=datetime.combine(day, time.min), status="closed",
    ).on_conflict_do_nothing(index_elements=["id"]))
    now = datetime.utcnow()
    marks = insert(AttendanceRecord)
    await db.execute(marks.on_conflict_do_update(
        index_elements=["session_id", "student_id"],
        set_={field: getattr(marks.excluded, field) for field in ("state", "recorded_at", "source", "corrected_by")},
    ), [
        {"session_id": session_id, "class_id": class_id, "student_id": student_id, "state": state,
         "recorded_at": now, "source": "manual", "corrected_by": user.subject}
        for student_id, state in sorted(request.marks.items())
    ])
    await _audit(db, user, "mark_attendance", "attendance", f"{class_id}/{day}",
                 {"class_id": class_id, "date": day.isoformat(), "marks": request.marks})
    await db.commit()
    return {"saved": len(request.marks)}


@router.get("/attendance", dependencies=[Depends(require_authenticated)])
async def attendance_report(session_id: Optional[str] = None, class_id: Optional[int] = None, student_id: Optional[int] = None, skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    query = select(AttendanceEventRecord)
    if session_id:
        query = query.where(AttendanceEventRecord.session_id == session_id)
    if class_id:
        query = query.where(AttendanceEventRecord.class_id == class_id)
    if student_id:
        query = query.where(AttendanceEventRecord.student_id == student_id)
    query = query.order_by(AttendanceEventRecord.observed_at.desc())
    rows = (await db.execute(query.offset(skip).limit(limit))).scalars().all()
    return {"skip": skip, "limit": limit, "items": [_clean(row) for row in rows]}


@router.get("/reports/attendance-summary", dependencies=[Depends(require_authenticated)])
async def attendance_summary(class_id: Optional[int] = None, db: AsyncSession = Depends(db_session)):
    query = select(AttendanceRecord)
    if class_id:
        query = query.where(AttendanceRecord.class_id == class_id)
    rows = (await db.execute(query)).scalars().all()
    counts = {"PRESENT": 0, "ABSENT": 0, "LATE": 0, "MANUALLY_CORRECTED": 0}
    for row in rows:
        counts[row.state] = counts.get(row.state, 0) + 1
    return {"total": len(rows), "counts": counts}


@router.get("/metrics/dashboard", dependencies=[Depends(require_authenticated)])
async def dashboard_metrics(db: AsyncSession = Depends(db_session)):
    from app.api.v1.camera_lifecycle import _camera_managers
    from datetime import date
    cameras = (await db.execute(select(Camera))).scalars().all()
    students = (await db.execute(select(Student).where(Student.is_active.is_(True)))).scalars().all()
    classes = (await db.execute(select(Class))).scalars().all()
    today = date.today()
    today_attendance = (await db.execute(select(AttendanceRecord).where(AttendanceRecord.recorded_at >= datetime.combine(today, time.min)))).scalars().all()
    camera_online = len([c for c in cameras if _camera_managers.get(c.id) and _camera_managers[c.id]._camera and _camera_managers[c.id]._camera.connected])
    return {
        "cameras_total": len(cameras),
        "cameras_online": camera_online,
        "students_total": len(students),
        "classes_total": len(classes),
        "attendance_today_total": len(today_attendance),
        "attendance_today_present": len([a for a in today_attendance if a.state == "PRESENT"]),
        "attendance_today_absent": len([a for a in today_attendance if a.state == "ABSENT"]),
        "attendance_today_late": len([a for a in today_attendance if a.state == "LATE"]),
    }


@router.get("/attendance/sessions/active", dependencies=[Depends(require_authenticated)])
async def active_attendance_sessions(db: AsyncSession = Depends(db_session)):
    rows = (await db.execute(select(AttendanceSessionRecord).where(AttendanceSessionRecord.status == "active"))).scalars().all()
    return {"items": [_clean(row) for row in rows]}


@router.get("/camera-health", dependencies=[Depends(require_authenticated)])
async def camera_health(camera_id: Optional[int] = None, skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    query = select(CameraHealthEvent).order_by(CameraHealthEvent.observed_at.desc())
    if camera_id:
        query = query.where(CameraHealthEvent.camera_id == camera_id)
    rows = (await db.execute(query.offset(skip).limit(limit))).scalars().all()
    return {"skip": skip, "limit": limit, "items": [_clean(row) for row in rows]}


@router.get("/system-health", dependencies=[Depends(require_authenticated)])
async def system_health():
    settings = get_settings()

    async def timed_service_check(name: str, check, timeout_seconds: float = 2.0) -> dict:
        started = datetime.utcnow()
        try:
            ok = await asyncio.wait_for(check(), timeout=timeout_seconds)
            status = "healthy" if ok else "unhealthy"
            details = None if ok else f"{name} health check returned false"
        except asyncio.TimeoutError:
            status = "unhealthy"
            details = f"{name} health check timed out after {timeout_seconds:.1f}s"
        except Exception as exc:
            status = "unhealthy"
            details = f"{name} health check failed"
        elapsed_ms = (datetime.utcnow() - started).total_seconds() * 1000.0
        return {
            "status": status,
            "details": details,
            "response_time_ms": round(elapsed_ms, 2),
        }

    async def database_check() -> bool:
        return await get_database().health_check()

    async def redis_check() -> bool:
        return await get_redis().health_check()

    database = await timed_service_check("Database", database_check)
    if settings.redis.mode == "disabled":
        redis = {"status": "disabled", "details": "Local attendance uses in-process camera frames."}
    else:
        redis = await timed_service_check("Redis", redis_check)
        if redis["status"] == "unhealthy" and settings.redis.mode == "optional":
            redis["details"] = "Optional Redis is unavailable. Local attendance remains available."

    active_workers = {
        camera_id: {
            "running": True,
            "device": getattr(worker.model, "device", None),
            "metrics": worker.metrics.to_dict(),
        }
        for camera_id, worker in detection_workers.items()
    }
    processed_frames = sum(
        worker.metrics.frames_processed
        for worker in detection_workers.values()
    )
    if active_workers and processed_frames:
        ai = {
            "status": "healthy",
            "details": f"{len(active_workers)} detection worker(s) running",
            "workers": active_workers,
        }
    elif active_workers:
        ai = {
            "status": "starting",
            "details": "Detection workers are running but have not processed a frame yet",
            "workers": active_workers,
        }
    else:
        ai = {
            "status": "not_configured",
            "details": "No detection workers are running",
            "model_path": os.getenv("PERSON_DETECTION_MODEL", "yolo11n.pt"),
            "device": os.getenv("DETECTION_DEVICE", "cpu"),
        }

    service_statuses = [database["status"]]
    if settings.redis.mode == "required":
        service_statuses.append(redis["status"])
    overall = "healthy" if all(status == "healthy" for status in service_statuses) else "degraded"

    database_backend = "mongodb"

    return {
        "status": overall,
        "timestamp": datetime.utcnow().isoformat(),
        "services": {
            "api": {
                "status": "healthy",
                "details": "Authenticated API request succeeded",
                "response_time_ms": 0.0,
            },
            "database": {
                **database,
                "backend": database_backend,
                "configured_host": settings.database.host,
                "configured_port": settings.database.port,
            },
            "redis": {
                **redis,
                "configured_host": settings.redis.host,
                "configured_port": settings.redis.port,
            },
            "ai": ai,
        },
    }


# SCHOOL HIERARCHY APIs


class SchoolCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    district: Optional[str] = None
    address: Optional[str] = None


class CampusCreate(BaseModel):
    school_id: int
    name: str = Field(..., min_length=1, max_length=255)
    address: Optional[str] = None


class BuildingCreate(BaseModel):
    campus_id: int
    name: str = Field(..., min_length=1, max_length=100)


@router.get("/schools", dependencies=[Depends(require_authenticated)])
async def list_schools(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    rows = (await db.execute(select(School).offset(skip).limit(limit))).scalars().all()
    return {"skip": skip, "limit": limit, "items": [_clean(row) for row in rows]}


@router.post("/schools", dependencies=[Depends(require_administrator)])
async def create_school(req: SchoolCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    school = School(name=req.name, district=req.district, address=req.address)
    db.add(school)
    try:
        await db.flush()
        await _audit(db, user, "CREATE", "School", school.id, {"name": school.name})
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="School already exists") from exc
    return _clean(school)


@router.get("/schools/{school_id}", dependencies=[Depends(require_authenticated)])
async def get_school(school_id: int, db: AsyncSession = Depends(db_session)):
    school = await db.get(School, school_id)
    if not school:
        raise HTTPException(status_code=404, detail="School not found")
    return _clean(school)


@router.get("/campuses", dependencies=[Depends(require_authenticated)])
async def list_campuses(school_id: Optional[int] = None, skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    query = select(Campus)
    if school_id:
        query = query.where(Campus.school_id == school_id)
    rows = (await db.execute(query.offset(skip).limit(limit))).scalars().all()
    return {"skip": skip, "limit": limit, "items": [_clean(row) for row in rows]}


@router.post("/campuses", dependencies=[Depends(require_administrator)])
async def create_campus(req: CampusCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    if not await db.get(School, req.school_id):
        raise HTTPException(status_code=404, detail="School not found")
    campus = Campus(school_id=req.school_id, name=req.name, address=req.address)
    db.add(campus)
    try:
        await db.flush()
        await _audit(db, user, "CREATE", "Campus", campus.id, {"name": campus.name})
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Campus already exists in this school") from exc
    return _clean(campus)


@router.get("/buildings", dependencies=[Depends(require_authenticated)])
async def list_buildings(campus_id: Optional[int] = None, skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(db_session)):
    query = select(Building)
    if campus_id:
        query = query.where(Building.campus_id == campus_id)
    rows = (await db.execute(query.offset(skip).limit(limit))).scalars().all()
    return {"skip": skip, "limit": limit, "items": [_clean(row) for row in rows]}


@router.post("/buildings", dependencies=[Depends(require_administrator)])
async def create_building(req: BuildingCreate, user: AuthenticatedUser = Depends(require_administrator), db: AsyncSession = Depends(db_session)):
    if not await db.get(Campus, req.campus_id):
        raise HTTPException(status_code=404, detail="Campus not found")
    building = Building(campus_id=req.campus_id, name=req.name)
    db.add(building)
    try:
        await db.flush()
        await _audit(db, user, "CREATE", "Building", building.id, {"name": building.name})
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Building already exists in this campus") from exc
    return _clean(building)
