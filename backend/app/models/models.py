"""
SQLAlchemy ORM models for the application.
"""
from datetime import datetime
from sqlalchemy import Column, String, Integer, Float, DateTime, Boolean, Enum as SQLEnum, UniqueConstraint, ForeignKey, Index, LargeBinary
from sqlalchemy.sql import func
import enum

from app.database import Base


class CameraType(str, enum.Enum):
    """Camera connection type."""
    RTSP = "rtsp"
    HTTP_MJPEG = "http_mjpeg"
    WEBCAM = "webcam"
    ONVIF = "onvif"
    NVR = "nvr"
    DVR = "dvr"


class CameraStatus(str, enum.Enum):
    """Camera status."""
    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"


class Camera(Base):
    """Camera model."""
    
    __tablename__ = "cameras"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False, index=True)
    description = Column(String(1024), nullable=True)
    camera_type = Column(SQLEnum(CameraType), nullable=False)
    stream_url = Column(String(512), nullable=False)
    classroom_id = Column(Integer, ForeignKey("classrooms.id", ondelete="SET NULL"), nullable=True, index=True)
    
    # Camera metadata
    location = Column(String(255), nullable=True)
    
    # Connection info
    username = Column(String(255), nullable=True)
    password = Column(String(255), nullable=True)
    
    # Status tracking
    status = Column(SQLEnum(CameraStatus), default=CameraStatus.INACTIVE, index=True)
    last_frame_timestamp = Column(DateTime, nullable=True)
    last_error = Column(String(512), nullable=True)
    
    # Configuration
    is_active = Column(Boolean, default=True, index=True)
    
    # Audit
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    
    def __repr__(self) -> str:
        return f"<Camera id={self.id} name={self.name} status={self.status}>"


class Detection(Base):
    """Person detection model."""
    
    __tablename__ = "detections"
    
    id = Column(Integer, primary_key=True, index=True)
    camera_id = Column(Integer, nullable=False, index=True)
    
    # Detection frame info
    frame_number = Column(Integer, nullable=False)
    timestamp = Column(DateTime, nullable=False, index=True)
    
    # Detection data
    num_people = Column(Integer, nullable=False)
    detection_model = Column(String(255), nullable=True)
    detection_version = Column(String(50), nullable=True)
    
    # Confidence metrics
    average_confidence = Column(Float, nullable=True)
    min_confidence = Column(Float, nullable=True)
    max_confidence = Column(Float, nullable=True)
    
    # Processing latency (milliseconds)
    processing_latency_ms = Column(Float, nullable=True)
    capture_to_detection_latency_ms = Column(Float, nullable=True)
    
    # Serialized detection data (JSON format)
    # In Phase 2, we'll add a jsonb column for detailed detection bounding boxes
    raw_data = Column(String, nullable=True)
    
    # Audit
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    
    def __repr__(self) -> str:
        return f"<Detection id={self.id} camera_id={self.camera_id} num_people={self.num_people}>"


class Class(Base):
    """Class/group used for timetable-aware attendance sessions."""

    __tablename__ = "classes"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    section = Column(String(100), nullable=True)


SchoolClass = Class


class TimetableEntry(Base):
    """Scheduled class session window."""

    __tablename__ = "timetable_entries"
    id = Column(Integer, primary_key=True, index=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False, index=True)
    starts_at = Column(DateTime, nullable=False, index=True)
    ends_at = Column(DateTime, nullable=False)
    late_after = Column(DateTime, nullable=True)


class CameraClassMapping(Base):
    """Maps a camera to a classroom without vendor-specific assumptions."""

    __tablename__ = "camera_class_mappings"
    id = Column(Integer, primary_key=True, index=True)
    camera_id = Column(Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, unique=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False, index=True)


class AttendanceSessionRecord(Base):
    """Attendance session instance."""

    __tablename__ = "attendance_sessions"
    id = Column(String(36), primary_key=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False, index=True)
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=True)
    late_after = Column(DateTime, nullable=True)
    status = Column(String(30), nullable=False, default="scheduled")
    __table_args__ = (
        Index("ix_active_attendance_sessions", "status", "starts_at"),
        Index("ix_attendance_session_class_day", "class_id", "starts_at"),
    )


class AttendanceRecord(Base):
    """Final per-student result for a session, separate from raw events."""

    __tablename__ = "attendance_records"
    __table_args__ = (
        UniqueConstraint("session_id", "student_id", name="uq_attendance_record_session_student"),
        Index("ix_attendance_record_student_date", "student_id", "recorded_at"),
        Index("ix_attendance_record_class_date", "class_id", "recorded_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(36), ForeignKey("attendance_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    state = Column(String(30), nullable=False)
    recorded_at = Column(DateTime, nullable=False, index=True)
    source = Column(String(30), nullable=False, default="camera")
    corrected_by = Column(String(255), nullable=True)


class AttendanceEventRecord(Base):
    """Idempotent attendance result for a student/session pair."""

    __tablename__ = "attendance_events"
    __table_args__ = (
        UniqueConstraint("session_id", "student_id", name="uq_attendance_session_student"),
        Index("ix_attendance_student_history", "student_id", "observed_at"),
        Index("ix_attendance_class_date", "class_id", "observed_at"),
    )
    id = Column(String(36), primary_key=True)
    session_id = Column(String(36), ForeignKey("attendance_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    camera_id = Column(Integer, ForeignKey("cameras.id"), nullable=False)
    class_id = Column(Integer, ForeignKey("classes.id"), nullable=False, index=True)
    track_id = Column(Integer, nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    state = Column(String(30), nullable=False)
    confidence = Column(Float, nullable=False)
    observed_at = Column(DateTime, nullable=False)
    confirmed_at = Column(DateTime, nullable=True)
    source = Column(String(30), nullable=False, default="camera")
    reason = Column(String(512), nullable=True)
    version = Column(Integer, nullable=False, default=1)


class AttendanceAuditRecord(Base):
    """Append-only audit trail for attendance state changes."""

    __tablename__ = "attendance_audit"
    id = Column(String(36), primary_key=True)
    event_id = Column(String(36), nullable=False, index=True)
    action = Column(String(50), nullable=False)
    actor = Column(String(255), nullable=False)
    timestamp = Column(DateTime, nullable=False)
    previous_state = Column(String(30), nullable=True)
    new_state = Column(String(30), nullable=False)
    reason = Column(String(512), nullable=True)


class School(Base):
    __tablename__ = "schools"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False, unique=True)
    district = Column(String(255), nullable=True)
    address = Column(String(512), nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


class Campus(Base):
    __tablename__ = "campuses"
    id = Column(Integer, primary_key=True, index=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    address = Column(String(512), nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    __table_args__ = (UniqueConstraint("school_id", "name", name="uq_campus_school_name"),)


class Building(Base):
    __tablename__ = "buildings"
    id = Column(Integer, primary_key=True, index=True)
    campus_id = Column(Integer, ForeignKey("campuses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    __table_args__ = (UniqueConstraint("campus_id", "name", name="uq_building_campus_name"),)


class Classroom(Base):
    __tablename__ = "classrooms"
    id = Column(Integer, primary_key=True, index=True)
    building_id = Column(Integer, ForeignKey("buildings.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    capacity = Column(Integer, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    __table_args__ = (UniqueConstraint("building_id", "name", name="uq_classroom_building_name"),)


class CameraStream(Base):
    __tablename__ = "camera_streams"
    id = Column(Integer, primary_key=True, index=True)
    camera_id = Column(Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    stream_url = Column(String(1024), nullable=False)
    is_main = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    __table_args__ = (UniqueConstraint("camera_id", "name", name="uq_camera_stream_name"),)


class Student(Base):
    __tablename__ = "students"
    id = Column(Integer, primary_key=True, index=True)
    student_number = Column(String(100), nullable=False, unique=True, index=True)
    first_name = Column(String(120), nullable=False)
    last_name = Column(String(120), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


class StudentPhoto(Base):
    __tablename__ = "student_photos"
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), primary_key=True)
    image = Column(LargeBinary, nullable=False)


class StudentFaceEmbedding(Base):
    __tablename__ = "student_face_embeddings"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    embedding = Column(String, nullable=False)
    model_name = Column(String(255), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    __table_args__ = (UniqueConstraint("student_id", "model_name", name="uq_student_face_embedding_model"),)


class Teacher(Base):
    __tablename__ = "teachers"
    id = Column(Integer, primary_key=True, index=True)
    employee_number = Column(String(100), nullable=False, unique=True, index=True)
    first_name = Column(String(120), nullable=False)
    last_name = Column(String(120), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


class StaffAccount(Base):
    __tablename__ = "staff_accounts"
    id = Column(Integer, primary_key=True)
    username = Column(String(100), nullable=False, unique=True, index=True)
    display_name = Column(String(200), nullable=False)
    password_hash = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    credential_version = Column(Integer, nullable=False, default=1)


class StaffClassAssignment(Base):
    __tablename__ = "staff_class_assignments"
    staff_id = Column(Integer, ForeignKey("staff_accounts.id", ondelete="CASCADE"), primary_key=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), primary_key=True)


class Enrollment(Base):
    __tablename__ = "enrollments"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (UniqueConstraint("student_id", "class_id", name="uq_enrollment_student_class"),)


class RecognitionEvent(Base):
    __tablename__ = "recognition_events"
    id = Column(Integer, primary_key=True, index=True)
    camera_id = Column(Integer, ForeignKey("cameras.id"), nullable=False, index=True)
    track_id = Column(Integer, nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id"), nullable=True, index=True)
    confidence = Column(Float, nullable=False)
    observed_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)


class CameraHealthEvent(Base):
    __tablename__ = "camera_health_events"
    id = Column(Integer, primary_key=True, index=True)
    camera_id = Column(Integer, ForeignKey("cameras.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(30), nullable=False, index=True)
    message = Column(String(1024), nullable=True)
    observed_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (Index("ix_camera_health_history", "camera_id", "observed_at"),)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    actor_id = Column(String(255), nullable=False, index=True)
    action = Column(String(100), nullable=False, index=True)
    resource_type = Column(String(100), nullable=False)
    resource_id = Column(String(100), nullable=True)
    details = Column(String, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)


class CloudSyncOutbox(Base):
    """Locally durable cloud-sync queue; local attendance does not depend on it."""

    __tablename__ = "cloud_sync_outbox"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_cloud_sync_idempotency_key"),)
    id = Column(Integer, primary_key=True, index=True)
    entity_type = Column(String(100), nullable=False, index=True)
    entity_id = Column(String(100), nullable=False)
    payload = Column(String, nullable=False)
    idempotency_key = Column(String(128), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    synced_at = Column(DateTime, nullable=True, index=True)
    last_error = Column(String(1024), nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)


# Exact domain names are kept available while the record suffixes document storage roles.
AttendanceSession = AttendanceSessionRecord
AttendanceEvent = AttendanceEventRecord
