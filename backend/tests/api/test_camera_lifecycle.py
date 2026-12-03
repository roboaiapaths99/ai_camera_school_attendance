from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1 import camera_lifecycle
from app.cameras.base_camera import CameraType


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


@pytest.mark.parametrize(
    ("source_type", "runtime_type"),
    [
        ("rtsp", CameraType.RTSP),
        ("onvif", CameraType.RTSP),
        ("nvr", CameraType.RTSP),
        ("dvr", CameraType.RTSP),
        ("http_mjpeg", CameraType.HTTP_MJPEG),
    ],
)
@pytest.mark.asyncio
async def test_connect_camera_maps_standard_stream_sources(monkeypatch, source_type, runtime_type):
    camera = SimpleNamespace(
        id=3,
        name="Network camera",
        camera_type=source_type,
        stream_url=(
            "http://camera.local/live.mjpg"
            if source_type == "http_mjpeg"
            else "rtsp://camera.local/live"
        ),
        username="viewer",
        password="secret",
        location=None,
    )
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                scalars=lambda: SimpleNamespace(first=lambda: camera)
            )
        )
    )
    captured = {}
    manager = SimpleNamespace(connect=AsyncMock(return_value=False))

    def create_manager(config):
        captured["config"] = config
        return manager

    monkeypatch.setattr(camera_lifecycle, "CameraConnectionManager", create_manager)

    with pytest.raises(HTTPException) as error:
        await camera_lifecycle.connect_camera(camera.id, db)

    assert error.value.status_code == 503
    assert captured["config"].camera_type == runtime_type
    assert "viewer:secret@" in captured["config"].stream_url
