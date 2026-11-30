"""Attendance confirmation, idempotency, and lifecycle tests."""
from datetime import datetime, timedelta, timezone

import pytest

from app.attendance import AttendanceEngine, AttendanceObservation, AttendanceState


@pytest.mark.asyncio
async def test_presence_requires_multiple_frames_and_is_idempotent():
    now = datetime.now(timezone.utc)
    engine = AttendanceEngine(confirmation_frames=3)
    session = engine.create_session(7, now, late_after=now + timedelta(seconds=30), camera_ids={4})
    engine.start_session(session.session_id)

    def observation(frame_id):
        return AttendanceObservation(4, 7, 12, 99, 0.92, now + timedelta(seconds=frame_id), frame_id)

    first = await engine.process_now(observation(1))
    second = await engine.process_now(observation(2))
    third = await engine.process_now(observation(3))

    assert first.state == AttendanceState.RECOGNITION_PENDING
    assert second.state == AttendanceState.RECOGNITION_PENDING
    assert third.state == AttendanceState.PRESENT
    assert len(engine.get_events(session.session_id)) == 1

    duplicate = await engine.process_now(observation(4))
    assert duplicate.event_id == third.event_id
    assert len(engine.get_events(session.session_id)) == 1


@pytest.mark.asyncio
async def test_late_and_unknown_students_are_explicitly_handled():
    now = datetime.now(timezone.utc)
    engine = AttendanceEngine(confirmation_frames=2)
    session = engine.create_session(7, now, late_after=now + timedelta(seconds=1))
    engine.start_session(session.session_id)

    for offset in (2, 3):
        event = await engine.process_now(AttendanceObservation(4, 7, 20, 101, 0.8, now + timedelta(seconds=offset)))
    unknown = await engine.process_now(AttendanceObservation(4, 7, 21, None, 0.4, now + timedelta(seconds=3)))

    assert event.state == AttendanceState.LATE
    assert unknown.state == AttendanceState.REJECTED
    assert unknown.reason == "unknown_student"
    assert any(entry.action == "unknown_student" for entry in engine.audit)


def test_manual_correction_creates_audited_override():
    now = datetime.now(timezone.utc)
    engine = AttendanceEngine(confirmation_frames=2)
    session = engine.create_session(7, now)
    engine.start_session(session.session_id)

    import asyncio
    asyncio.run(engine.process_now(AttendanceObservation(4, 7, 1, 5, 0.9, now)))
    event = asyncio.run(engine.process_now(AttendanceObservation(4, 7, 1, 5, 0.9, now + timedelta(seconds=1))))
    corrected = engine.correct(session.session_id, 5, AttendanceState.LATE, "teacher-1", "verified arrival time")

    assert corrected.state == AttendanceState.MANUALLY_CORRECTED
    assert corrected.version == 2
    assert engine.audit[-1].action == "manual_correction"
