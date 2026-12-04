"""In-memory camera manager for browser-captured webcam frames."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Optional

from app.cameras.base_camera import CameraConfig, CameraHealth, CameraState, FrameData


class BrowserCameraManager:
    """Lightweight manager receiving JPEG frames pushed from a user's browser."""

    def __init__(self, config: CameraConfig):
        self.config = config
        self._health = CameraHealth(
            camera_id=config.camera_id,
            state=CameraState.ONLINE,
            connected=True,
            connection_time=datetime.now(timezone.utc),
            backend="browser",
        )
        self._latest_frame: Optional[FrameData] = None
        self._frame_counter = 0
        self._last_push_monotonic: Optional[float] = None

    @property
    def _camera(self):
        """Compatibility shim for endpoints checking manager._camera.connected."""
        return self

    @property
    def connected(self) -> bool:
        return self._health.connected

    async def connect(self) -> bool:
        self._health.connected = True
        self._health.state = CameraState.ONLINE
        self._health.connection_time = datetime.now(timezone.utc)
        self._health.last_error = None
        return True

    async def disconnect(self) -> None:
        self._health.connected = False
        self._health.state = CameraState.OFFLINE
        self._latest_frame = None

    def push_frame(self, jpeg_bytes: bytes, width: Optional[int] = None, height: Optional[int] = None) -> FrameData:
        now_utc = datetime.now(timezone.utc)
        now_mono = time.monotonic()
        if self._last_push_monotonic is not None and now_mono > self._last_push_monotonic:
            fps = 1.0 / (now_mono - self._last_push_monotonic)
            self._health.capture_fps = round(fps, 2)
        self._last_push_monotonic = now_mono
        self._frame_counter += 1
        frame = FrameData(
            frame_id=self._frame_counter,
            timestamp=now_utc,
            data=jpeg_bytes,
            width=width,
            height=height,
            encoding="jpeg",
            local_capture_timestamp=now_utc,
        )
        self._latest_frame = frame
        self._health.connected = True
        self._health.state = CameraState.ONLINE
        self._health.frames_captured = self._frame_counter
        self._health.last_frame_timestamp = now_utc
        if width and height:
            self._health.resolution = f"{width}x{height}"
        return frame

    async def get_health(self) -> CameraHealth:
        return self._health

    async def get_latest_frame(self) -> Optional[FrameData]:
        return self._latest_frame

    async def consume_latest_frame(self) -> Optional[FrameData]:
        return self._latest_frame

    async def get_latest_frame_metadata(self) -> Optional[dict]:
        if not self._latest_frame:
            return None
        return {
            "frame_id": self._latest_frame.frame_id,
            "timestamp": self._latest_frame.timestamp.isoformat(),
            "width": self._latest_frame.width,
            "height": self._latest_frame.height,
            "encoding": self._latest_frame.encoding,
            "frame_age_ms": 0.0,
            "queue_latency_ms": 0.0,
            "processing_latency_ms": 0.0,
        }

    async def get_diagnostics(self) -> dict:
        return {
            "camera_id": self.config.camera_id,
            "state": self._health.state.value,
            "connected": self._health.connected,
            "capture_fps": self._health.capture_fps,
            "frames_captured": self._health.frames_captured,
            "backend": "browser",
        }
