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
        logo = await client.get("/assets/classroom-signal-logo-hd.png")

        assert page.status_code == 200
        assert 'href="/app.css?' in page.text
        assert 'src="/app.js?' in page.text
        assert logo.status_code == 200
        assert logo.headers["content-type"].startswith("image/")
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


@pytest.mark.asyncio
async def test_unhandled_errors_keep_development_cors_headers():
    app = create_app()

    @app.get("/test-unhandled-error")
    async def fail():
        raise RuntimeError("test error")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers={"Origin": "http://127.0.0.1:3000"},
    ) as client:
        response = await client.get("/test-unhandled-error")

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
