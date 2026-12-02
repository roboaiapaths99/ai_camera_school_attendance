"""Attendance session, observation, correction, and audit API."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from app.attendance import AttendanceEngine, AttendanceObservation, AttendanceState
from app.auth import require_administrator

router = APIRouter(prefix="/attendance", tags=["attendance"], dependencies=[Depends(require_administrator)])
engine = AttendanceEngine()


class SessionRequest(BaseModel):
    class_id: int
    starts_at: datetime
    ends_at: Optional[datetime] = None
    late_after: Optional[datetime] = None
    camera_ids: set[int] = Field(default_factory=set)


class ObservationRequest(BaseModel):
    camera_id: int
    class_id: int
    track_id: int
    recognized_student_id: Optional[int] = None
    confidence: float = Field(..., ge=0, le=1)
    timestamp: datetime
    frame_id: Optional[int] = None


class CorrectionRequest(BaseModel):
    student_id: int
    state: AttendanceState
    actor: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(..., min_length=1, max_length=512)


@router.post("/sessions")
async def create_session(request: SessionRequest):
    session = engine.create_session(request.class_id, request.starts_at, request.ends_at, request.late_after, request.camera_ids)
    return session.to_dict()


@router.post("/sessions/{session_id}/start")
async def start_session(session_id: str):
    try:
        return engine.start_session(session_id).to_dict()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/sessions/{session_id}/close")
async def close_session(session_id: str):
    try:
        return engine.close_session(session_id).to_dict()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/camera-mappings/{camera_id}/{class_id}")
async def map_camera(camera_id: int, class_id: int):
    engine.map_camera_to_class(camera_id, class_id)
    return {"camera_id": camera_id, "class_id": class_id}


@router.post("/observations")
async def submit_observation(request: ObservationRequest):
    """Enqueue recognition input; persistence runs in the attendance worker."""
    engine.start()
    accepted = await engine.submit(AttendanceObservation(**request.model_dump()))
    if not accepted:
        raise HTTPException(status_code=429, detail="Attendance queue is full")
    return {"accepted": True, "asynchronous": True}


@router.get("/sessions/{session_id}/events")
async def list_events(session_id: str):
    return {"session_id": session_id, "events": [event.to_dict() for event in engine.get_events(session_id)]}


@router.post("/sessions/{session_id}/corrections")
async def manual_correction(session_id: str, request: CorrectionRequest):
    try:
        return engine.correct(session_id, request.student_id, request.state, request.actor, request.reason).to_dict()
    except KeyError:
        raise HTTPException(status_code=404, detail="Attendance event not found")


@router.post("/sessions/{session_id}/overrides")
async def teacher_override(session_id: str, request: CorrectionRequest):
    try:
        return engine.override(session_id, request.student_id, request.state, request.actor, request.reason).to_dict()
    except KeyError:
        raise HTTPException(status_code=404, detail="Attendance event not found")


@router.get("/audit")
async def audit_trail(session_id: Optional[str] = None):
    event_ids = {event.event_id for event in engine.get_events(session_id)} if session_id else None
    entries = [entry.to_dict() for entry in engine.audit if event_ids is None or entry.event_id in event_ids]
    return {"audit": entries}
