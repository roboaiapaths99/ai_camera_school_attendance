from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1 import camera_lifecycle


@pytest.mark.asyncio
async def test_connect_camera_accepts_mongo_string_camera_type(monkeypatch):
    camera = SimpleNamespace(
        id=2,
        name="Test webcam",
        camera_type="webcam",
        stream_url="0",
        username=None,
        password=None,
        location=None,
    )
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                scalars=lambda: SimpleNamespace(first=lambda: camera)
            )
        )
    )
    manager = SimpleNamespace(connect=AsyncMock(return_value=False))
    monkeypatch.setattr(
        camera_lifecycle,
        "CameraConnectionManager",
        lambda config: manager,
    )

    with pytest.raises(HTTPException) as error:
        await camera_lifecycle.connect_camera(camera.id, db)

    assert error.value.status_code == 503
    assert "Webcam index 0 is unavailable" in error.value.detail
    manager.connect.assert_awaited_once()
