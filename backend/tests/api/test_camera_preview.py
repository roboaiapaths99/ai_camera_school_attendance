from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.responses import Response

from app.api.v1 import camera_setup


@pytest.mark.asyncio
async def test_webcam_probe_reads_and_releases_local_device():
    request = camera_setup.CameraSourceRequest(camera_type="webcam", stream_url="0")
    frame = np.zeros((480, 640, 3), dtype=np.uint8)

    with patch("app.cameras.discovery.open_webcam") as open_camera:
        capture = open_camera.return_value
        capture.isOpened.return_value = True
        capture.read.return_value = (True, frame)
        capture.get.return_value = 30

        result = await camera_setup.test_stream(request)

    assert result["compatible"] is True
    assert result["resolution"] == "640x480"
    assert result["transport"] == "webcam"
    open_camera.assert_called_once_with(0)
    capture.release.assert_called_once_with()


@pytest.mark.asyncio
async def test_preview_encodes_numpy_frame(monkeypatch):
    frame_data = np.zeros((4, 4, 3), dtype=np.uint8)
    manager = SimpleNamespace(
        get_latest_frame=AsyncMock(return_value=SimpleNamespace(data=frame_data))
    )
    monkeypatch.setattr(
        camera_setup,
        "get_camera_manager",
        AsyncMock(return_value=manager),
    )

    with patch(
        "app.api.v1.camera_setup.cv2.imencode",
        return_value=(True, np.array([1, 2, 3], dtype=np.uint8)),
    ):
        response = await camera_setup.preview_camera(1)

    assert isinstance(response, Response)
    assert response.media_type == "image/jpeg"
    assert response.body == bytes([1, 2, 3])


@pytest.mark.asyncio
async def test_preview_returns_not_found_without_frame(monkeypatch):
    manager = SimpleNamespace(get_latest_frame=AsyncMock(return_value=None))
    monkeypatch.setattr(
        camera_setup,
        "get_camera_manager",
        AsyncMock(return_value=manager),
    )

    with pytest.raises(HTTPException) as error:
        await camera_setup.preview_camera(1)

    assert error.value.status_code == 404
