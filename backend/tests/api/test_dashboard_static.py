"""Regression tests for FastAPI-served dashboard assets."""
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest.mark.asyncio
async def test_dashboard_assets_are_served():
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        page = await client.get("/dashboard/")
        css = await client.get("/app.css")
        js = await client.get("/app.js")

        assert page.status_code == 200
        assert 'href="/app.css?' in page.text
        assert 'src="/app.js?' in page.text
        assert css.status_code == 200
        assert css.headers["content-type"].startswith("text/css")
        assert js.status_code == 200
        assert "javascript" in js.headers["content-type"]
        assert "Laptop webcam" in js.text


@pytest.mark.asyncio
async def test_dashboard_route_aliases_serve_spa_entrypoint():
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        for route in [
            "/cameras/",
            "/cameras/add",
            "/students/",
            "/students/enroll",
            "/classes/",
            "/attendance/",
            "/attendance/session",
            "/reports/",
            "/users/",
            "/health/",
            "/settings/",
        ]:
            response = await client.get(route)

            assert response.status_code == 200
            assert '<div id="app"></div>' in response.text
            assert 'src="/app.js?' in response.text
