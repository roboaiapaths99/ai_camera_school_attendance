"""Asynchronous attendance business logic and lifecycle state machine."""
from __future__ import annotations

import asyncio
import inspect
import logging
import uuid

logger = logging.getLogger(__name__)
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Awaitable, Callable, Optional


class AttendanceState(str, Enum):
    UNSEEN = "UNSEEN"
    DETECTED = "DETECTED"
    RECOGNITION_PENDING = "RECOGNITION_PENDING"
    RECOGNIZED = "RECOGNIZED"
    CONFIRMED = "CONFIRMED"
    PRESENT = "PRESENT"
    LATE = "LATE"
    MANUALLY_CORRECTED = "MANUALLY_CORRECTED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class AttendanceObservation:
    camera_id: int
    class_id: int
    track_id: int
    recognized_student_id: Optional[int]
    confidence: float
    timestamp: datetime
    frame_id: Optional[int] = None


@dataclass
class AttendanceSession:
    session_id: str
    class_id: int
    starts_at: datetime
    ends_at: Optional[datetime] = None
    late_after: Optional[datetime] = None
    camera_ids: set[int] = field(default_factory=set)
    status: str = "scheduled"

    def to_dict(self) -> dict:
        result = asdict(self)
        result["starts_at"] = self.starts_at.isoformat()
        result["ends_at"] = self.ends_at.isoformat() if self.ends_at else None
        result["late_after"] = self.late_after.isoformat() if self.late_after else None
        result["camera_ids"] = sorted(self.camera_ids)
        return result


@dataclass
class AttendanceEvent:
    event_id: str
    session_id: str
    camera_id: int
    class_id: int
    track_id: int
    student_id: Optional[int]
    state: AttendanceState
    confidence: float
    observed_at: datetime
    confirmed_at: Optional[datetime] = None
    source: str = "camera"
    reason: Optional[str] = None
    version: int = 1

    def to_dict(self) -> dict:
        result = asdict(self)
        result["state"] = self.state.value
        for key in ("observed_at", "confirmed_at"):
            if result[key]:
                result[key] = result[key].isoformat()
        return result


@dataclass
class AttendanceAuditEntry:
    audit_id: str
    event_id: str
    action: str
    actor: str
    timestamp: datetime
    previous_state: Optional[AttendanceState]
    new_state: AttendanceState
    reason: Optional[str] = None

    def to_dict(self) -> dict:
        result = asdict(self)
        result["previous_state"] = self.previous_state.value if self.previous_state else None
        result["new_state"] = self.new_state.value
        result["timestamp"] = self.timestamp.isoformat()
        return result


class AttendanceEngine:
    """Session-aware attendance engine independent of cameras and recognition."""

    def __init__(self, confirmation_frames: int = 3, confirmation_window_seconds: float = 5.0, persist: Optional[Callable[[AttendanceEvent], Awaitable[None]]] = None):
        self.confirmation_frames = max(2, confirmation_frames)
        self.confirmation_window = timedelta(seconds=max(0.1, confirmation_window_seconds))
        self._persist = persist
        self._queue: asyncio.Queue[AttendanceObservation] = asyncio.Queue(maxsize=1000)
        self._worker: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self.sessions: dict[str, AttendanceSession] = {}
        self.camera_classes: dict[int, int] = {}
        self._observations: dict[tuple[str, int], list[AttendanceObservation]] = {}
        self.events: dict[tuple[str, int], AttendanceEvent] = {}
        self.rejected_events: dict[tuple[str, int], AttendanceEvent] = {}
        self.audit: list[AttendanceAuditEntry] = []

    def map_camera_to_class(self, camera_id: int, class_id: int) -> None:
        self.camera_classes[camera_id] = class_id

    def create_session(self, class_id: int, starts_at: datetime, ends_at: Optional[datetime] = None, late_after: Optional[datetime] = None, camera_ids: Optional[set[int]] = None) -> AttendanceSession:
        session = AttendanceSession(str(uuid.uuid4()), class_id, starts_at, ends_at, late_after, set(camera_ids or ()), "scheduled")
        self.sessions[session.session_id] = session
        return session

    def start_session(self, session_id: str) -> AttendanceSession:
        session = self._get_session(session_id)
        session.status = "active"
        return session

    def close_session(self, session_id: str) -> AttendanceSession:
        session = self._get_session(session_id)
        session.status = "closed"
        session.ends_at = session.ends_at or datetime.now(timezone.utc)
        return session

    def start(self) -> None:
        if not self._worker or self._worker.done():
            self._stop.clear()
            self._worker = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop.set()
        if self._worker and not self._worker.done():
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass

    async def submit(self, observation: AttendanceObservation) -> bool:
        """Enqueue input without performing database work in the video path."""
        if self._queue.full():
            return False
        await self._queue.put(observation)
        return True

    async def process_now(self, observation: AttendanceObservation) -> Optional[AttendanceEvent]:
        return await self._process(observation)

    async def _run(self) -> None:
        while not self._stop.is_set():
            observation = await self._queue.get()
            try:
                await self._process(observation)
            except Exception as exc:
                logger.warning("Attendance worker failed to process observation: %s", exc)
            finally:
                self._queue.task_done()

    async def _process(self, observation: AttendanceObservation) -> Optional[AttendanceEvent]:
        session = self._session_for(observation)
        if not session or session.status not in {"active", "scheduled"}:
            return None
        if observation.camera_id not in session.camera_ids and session.camera_ids:
            return None
        if observation.recognized_student_id is None:
            return self._record_unknown(session, observation)

        key = (session.session_id, observation.recognized_student_id)
        existing = self.events.get(key)
        if existing and existing.state in {AttendanceState.PRESENT, AttendanceState.LATE, AttendanceState.MANUALLY_CORRECTED}:
            self._audit(existing, "duplicate_ignored", "system", existing.state, existing.state, "idempotent session/student key")
            return replace(existing)
        history = [item for item in self._observations.get(key, []) if observation.timestamp - item.timestamp <= self.confirmation_window]
        history.append(observation)
        self._observations[key] = history
        state = AttendanceState.RECOGNIZED if len(history) >= self.confirmation_frames else AttendanceState.RECOGNITION_PENDING
        if not existing:
            event = AttendanceEvent(str(uuid.uuid4()), session.session_id, observation.camera_id, observation.class_id, observation.track_id, observation.recognized_student_id, state, observation.confidence, observation.timestamp)
            self.events[key] = event
        else:
            event = existing
            previous = event.state
            event.state = state
            event.confidence = max(event.confidence, observation.confidence)
            event.observed_at = observation.timestamp
            self._audit(event, "state_transition", "system", previous, state)
        if state == AttendanceState.RECOGNIZED:
            previous = event.state
            event.state = AttendanceState.CONFIRMED
            event.confirmed_at = observation.timestamp
            self._audit(event, "confirmed", "system", previous, event.state)
            event.state = AttendanceState.LATE if session.late_after and observation.timestamp >= session.late_after else AttendanceState.PRESENT
            self._audit(event, "attendance_recorded", "system", AttendanceState.CONFIRMED, event.state)
            await self._persist_event(event)
        return replace(event)

    def correct(self, session_id: str, student_id: int, state: AttendanceState, actor: str, reason: str) -> AttendanceEvent:
        return self._manual_change(session_id, student_id, state, actor, reason, "manual_correction")

    def _manual_change(self, session_id: str, student_id: int, state: AttendanceState, actor: str, reason: str, action: str) -> AttendanceEvent:
        session = self._get_session(session_id)
        key = (session_id, student_id)
        event = self.events.get(key)
        if event is None:
            now = datetime.now(timezone.utc)
            event = AttendanceEvent(
                str(uuid.uuid4()), session_id, next(iter(session.camera_ids), 0),
                session.class_id, 0, student_id, AttendanceState.UNSEEN, 1.0, now, source="manual",
            )
            self.events[key] = event
        previous = event.state
        event.state = AttendanceState.MANUALLY_CORRECTED if state in {AttendanceState.PRESENT, AttendanceState.LATE} else state
        event.source = "manual"
        event.reason = reason
        event.version += 1
        self._audit(event, action, actor, previous, event.state, reason)
        try:
            loop = asyncio.get_running_loop()
            if self._persist:
                loop.create_task(self._persist_event(event))
        except RuntimeError:
            pass
        return event

    def override(self, session_id: str, student_id: int, state: AttendanceState, actor: str, reason: str) -> AttendanceEvent:
        return self._manual_change(session_id, student_id, state, actor, reason, "teacher_override")

    def get_events(self, session_id: str) -> list[AttendanceEvent]:
        return [event for event in self.events.values() if event.session_id == session_id]

    def _record_unknown(self, session: AttendanceSession, observation: AttendanceObservation) -> AttendanceEvent:
        key = (session.session_id, observation.track_id)
        if key not in self.rejected_events:
            event = AttendanceEvent(
                str(uuid.uuid4()), session.session_id, observation.camera_id,
                observation.class_id, observation.track_id, None,
                AttendanceState.REJECTED, observation.confidence,
                observation.timestamp, source="camera", reason="unknown_student",
            )
            self.rejected_events[key] = event
            self.audit.append(AttendanceAuditEntry(
                str(uuid.uuid4()), event.event_id, "unknown_student", "system",
                datetime.now(timezone.utc), None, AttendanceState.REJECTED,
                "recognition did not identify a student",
            ))
        return replace(self.rejected_events[key])

    async def _persist_event(self, event: AttendanceEvent) -> None:
        if self._persist:
            result = self._persist(event)
            if inspect.isawaitable(result):
                await result

    def _audit(self, event: AttendanceEvent, action: str, actor: str, previous: AttendanceState, new: AttendanceState, reason: Optional[str] = None) -> None:
        self.audit.append(AttendanceAuditEntry(str(uuid.uuid4()), event.event_id, action, actor, datetime.now(timezone.utc), previous, new, reason))

    def _session_for(self, observation: AttendanceObservation) -> Optional[AttendanceSession]:
        mapped_class = self.camera_classes.get(observation.camera_id, observation.class_id)
        candidates = [
            session for session in self.sessions.values()
            if session.class_id == mapped_class
            and session.status in {"active", "scheduled"}
            and (session.ends_at is None or observation.timestamp <= session.ends_at)
        ]
        active = next((session for session in candidates if session.status == "active"), None)
        if active is not None:
            return active
        return next((session for session in candidates if session.starts_at <= observation.timestamp), None)

    def _get_session(self, session_id: str) -> AttendanceSession:
        if session_id not in self.sessions:
            raise KeyError(f"Unknown attendance session: {session_id}")
        return self.sessions[session_id]
