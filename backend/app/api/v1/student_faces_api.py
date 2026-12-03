"""Consent-based student face-template enrollment."""
from __future__ import annotations

import asyncio
import json

import cv2
import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_administrator
from app.config import get_settings
from app.database import get_database
from app.face_recognition import (
    EmbeddingCipher,
    FaceQualityChecker,
    InsightFaceEmbeddingModel,
    OpenCVFaceDetector,
)
from app.models.models import Student, StudentFaceEmbedding


router = APIRouter(tags=["student-faces"], dependencies=[Depends(require_administrator)])
_MAX_PHOTO_BYTES = 5 * 1024 * 1024
_face_detector: OpenCVFaceDetector | None = None
_embedding_model: InsightFaceEmbeddingModel | None = None
_quality_checker = FaceQualityChecker()


async def get_db_session() -> AsyncSession:
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


def _extract_face_embedding(image: np.ndarray) -> tuple[np.ndarray, str]:
    global _face_detector, _embedding_model
    if _face_detector is None:
        _face_detector = OpenCVFaceDetector()

    faces = _face_detector.detect(image)
    if len(faces) != 1:
        raise ValueError("Upload a clear photo containing exactly one front-facing person")

    detected = faces[0]
    box = detected.bounding_box
    crop = image[box.y1:box.y2, box.x1:box.x2]
    quality = _quality_checker.check(crop, detected)
    if not quality.passed:
        raise ValueError(f"Photo quality check failed: {', '.join(quality.reasons)}")

    if _embedding_model is None:
        _embedding_model = InsightFaceEmbeddingModel()
    vectors = _embedding_model.embed([crop])
    if not vectors or not vectors[0].size:
        raise ValueError("No usable face was found in the uploaded photo")
    return vectors[0], _embedding_model.name


@router.post("/students/{student_id}/face")
async def enroll_student_face(
    student_id: int,
    photo: UploadFile = File(...),
    consent_confirmed: bool = Form(False),
    db: AsyncSession = Depends(get_db_session),
):
    """Store only an encrypted face embedding; never persist the uploaded image."""
    if not get_settings().biometric_attendance_allowed:
        raise HTTPException(status_code=403, detail="Biometric enrollment is disabled.")
    if not consent_confirmed:
        raise HTTPException(status_code=400, detail="Confirm that you have permission to enroll this student's face")
    if photo.content_type not in {"image/jpeg", "image/png"}:
        raise HTTPException(status_code=415, detail="Upload a JPEG or PNG photo")

    contents = await photo.read(_MAX_PHOTO_BYTES + 1)
    if len(contents) > _MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Photo must be 5 MB or smaller")
    image = cv2.imdecode(np.frombuffer(contents, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid image")

    student = await db.get(Student, student_id)
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found")

    try:
        embedding, model_name = await asyncio.to_thread(_extract_face_embedding, image)
        encrypted = EmbeddingCipher().encrypt(embedding)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        del image
        del contents

    stored_embedding = json.dumps({
        "dimensions": int(embedding.size),
        "ciphertext": encrypted,
    })
    existing = (await db.execute(
        select(StudentFaceEmbedding).where(StudentFaceEmbedding.student_id == student_id)
    )).scalars().first()
    if existing:
        existing.embedding = stored_embedding
        existing.model_name = model_name
    else:
        db.add(StudentFaceEmbedding(
            student_id=student_id,
            embedding=stored_embedding,
            model_name=model_name,
        ))
    await db.commit()
    return {
        "student_id": student_id,
        "face_enrolled": True,
        "model": model_name,
        "original_photo_stored": False,
    }
