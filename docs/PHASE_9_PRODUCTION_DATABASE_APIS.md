# Phase 9: Production Database and FastAPI APIs

Phase 9 adds a relational production schema and authenticated API layer.

## Relational model

The ORM defines `School`, `Campus`, `Building`, `Classroom`, `Camera`, `CameraStream`, `Student`, `StudentFaceEmbedding`, `Teacher`, `Class`, `Enrollment`, `AttendanceSession`, `AttendanceRecord`, `AttendanceEvent`, `RecognitionEvent`, `CameraHealthEvent`, and `AuditLog`.

Foreign keys use cascading deletes where ownership is clear and `SET NULL` for camera classroom assignment. Uniqueness prevents duplicate student numbers, enrollments, camera streams, classroom names within buildings, and attendance records/events per session and student.

Indexes cover:

- student attendance history
- class attendance by date
- camera health history
- active attendance sessions
- recognition, camera, class, and timetable lookups

All persisted entities use creation timestamps, and mutable administrative entities also use update timestamps.

## Authentication and authorization

The API uses HMAC-signed bearer tokens. Roles are `admin`, `teacher`, `operator`, and `viewer`.

- authenticated roles can read operational resources
- administrators create students, classes, classrooms, cameras, and streams
- teacher/admin roles are intended for attendance corrections and overrides
- administrative writes create `AuditLog` entries with actor, action, resource, and details

Set `AUTH_SECRET` in the environment. The development fallback secret is intentionally unsuitable for production.

## APIs

Existing camera and detection APIs remain available. New authenticated production endpoints include:

- `GET/POST /api/v1/students`
- `GET/POST /api/v1/classes`
- `GET/POST /api/v1/classrooms`
- `GET/POST /api/v1/cameras/{camera_id}/streams`
- `GET /api/v1/attendance`
- `GET /api/v1/attendance/sessions/active`
- `GET /api/v1/camera-health`
- `GET /api/v1/system-health`

The Phase 8 attendance session, observation, correction, override, and audit endpoints remain available under `/api/v1/attendance`.

All list endpoints accept bounded `skip` and `limit` pagination parameters. Input schemas validate lengths, ranges, and required relationships. Embedding columns are never selected by ordinary response serializers; face recognition and embedding management are not exposed as general-purpose APIs.

## Persistence rollout

The models are ready for Alembic migration generation. Deployments should generate and review a migration before applying this schema to PostgreSQL; `Base.metadata.create_all()` is appropriate for isolated development/test databases only.
