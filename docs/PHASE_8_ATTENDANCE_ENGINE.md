# Phase 8: Attendance Engine

Attendance is a separate business-logic service. It consumes recognition observations after tracking and does not control camera capture, detection, tracking, or face recognition.

## Input and output

Input is:

- camera ID
- class ID
- track ID
- recognized student ID, when available
- recognition confidence
- timestamp and optional frame ID

Output is an attendance event with a session, class, camera, track, student, confidence, timestamps, state, source, reason, and version.

## Confirmation and idempotency

A student must be recognized across the configurable number of frames (`confirmation_frames`, minimum two) within a confirmation time window before attendance is recorded. A single frame can only produce `RECOGNITION_PENDING`.

The in-memory engine key is `(session_id, student_id)`. The persistent `attendance_events` table also has a unique constraint on `(session_id, student_id)`, providing database-level protection against duplicate attendance records.

## Session and timetable awareness

`AttendanceSession` stores class, start, end, late threshold, camera mapping, and lifecycle status. `TimetableEntry` persists scheduled windows. Cameras can be mapped to classes independently of vendor or stream details. A confirmed observation at or after `late_after` becomes `LATE`; otherwise it becomes `PRESENT`.

## State lifecycle

Supported states are `UNSEEN`, `DETECTED`, `RECOGNITION_PENDING`, `RECOGNIZED`, `CONFIRMED`, `PRESENT`, `LATE`, `MANUALLY_CORRECTED`, and `REJECTED`.

The current camera input enters at recognition-pending/recognized stages. Unknown students become explicit rejected events with an audit entry and `reason=unknown_student`; they are never marked present.

## Async and audit behavior

`submit()` places observations on a bounded asynchronous queue. The camera/video path does not perform attendance database work. An optional async persistence callback is invoked by the attendance worker after confirmation. Every confirmation, duplicate suppression, unknown result, and manual correction is recorded in the audit trail.

Manual corrections and teacher overrides require an actor and reason, increment the event version, set the source to `manual`, and produce `MANUALLY_CORRECTED` for present/late corrections.

## API

- `POST /api/v1/attendance/sessions`
- `POST /api/v1/attendance/sessions/{session_id}/start`
- `POST /api/v1/attendance/sessions/{session_id}/close`
- `POST /api/v1/attendance/camera-mappings/{camera_id}/{class_id}`
- `POST /api/v1/attendance/observations`
- `GET /api/v1/attendance/sessions/{session_id}/events`
- `POST /api/v1/attendance/sessions/{session_id}/corrections`
- `POST /api/v1/attendance/sessions/{session_id}/overrides`
- `GET /api/v1/attendance/audit`

Face recognition and final attendance policy beyond these business states are intentionally outside this phase.
