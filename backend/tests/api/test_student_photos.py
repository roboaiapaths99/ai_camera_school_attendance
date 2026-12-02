from datetime import date
from io import BytesIO

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select

from app.api.v1.production_api import db_session
from app.auth import issue_token
from app.main import create_app
from app.models.models import AttendanceRecord, Enrollment


def make_photo(color, size=(800, 600), *, jpeg=False):
    buffer = BytesIO()
    image = Image.new("RGB", size, color)
    if jpeg:
        exif = Image.Exif()
        exif[274] = 6
        image.save(buffer, "JPEG", exif=exif)
        return {"photo": ("portrait.jpg", buffer.getvalue(), "image/jpeg")}
    image.save(buffer, "PNG")
    return {"photo": ("portrait.png", buffer.getvalue(), "image/png")}


@pytest.mark.asyncio
async def test_student_portrait_is_validated_saved_and_replaced(async_db_session):
    app = create_app()
    app.dependency_overrides[db_session] = lambda: async_db_session
    headers = {"Authorization": f"Bearer {issue_token('test-admin', 'admin')}"}
    transport = ASGITransport(app=app)
    form = {"student_number": "TEST-1", "first_name": "Test", "last_name": "Student"}
    async with AsyncClient(transport=transport, base_url="http://test/api/v1", headers=headers) as client:
        invalid = await client.post("students/profile", data=form, files={"photo": ("bad.jpg", b"bad", "image/jpeg")})
        assert invalid.status_code == 422
        assert (await client.get("students")).json()["total"] == 0

        created = await client.post("students/profile", data=form, files=make_photo("red"))
        assert created.status_code == 201
        student_id = created.json()["id"]
        duplicate = await client.post("students/profile", data=form, files=make_photo("green"))
        assert duplicate.status_code == 409
        listed = (await client.get("students?include_photo=true")).raise_for_status().json()
        assert listed["total"] == 1 and listed["items"][0]["has_photo"] is True

        photo_path = f"students/{student_id}/photo"
        saved = (await client.get(photo_path)).raise_for_status()
        assert saved.headers["content-type"] == "image/jpeg"
        assert saved.headers["cache-control"] == "no-store"
        with Image.open(BytesIO(saved.content)) as portrait:
            assert portrait.size == (512, 384)
        viewer_headers = {"Authorization": f"Bearer {issue_token('test-viewer', 'viewer')}"}
        assert (await client.get(photo_path, headers=viewer_headers)).status_code == 403

        changed = await client.put(
            f"students/{student_id}/profile", data={"first_name": "Updated", "last_name": "Student"},
            files=make_photo("blue"),
        )
        assert changed.raise_for_status().json()["first_name"] == "Updated"
        assert (await client.get(photo_path)).content != saved.content


@pytest.mark.asyncio
async def test_profile_api_resizes_large_original_without_browser_help(async_db_session):
    app = create_app()
    app.dependency_overrides[db_session] = lambda: async_db_session
    headers = {"Authorization": f"Bearer {issue_token('test-admin', 'admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1", headers=headers) as client:
        created = await client.post("students/profile", data={
            "student_number": "HIGH-RES", "first_name": "Test", "last_name": "Student",
        }, files=make_photo("orange", (6400, 4000), jpeg=True))
        student_id = created.raise_for_status().json()["id"]
        saved = (await client.get(f"students/{student_id}/photo")).raise_for_status()
        with Image.open(BytesIO(saved.content)) as portrait:
            assert portrait.size == (320, 512)
            assert not portrait.getexif()


@pytest.mark.asyncio
async def test_permanent_delete_requires_soft_delete_and_removes_student(async_db_session):
    app = create_app()
    app.dependency_overrides[db_session] = lambda: async_db_session
    headers = {"Authorization": f"Bearer {issue_token('test-admin', 'admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1", headers=headers) as client:
        student = (await client.post("students", json={
            "student_number": "PURGE-1", "first_name": "Test", "last_name": "Student",
        })).raise_for_status().json()
        student_id = student["id"]
        class_id = (await client.post("classes", json={
            "name": "Permanent delete test", "section": "A",
        })).raise_for_status().json()["id"]
        (await client.post("enrollments", json={
            "student_id": student_id, "class_id": class_id,
        })).raise_for_status()
        attendance_path = f"classes/{class_id}/attendance/{date.today()}"
        (await client.put(attendance_path, json={
            "marks": {student_id: "PRESENT"},
        })).raise_for_status()

        assert (await client.delete(f"students/{student_id}/permanent")).status_code == 409
        assert (await client.delete(f"students/{student_id}")).status_code == 204
        assert len((await async_db_session.scalars(
            select(AttendanceRecord).where(AttendanceRecord.student_id == student_id)
        )).all()) == 1
        assert (await client.delete(f"students/{student_id}/permanent")).status_code == 204
        assert (await client.get(f"students/{student_id}")).status_code == 404
        assert (await client.get("students")).json()["total"] == 0
        assert not (await async_db_session.scalars(
            select(AttendanceRecord).where(AttendanceRecord.student_id == student_id)
        )).all()
        assert not (await async_db_session.scalars(
            select(Enrollment).where(Enrollment.student_id == student_id)
        )).all()
