"""
Unit tests for database module.
"""
from datetime import datetime

import pytest
from unittest.mock import AsyncMock, patch
from sqlalchemy import delete, func, select
from app.database import Database, MongoSession, _matches
from app.config import Settings
from app.models.models import (
    AttendanceRecord, Camera, CameraStatus, CameraType, Enrollment, Student, StudentPhoto,
)
from app.models.schemas import CameraCreate
from app.services.camera_service import CameraService


@pytest.mark.asyncio
async def test_database_initialize(settings):
    """Test database initialization."""
    db = Database(settings)
    await db.initialize()
    
    assert db.engine is not None
    assert db.async_session_maker is not None
    
    await db.close()


@pytest.mark.asyncio
async def test_database_close(settings):
    """Test database close."""
    db = Database(settings)
    await db.initialize()
    
    assert db.engine is not None
    
    await db.close()
    
    # Engine should still be accessible but connection pool should be disposed
    assert db.engine is not None


def test_matches_in_predicate_with_dict_row():
    clause = StudentPhoto.student_id.in_([1, 2])

    assert _matches({StudentPhoto: StudentPhoto(student_id=2)}, clause) is True
    assert _matches({StudentPhoto: StudentPhoto(student_id=3)}, clause) is False


def test_matches_is_predicate_against_model_row():
    assert _matches(Student(is_active=False), Student.is_active.is_(False)) is True
    assert _matches(Student(is_active=True), Student.is_active.is_(False)) is False


@pytest.mark.asyncio
async def test_mongo_session_returns_grouped_counts(monkeypatch):
    session = MongoSession(None)
    rows = {
        Enrollment: [
            Enrollment(id=1, class_id=10, student_id=1),
            Enrollment(id=2, class_id=10, student_id=2),
            Enrollment(id=3, class_id=11, student_id=3),
        ],
        Student: [
            Student(id=1, is_active=True),
            Student(id=2, is_active=False),
            Student(id=3, is_active=True),
        ],
    }

    async def all_rows(model):
        return rows[model]

    monkeypatch.setattr(session, "_all", all_rows)
    statement = (
        select(Enrollment.class_id, func.count(Enrollment.student_id))
        .join(Student, Student.id == Enrollment.student_id)
        .where(
            Enrollment.class_id.in_([10, 11]),
            Student.is_active.is_(True),
        )
        .group_by(Enrollment.class_id)
    )

    assert dict((await session.execute(statement)).all()) == {10: 1, 11: 1}


@pytest.mark.asyncio
async def test_mongo_delete_returns_requested_mapping_columns(monkeypatch):
    session = MongoSession(None)
    target = AttendanceRecord(
        id=1,
        session_id="today",
        class_id=10,
        student_id=2,
        state="PRESENT",
        source="manual",
        recorded_at=datetime(2026, 12, 1, 9),
    )
    other = AttendanceRecord(
        id=2,
        session_id="yesterday",
        class_id=10,
        student_id=3,
        state="ABSENT",
        source="manual",
        recorded_at=datetime(2026, 11, 30, 9),
    )
    deleted = []

    async def all_rows(model):
        assert model is AttendanceRecord
        return [target, other]

    async def delete_row(row):
        deleted.append(row)

    monkeypatch.setattr(session, "_all", all_rows)
    monkeypatch.setattr(session, "delete", delete_row)
    statement = delete(AttendanceRecord).where(
        AttendanceRecord.class_id == 10,
        AttendanceRecord.session_id.in_(["today"]),
    ).returning(
        AttendanceRecord.id,
        AttendanceRecord.session_id,
        AttendanceRecord.student_id,
        AttendanceRecord.state,
        AttendanceRecord.source,
        AttendanceRecord.recorded_at,
        AttendanceRecord.corrected_by,
    )

    result = await session.execute(statement)

    assert deleted == [target]
    assert result.mappings() == [{
        expression.key: getattr(target, expression.key)
        for expression in statement._returning
    }]


@pytest.mark.asyncio
async def test_mongo_session_applies_camera_defaults_and_timestamps():
    class Collection:
        document = None

        async def find_one(self, query=None, sort=None):
            if query and self.document and self.document["id"] == query.get("id"):
                return self.document
            return None

        async def replace_one(self, query, document, upsert):
            self.document = document

    collection = Collection()
    session = MongoSession({"cameras": collection})
    response = await CameraService(session).create_camera(CameraCreate(
        name="Front", camera_type=CameraType.WEBCAM, stream_url="0",
    ))

    assert response.status == CameraStatus.INACTIVE
    assert response.is_active is True
    assert isinstance(response.created_at, datetime)
    assert isinstance(response.updated_at, datetime)
    assert collection.document["created_at"] == response.created_at
    assert collection.document["updated_at"] == response.updated_at

    collection.document.update(created_at=None, updated_at=None, status=None, is_active=None)
    repaired = await session.get(Camera, response.id)
    assert repaired.status == CameraStatus.INACTIVE
    assert repaired.is_active is True
    assert isinstance(repaired.created_at, datetime)
    assert isinstance(repaired.updated_at, datetime)
    assert collection.document["created_at"] == repaired.created_at
    assert collection.document["updated_at"] == repaired.updated_at
