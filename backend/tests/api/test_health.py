"""
Unit tests for health check endpoints.
"""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def test_client():
    """Provide test client."""
    app = create_app()
    return TestClient(app)


def test_liveness_probe(test_client):
    """Test liveness probe endpoint."""
    response = test_client.get("/health/live")
    
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "timestamp" in data
    assert "database" in data
    assert "redis" in data


def test_readiness_probe(test_client):
    """Test readiness probe endpoint."""
    response = test_client.get("/health/ready")
    
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "timestamp" in data
    assert "database" in data
    assert "redis" in data
