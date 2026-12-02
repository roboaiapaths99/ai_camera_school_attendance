import asyncio
from datetime import date
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select

from app.api.v1 import automatic_attendance, production_api
from app.auth import issue_token
from app.database import _matches
from app.main import create_app
from app.models.models import AttendanceRecord, AuditLog


@pytest.mark.asyncio
async def test_camera_marks_survive_transfer_and_deletion(async_db_session, monkeypatch):
    vector = np.zeros(128, dtype=np.float32)
    vector[0] = 1
    model = SimpleNamespace(embeddings=lambda *args, **kwargs: [vector])
    monkeypatch.setenv("FACE_EMBEDDING_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(production_api, "get_local_face_model", lambda: model)
    monkeypatch.setattr(automatic_attendance, "get_local_face_model", lambda: model)

    class Camera:
        frames = 0

        async def get_latest_frame(self):
            self.frames += 1
            return SimpleNamespace(frame_id=self.frames, data=np.zeros((64, 64, 3), dtype=np.uint8))

    manager = Camera()

    async def get_manager(camera_id):
        return manager if camera_id == 1 else None

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def sessions():
        yield async_db_session

    monkeypatch.setattr(automatic_attendance, "get_camera_manager", get_manager)
    monkeypatch.setattr(automatic_attendance, "get_database", lambda: SimpleNamespace(async_session_maker=sessions))
    app = create_app()
    app.dependency_overrides[production_api.db_session] = lambda: async_db_session
    headers = {"Authorization": f"Bearer {issue_token('test-admin', 'admin')}"}
    image = BytesIO()
    Image.new("RGB", (64, 64)).save(image, "PNG")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1", headers=headers) as client:
            student = (await client.post("students/profile", data={
                "student_number": "AI-1", "first_name": "Test", "last_name": "Student", "consent_confirmed": "true",
            }, files={"photo": ("face.png", image.getvalue(), "image/png")})).raise_for_status().json()
            student_id = student["id"]
            listed = (await client.get("students?include_photo=true")).raise_for_status().json()
            assert listed["items"][0]["face_enrolled"]
            first = (await client.post("classes", json={"name": "Testing", "section": "1"})).raise_for_status().json()["id"]
            second = (await client.post("classes", json={"name": "Testing", "section": "1"})).raise_for_status().json()["id"]
            (await client.post("enrollments", json={"class_id": first, "student_id": student_id})).raise_for_status()
            groups = (await client.get("classes?include_roster_count=true")).raise_for_status().json()["items"]
            assert {group["id"]: group["active_student_count"] for group in groups} == {first: 1, second: 0}
            path = f"classes/{first}/attendance/{date.today()}"
            auto = f"{path}/automatic"
            assert (await client.post(auto, json={"camera_id": 1})).raise_for_status().json()["running"]
            for _ in range(30):
                status = (await client.get(auto)).raise_for_status().json()
                if status["marked"]:
                    break
                await asyncio.sleep(0.1)
            assert status["marked"] == 1
            assert (await client.delete(path)).status_code == 409
            assert (await client.delete(auto)).raise_for_status().json()["running"] is False
            assert (await client.get(path)).raise_for_status().json()["students"][0]["mark"] == "PRESENT"

            (await client.post(f"students/{student_id}/transfer", json={
                "from_class_id": first, "to_class_id": second,
            })).raise_for_status()
            assert (await client.get(f"classes/{first}/roster")).json()["items"] == []
            assert len((await client.get(f"classes/{second}/roster")).json()["items"]) == 1
            groups = (await client.get("classes?include_roster_count=true")).raise_for_status().json()["items"]
            assert {group["id"]: group["active_student_count"] for group in groups} == {first: 0, second: 1}
            assert (await client.delete(f"students/{student_id}")).status_code == 204
            assert (await client.get("students?active_only=true")).json()["total"] == 0
            assert (await client.get(f"students/{student_id}/photo")).status_code == 404
            assert (await client.get(f"classes/{second}/roster")).json()["items"] == []
            history = (await client.get(path)).raise_for_status().json()["students"]
            assert history[0]["mark"] == "PRESENT" and not history[0]["can_mark"]
            duplicate = await client.post("students", json={
                "student_number": "AI-1", "first_name": "Test", "last_name": "Student",
            })
            assert duplicate.status_code == 409 and "deleted student" in duplicate.json()["detail"]
            restored = (await client.put(f"students/{student_id}/profile", data={
                "first_name": "Test", "last_name": "Student", "consent_confirmed": "true", "restore_deleted": "true",
            }, files={"photo": ("face.png", image.getvalue(), "image/png")})).raise_for_status().json()
            assert restored["id"] == student_id and restored["is_active"]
            listed = (await client.get("students?include_photo=true&active_only=true")).raise_for_status().json()
            assert listed["total"] == 1 and listed["items"][0]["face_enrolled"]
            assert (await client.get(path)).json()["students"][0]["mark"] == "PRESENT"
            viewer = {"Authorization": f"Bearer {issue_token('test-teacher', 'teacher')}"}
            assert (await client.delete(path, headers=viewer)).status_code == 403

            (await client.post("enrollments", json={"class_id": first, "student_id": student_id})).raise_for_status()
            (await client.post("enrollments", json={"class_id": second, "student_id": student_id})).raise_for_status()
            other = f"classes/{second}/attendance/{date.today()}"
            (await client.put(other, json={"marks": {student_id: "LATE"}})).raise_for_status()
            assert (await client.delete(path)).raise_for_status().json() == {"cleared": 1}
            assert (await client.delete(path)).raise_for_status().json() == {"cleared": 0}
            assert (await client.get(path)).json()["students"][0]["mark"] is None
            assert (await client.get(other)).json()["students"][0]["mark"] == "LATE"
            audit = (await async_db_session.scalars(select(AuditLog).where(AuditLog.action == "clear_marks"))).one()
            assert '"state": "PRESENT"' in audit.details
    finally:
        await automatic_attendance.stop_all_runs()


@pytest.mark.asyncio
async def test_clear_daily_marks_materializes_session_ids_before_delete(monkeypatch):
    class ScalarRows:
        def all(self):
            return ["daily-session"]

    class DeletedRows:
        def mappings(self):
            return []

    db = SimpleNamespace(
        get=AsyncMock(return_value=object()),
        scalars=AsyncMock(return_value=ScalarRows()),
        execute=AsyncMock(return_value=DeletedRows()),
        commit=AsyncMock(),
    )
    monkeypatch.setattr(automatic_attendance, "runs", {})

    result = await automatic_attendance.clear_daily_marks(
        1, date(2026, 12, 1), None, db
    )

    assert result == {"cleared": 0}
    db.scalars.assert_awaited_once()
    delete_statement = db.execute.await_args.args[0]
    assert _matches(
        AttendanceRecord(class_id=1, session_id="daily-session"),
        delete_statement.whereclause,
    )
    assert not _matches(
        AttendanceRecord(class_id=1, session_id="other-session"),
        delete_statement.whereclause,
    )
