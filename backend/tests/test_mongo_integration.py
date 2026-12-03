"""Exercise persistence and dashboard endpoints against an isolated real MongoDB database."""
import asyncio
from datetime import date
import os
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.api.v1 import automatic_attendance
from app.api.v1.production_api import db_session
from app.config import DatabaseSettings, Settings
from app.database import Database
from app.main import create_app
from app.models.models import Enrollment, Student, StudentFaceEmbedding


@pytest_asyncio.fixture
async def mongo(monkeypatch):
    uri = os.getenv("MONGO_INTEGRATION_URI")
    if not uri:
        pytest.skip("Set MONGO_INTEGRATION_URI to a disposable MongoDB replica set")
    name = f"attendance_integration_{uuid4().hex}"
    monkeypatch.setenv("DB_URI", uri)
    database = Database(Settings(environment="production", database=DatabaseSettings(name=name)))
    await database.initialize()
    try:
        yield database
    finally:
        await database.client.drop_database(name)
        await database.close()


async def test_transaction_rollback_and_unique_ids(mongo):
    def student(number):
        return Student(student_number=number, first_name="Test", last_name="Student")

    async def insert(number):
        async with mongo.async_session_maker() as session:
            row = student(number)
            session.add(row)
            await session.commit()
            return row.id

    ids = await asyncio.gather(*(insert(f"student-{i}") for i in range(8)))
    assert len(set(ids)) == 8
    async with mongo.async_session_maker() as session:
        await session.execute(delete(Student).where(Student.id == ids[0]))
        session.add(student("rollback"))
        await session.flush()
        await session.rollback()
    async with mongo.async_session_maker() as session:
        assert await session.get(Student, ids[0]) is not None
        assert await session.scalar(select(Student).where(Student.student_number == "rollback")) is None
        session.add_all([student("new"), student("student-0")])
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()
        assert await session.scalar(select(Student).where(Student.student_number == "new")) is None
        with pytest.raises(NotImplementedError):
            await session.execute(delete(Student).where(Student.student_number.like("student-%")))
        assert await session.get(Student, ids[0]) is not None


async def test_dashboard_daily_register_and_teacher_scope(mongo, monkeypatch):
    monkeypatch.setenv("AUTH_USERNAME", "audit-admin")
    monkeypatch.setenv("AUTH_PASSWORD", "audit-admin-password")
    app = create_app()
    monkeypatch.setattr(automatic_attendance, "get_database", lambda: mongo)

    async def session():
        async with mongo.async_session_maker() as db:
            yield db

    app.dependency_overrides[db_session] = session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as client:
        async def login(username, password):
            response = await client.post("/auth/token", json={"username": username, "password": password})
            assert response.status_code == 200, response.text
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        admin = await login("audit-admin", "audit-admin-password")

        async def request(method, path, *, expected=200, headers=admin, **kwargs):
            response = await client.request(method, path, headers=headers, **kwargs)
            assert response.status_code == expected, response.text
            return response.json() if response.content else None

        first = (await request("POST", "/classes", json={"name": "First"}))["id"]
        second = (await request("POST", "/classes", json={"name": "Second"}))["id"]
        student = (await request("POST", "/students",
                                 json={"student_number": "AUD-1", "first_name": "Test", "last_name": "Student"}))["id"]
        await request("PATCH", f"/students/{student}", json={"first_name": "Changed"})
        enrollment = {"student_id": student, "class_id": first}
        await request("POST", "/enrollments", json=enrollment)
        await request("POST", "/enrollments", expected=409, json=enrollment)
        groups = await request("GET", "/classes?include_roster_count=true")
        assert [row["active_student_count"] for row in groups["items"]] == [1, 0]
        roster = await request("GET", f"/classes/{first}/roster")
        assert roster["items"][0]["first_name"] == "Changed"

        day = "2026-12-02"
        register = f"/classes/{first}/attendance/{day}"
        assert (await request("GET", register))["students"][0]["mark"] is None
        await request("PUT", register, json={"marks": {str(student): "PRESENT"}})
        assert (await request("GET", register))["students"][0]["mark"] == "PRESENT"

        staff = (await request("POST", "/staff", expected=201, json={
            "username": "audit-teacher", "display_name": "Audit Teacher", "password": "audit-teacher-password",
        }))["id"]
        assignment = f"/staff/{staff}/classes"
        await request("PUT", assignment, json={"class_ids": [first]})
        await request("PUT", assignment, json={"class_ids": [first]})
        teacher = await login("audit-teacher", "audit-teacher-password")
        assert [row["id"] for row in (await request("GET", "/teacher/classes", headers=teacher))["items"]] == [first]
        await request("GET", f"/teacher/classes/{second}/attendance/{day}", headers=teacher, expected=403)
        await request("PUT", f"/teacher{register}", headers=teacher, json={"marks": {str(student): "LATE"}})
        assert (await request("GET", register))["students"][0]["mark"] == "LATE"
        assert (await request("DELETE", register))["cleared"] == 1
        assert (await request("GET", register))["students"][0]["mark"] is None

        async with mongo.async_session_maker() as db:
            db.add(StudentFaceEmbedding(student_id=student, embedding="synthetic-template",
                                        model_name=automatic_attendance.LocalFaceModel.name))
            await db.commit()
        templates = {student: "synthetic-template"}
        assert await automatic_attendance._record_marks(first, date.fromisoformat(day), {student}, templates) == 1
        assert await automatic_attendance._record_marks(first, date.fromisoformat(day), {student}, templates) == 0
        assert (await request("GET", register))["students"][0]["mark"] == "PRESENT"

        await request("PATCH", f"/staff/{staff}", json={"is_active": False})
        await request("GET", "/teacher/classes", expected=401, headers=teacher)
        await request("POST", f"/students/{student}/transfer", json={"from_class_id": first, "to_class_id": second})
        await request("DELETE", f"/students/{student}", expected=204)
        async with mongo.async_session_maker() as db:
            assert (await db.scalars(select(Enrollment).where(Enrollment.student_id == student))).all() == []
        await request("DELETE", f"/students/{student}/permanent", expected=204)
        await request("GET", f"/students/{student}", expected=404)


async def test_camera_credentials_are_migrated_encrypted_and_usable(mongo, monkeypatch):
    from cryptography.fernet import Fernet

    from app.models.models import Camera, CameraType

    legacy_url = "rtsp://user:old-secret@camera.example.test/stream?token=legacy"
    await mongo.mongo.cameras.insert_one({
        "id": 12, "name": "Legacy", "camera_type": "rtsp", "stream_url": legacy_url,
        "username": "user", "password": "old-secret",
    })
    monkeypatch.setenv("CAMERA_CREDENTIAL_KEY", Fernet.generate_key().decode())
    await mongo.close()
    await mongo.initialize()

    stored = await mongo.mongo.cameras.find_one({"id": 12})
    for field in ("stream_url", "username", "password"):
        assert stored[field].startswith("fernet:v1:")

    async with mongo.async_session_maker() as db:
        old = await db.get(Camera, 12)
        assert old.stream_url == legacy_url
        assert old.password == "old-secret"
        assert old.is_active
        assert old.created_at is not None
        old.password = "replacement-secret"
        new = Camera(name="New", camera_type=CameraType.WEBCAM, stream_url="0")
        db.add(new)
        await db.commit()
        assert new.id > 12
    updated = await mongo.mongo.cameras.find_one({"id": 12})
    assert updated["stream_url"] == stored["stream_url"]
    assert "replacement-secret" not in updated["password"]
    async with mongo.async_session_maker() as db:
        assert (await db.get(Camera, 12)).password == "replacement-secret"
