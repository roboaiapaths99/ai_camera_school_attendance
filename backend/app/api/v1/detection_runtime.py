"""Runtime controls and diagnostics for real-time person detection."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.v1.camera_lifecycle import get_camera_manager
from app.detection_engine import RealTimeDetectionWorker, load_detection_model
from app.config import get_settings
from app.database import get_database
from app.face_recognition import (
    EmbeddingCipher,
    FaceRecognitionService,
    InsightFaceEmbeddingModel,
    LocalFaceEmbeddingAdapter,
    LocalFaceModel,
    OpenCVFaceDetector,
    RosterEmbedding,
    YuNetFaceDetector,
)
from app.models.models import Student, StudentFaceEmbedding
from app.tracking import MultiPersonTracker
from app.auth import require_authenticated, require_administrator

router = APIRouter(prefix="/detection-runtime", tags=["detection-runtime"], dependencies=[Depends(require_authenticated)])
_workers: dict[int, RealTimeDetectionWorker] = {}


class DetectionStartRequest(BaseModel):
    model_path: Optional[str] = None
    device: Optional[str] = None
    confidence_threshold: float = Field(0.5, gt=0, le=1)
    batch_size: int = Field(1, ge=1, le=16)
    debug_overlay: bool = False
    iou_threshold: float = Field(0.3, ge=0, le=1)
    max_missed_frames: int = Field(10, ge=1, le=120)


def _validated_model_path(model_path: Optional[str]) -> Optional[str]:
    if not model_path:
        return None
    backend_root = Path(__file__).resolve().parents[3]
    candidate = (backend_root / model_path).resolve() if not Path(model_path).is_absolute() else Path(model_path).resolve()
    if not candidate.is_relative_to(backend_root) or candidate.suffix.lower() not in {".pt", ".onnx"} or not candidate.is_file():
        raise HTTPException(status_code=422, detail="Invalid detection model path")
    return str(candidate)


@router.post("/{camera_id}/start", dependencies=[Depends(require_administrator)])
async def start_detection(camera_id: int, request: DetectionStartRequest):
    manager = await get_camera_manager(camera_id)
    if not manager:
        raise HTTPException(status_code=404, detail="Camera is not connected")
    worker = _workers.get(camera_id)
    if worker and worker._task and not worker._task.done():
        return {"camera_id": camera_id, "status": "already_running"}
    if worker:
        _workers.pop(camera_id, None)

    face_roster: list[RosterEmbedding] = []
    student_names: dict[int, str] = {}
    face_recognizer = None
    face_status = "No enrolled student face templates"
    rows = []
    if get_settings().biometric_attendance_allowed:
        database = get_database()
        async with database.async_session_maker() as session:
            rows = (await session.execute(
                select(StudentFaceEmbedding, Student)
                .join(Student, Student.id == StudentFaceEmbedding.student_id)
                .where(Student.is_active.is_(True), StudentFaceEmbedding.model_name == LocalFaceModel.name)
            )).all()
            selected_model = "local"
            if not rows:
                rows = (await session.execute(
                    select(StudentFaceEmbedding, Student)
                    .join(Student, Student.id == StudentFaceEmbedding.student_id)
                    .where(Student.is_active.is_(True), StudentFaceEmbedding.model_name == InsightFaceEmbeddingModel.name)
                )).all()
                selected_model = "insightface"
    if rows:
        try:
            cipher = EmbeddingCipher()
            for stored, student in rows:
                payload = json.loads(stored.embedding)
                face_roster.append(RosterEmbedding(
                    student.id,
                    cipher.decrypt(payload["ciphertext"], payload["dimensions"]),
                ))
                student_names[student.id] = f"{student.first_name} {student.last_name}"
            detector = YuNetFaceDetector() if selected_model == "local" else OpenCVFaceDetector()
            embedding_model = LocalFaceEmbeddingAdapter() if selected_model == "local" else InsightFaceEmbeddingModel()
            face_recognizer = FaceRecognitionService(
                detector,
                embedding_model,
            )
            face_status = f"Ready with {len(face_roster)} enrolled student(s)"
        except (RuntimeError, ValueError, KeyError, json.JSONDecodeError, InvalidToken) as exc:
            face_roster.clear()
            student_names.clear()
            face_status = f"Unavailable: {exc}"

    try:
        safe_model_path = _validated_model_path(request.model_path)
        worker = RealTimeDetectionWorker(
            manager,
            load_detection_model(safe_model_path, request.device),
            request.confidence_threshold,
            request.batch_size,
            request.debug_overlay,
            MultiPersonTracker(request.iou_threshold, request.max_missed_frames),
            face_recognizer,
            face_roster,
            student_names,
        )
        worker.start()
        _workers[camera_id] = worker
        return {
            "camera_id": camera_id,
            "status": "running",
            "device": worker.model.device,
            "face_recognition": face_status,
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/{camera_id}/stop", dependencies=[Depends(require_administrator)])
async def stop_detection(camera_id: int):
    worker = _workers.pop(camera_id, None)
    if not worker:
        return {"camera_id": camera_id, "status": "stopped"}
    await worker.stop()
    return {"camera_id": camera_id, "status": "stopped"}


@router.get("/{camera_id}/metrics")
async def detection_metrics(camera_id: int):
    worker = _workers.get(camera_id)
    if not worker:
        return {"camera_id": camera_id, "running": False}
    return {
        "camera_id": camera_id,
        "running": worker._task is not None and not worker._task.done(),
        "metrics": worker.metrics.to_dict(),
        "last_error": worker.last_error,
    }


@router.get("/{camera_id}/latest")
async def latest_detection(camera_id: int):
    worker = _workers.get(camera_id)
    if not worker or not worker.latest_result:
        raise HTTPException(status_code=404, detail="No detection result available")
    result = worker.latest_result
    return {
        "camera_id": camera_id,
        "frame_id": result.frame_id,
        "inference_latency_ms": result.inference_latency_ms,
        "processing_device": result.processing_device,
        "people": [vars(detection) for detection in result.detections],
        "recognized_students": worker.latest_recognitions,
        "face_recognition_enabled": worker.face_recognizer is not None,
    }


@router.get("/{camera_id}/preview")
async def detection_preview(camera_id: int):
    worker = _workers.get(camera_id)
    if not worker or not worker.latest_result or worker.latest_result.debug_frame is None:
        raise HTTPException(status_code=404, detail="No annotated detection frame is available")
    return Response(
        content=worker.latest_result.debug_frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{camera_id}/tracks")
async def active_tracks(camera_id: int):
    """Return active and temporarily lost track states for debugging."""
    worker = _workers.get(camera_id)
    if not worker:
        return {"camera_id": camera_id, "running": False, "tracks": []}
    return {
        "camera_id": camera_id,
        "running": worker._task is not None and not worker._task.done(),
        "tracks": [track.to_dict() for track in worker.latest_tracks],
    }


async def stop_all_workers() -> None:
    workers = list(_workers.values())
    _workers.clear()
    await asyncio.gather(*(worker.stop() for worker in workers), return_exceptions=True)
