from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.api.v1.production_api import db_session
from app.auth import issue_token
from app.main import create_app
from app.models.models import AttendanceRecord, AttendanceSessionRecord


@pytest.mark.asyncio
async def test_daily_register_enrollment_and_updates(async_db_session):
    app = create_app()
    app.dependency_overrides[db_session] = lambda: async_db_session
    headers = {"Authorization": f"Bearer {issue_token('test-admin', 'admin')}"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test/api/v1", headers=headers) as client:
        group = (await client.post("classes", json={"name": "Test class"})).raise_for_status().json()
        class_id = group["id"]
        students = []
        for number in ("T-01", "T-02"):
            student = (await client.post("students", json={
                "student_number": number, "first_name": "Test", "last_name": number,
            })).raise_for_status().json()
            students.append(student["id"])
            enrollment = {"class_id": class_id, "student_id": student["id"]}
            (await client.post("enrollments", json=enrollment)).raise_for_status()
            assert (await client.post("enrollments", json=enrollment)).status_code == 409

        edited = (await client.patch(f"students/{students[0]}", json={"first_name": "Updated"})).raise_for_status()
        assert edited.json()["first_name"] == "Updated"
        roster = (await client.get(f"classes/{class_id}/roster")).raise_for_status().json()["items"]
        assert {student["id"] for student in roster} == set(students)

        register = f"classes/{class_id}/attendance/2026-11-25"
        rows = (await client.get(register)).raise_for_status().json()["students"]
        assert all(row["mark"] is None for row in rows)

        invalid = await client.put(register, json={"marks": {students[0]: "PRESENT", 99999: "LATE"}})
        assert invalid.status_code == 422
        assert await async_db_session.scalar(select(func.count()).select_from(AttendanceRecord)) == 0
        old_session = AttendanceSessionRecord(
            id="previous-session", class_id=class_id, starts_at=datetime(2026, 11, 25, 9), status="closed",
        )
        async_db_session.add(old_session)
        await async_db_session.flush()
        async_db_session.add(AttendanceRecord(
            session_id=old_session.id, class_id=class_id, student_id=students[0], state="ABSENT",
            source="camera", recorded_at=datetime(2026, 11, 25, 9, 15),
        ))
        await async_db_session.commit()
        rows = (await client.get(register)).raise_for_status().json()["students"]
        assert rows[0]["mark"] == "ABSENT"

        marks = {students[0]: "PRESENT", students[1]: "ABSENT"}
        assert (await client.put(register, json={"marks": marks})).raise_for_status().json() == {"saved": 2}
        (await client.put(register, json={"marks": {students[1]: "LATE"}})).raise_for_status()
        rows = (await client.get(register)).raise_for_status().json()["students"]
        assert {row["id"]: row["mark"] for row in rows} == {students[0]: "PRESENT", students[1]: "LATE"}
        assert await async_db_session.scalar(select(func.count()).select_from(AttendanceRecord)) == 3
        other_day = (await client.get(f"classes/{class_id}/attendance/2026-11-26")).raise_for_status().json()["students"]
        assert all(row["mark"] is None for row in other_day)
