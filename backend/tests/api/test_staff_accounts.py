import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1.production_api import db_session
from app.auth import issue_token
from app.main import create_app


@pytest.mark.asyncio
async def test_teacher_assignments_and_revocation(async_db_session, monkeypatch):
    monkeypatch.setenv("AUTH_USERNAME", "admin")
    monkeypatch.setenv("AUTH_PASSWORD", "admin-password")
    app = create_app()
    app.dependency_overrides[db_session] = lambda: async_db_session
    admin = {"Authorization": f"Bearer {issue_token('admin', 'admin')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as client:
        first = (await client.post("/classes", headers=admin, json={"name": "First"})).json()["id"]
        second = (await client.post("/classes", headers=admin, json={"name": "Second"})).json()["id"]
        result = await client.post("/staff", headers=admin, json={"username": "teacher1", "display_name": "Teacher One", "password": "a long password"})
        assert result.status_code == 201
        staff_id = result.json()["id"]
        assert (await client.put(f"/staff/{staff_id}/classes", headers=admin, json={"class_ids": [first]})).status_code == 200
        response = await client.post("/auth/token", json={"username": "teacher1", "password": "a long password"})
        assert response.status_code == 200
        teacher = {"Authorization": f"Bearer {response.json()['access_token']}"}
        classes = (await client.get("/teacher/classes", headers=teacher)).json()["items"]
        assert [row["id"] for row in classes] == [first]
        assert (await client.get(f"/teacher/classes/{first}/attendance/2026-11-30", headers=teacher)).status_code == 200
        assert (await client.get(f"/teacher/classes/{second}/attendance/2026-11-30", headers=teacher)).status_code == 403
        assert (await client.put(f"/teacher/classes/{second}/attendance/2026-11-30", headers=teacher, json={"marks": {}})).status_code == 403
        assert (await client.get("/students", headers=teacher)).status_code == 403
        assert (await client.patch(f"/staff/{staff_id}", headers=admin, json={"is_active": False})).status_code == 200
        assert (await client.get("/teacher/classes", headers=teacher)).status_code == 401
