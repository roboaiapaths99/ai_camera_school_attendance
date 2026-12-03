"""Health semantics for required and optional dependencies."""
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.api import health
from app.main import create_app


def test_liveness_is_independent_of_dependencies(monkeypatch):
    monkeypatch.setattr(health, "get_database", lambda: pytest.fail("Liveness accessed MongoDB"))
    response = TestClient(create_app()).get("/health/live")
    assert response.status_code == 200
    assert response.json()["database"]["status"] == "not_checked"
    assert response.json()["uptime_seconds"] >= 0


@pytest.mark.parametrize(("mode", "db_ok", "status", "redis_status"), [
    ("disabled", True, 200, "disabled"),
    ("disabled", False, 503, "disabled"),
    ("optional", True, 200, "unhealthy"),
    ("required", True, 503, "unhealthy"),
])
def test_readiness_probe(monkeypatch, mode, db_ok, status, redis_status):
    monkeypatch.setenv("REDIS_MODE", mode)
    monkeypatch.setattr(health, "get_database", lambda: AsyncMock(health_check=AsyncMock(return_value=db_ok)))
    redis = AsyncMock(return_value=False)
    monkeypatch.setattr(health, "get_redis", lambda: AsyncMock(health_check=redis))

    response = TestClient(create_app()).get("/health/ready")

    assert response.status_code == status
    assert response.json()["database"]["status"] == ("healthy" if db_ok else "unhealthy")
    assert response.json()["redis"]["status"] == redis_status
    assert redis.await_count == (0 if mode == "disabled" else 1)
