"""Phase 9 schema and authorization contract tests."""
from sqlalchemy import ForeignKeyConstraint

from app.auth import authenticate, issue_token
from app.models.models import (
    AttendanceEventRecord, AttendanceSessionRecord, AttendanceRecord, AuditLog, CameraHealthEvent,
    CameraStream, Campus, Classroom, Enrollment, School, Student, StudentFaceEmbedding,
)


def test_phase9_models_have_expected_tables_and_relationship_constraints():
    tables = {table.name for table in School.metadata.sorted_tables}
    assert {"schools", "campuses", "classrooms", "camera_streams", "students", "student_face_embeddings", "enrollments", "attendance_sessions", "attendance_records", "attendance_events", "camera_health_events", "audit_logs"} <= tables
    assert any(constraint.name == "uq_attendance_session_student" for constraint in AttendanceEventRecord.__table__.constraints)
    assert any(index.name == "ix_attendance_student_history" for index in AttendanceEventRecord.__table__.indexes)
    assert any(index.name == "ix_camera_health_history" for index in CameraHealthEvent.__table__.indexes)
    assert any(column.name == "student_id" for column in StudentFaceEmbedding.__table__.columns)
    assert any(column.name == "camera_id" for column in CameraStream.__table__.columns)


def test_authentication_and_roles():
    token = issue_token("teacher-7", "teacher")
    credentials = type("Credentials", (), {"scheme": "Bearer", "credentials": token})()
    user = authenticate(credentials)
    assert user.subject == "teacher-7"
    assert user.role == "teacher"
