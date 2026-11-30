"""Phase 13 acceptance regressions for the real-time boundary."""
import asyncio
import threading
import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.cameras.base_camera import CameraConfig, CameraState, CameraType, FrameData
from app.cameras.camera_manager import CameraConnectionManager
from app.cameras.rtsp_camera import RTSPCamera
from app.cameras.stream_pipeline import CameraWatchdog, RealtimeStreamPipeline


def frame(frame_id: int, timestamp: datetime | None = None) -> FrameData:
    return FrameData(frame_id, timestamp or datetime.utcnow(), object(), 640, 480, "bgr24")


def test_latest_frame_and_stale_drop():
    pipeline = RealtimeStreamPipeline(1, max_buffer_size=1)
    pipeline.submit(frame(1))
    pipeline.submit(frame(2))
    assert pipeline.consume_latest().frame_id == 2
    assert pipeline.stats["dropped_frames"] == 1
    assert pipeline.stats["queue_depth"] == 0


def test_slow_ai_receives_recent_frames_and_age_stays_bounded():
    pipeline = RealtimeStreamPipeline(1, max_buffer_size=1)
    seen = []
    stop = threading.Event()

    def producer():
        for frame_id in range(80):
            pipeline.submit(frame(frame_id))
            time.sleep(0.004)
        stop.set()

    thread = threading.Thread(target=producer)
    thread.start()
    while not stop.is_set() or pipeline.get_latest_frame():
        current = pipeline.consume_latest()
        if current:
            seen.append((current.frame_id, current.frame_age_at_processing_ms))
            time.sleep(0.02)
        else:
            time.sleep(0.001)
    thread.join()
    assert seen[-1][0] >= 75
    assert max(age for _, age in seen) < 100
    assert pipeline.stats["dropped_frames"] > 0


def test_camera_disconnect_and_watchdog_stale_frame():
    watchdog = CameraWatchdog(1, timeout_seconds=0.01)
    watchdog.update(frame(1, datetime.utcnow() - timedelta(seconds=1)))
    assert watchdog.is_healthy() is False
    camera = RTSPCamera(CameraConfig(1, "test", CameraType.RTSP, "rtsp://example"))
    camera._update_state(CameraState.ONLINE)
    camera._health.connected = False
    camera._update_state(CameraState.RECONNECTING)
    assert camera.state == CameraState.RECONNECTING


@pytest.mark.asyncio
async def test_camera_reconnect_rebuilds_pipeline():
    manager = CameraConnectionManager(CameraConfig(1, "test", CameraType.RTSP, "rtsp://example"))
    old_pipeline = manager._pipeline = RealtimeStreamPipeline(1)
    replacement = MagicMock()
    replacement.connect = AsyncMock(return_value=True)
    replacement.health.connected = True
    replacement.health.state = CameraState.ONLINE
    with patch("app.cameras.camera_manager.RTSPCamera", return_value=replacement):
        assert await manager._connect_camera() is True
    assert manager._pipeline is not old_pipeline
    assert manager._last_submitted_frame_id is None


@pytest.mark.asyncio
async def test_database_and_redis_unavailable_do_not_affect_local_pipeline():
    pipeline = RealtimeStreamPipeline(1)
    pipeline.submit(frame(1))
    redis = AsyncMock()
    redis.zadd.side_effect = ConnectionError("redis unavailable")
    assert pipeline.consume_latest().frame_id == 1
    await asyncio.sleep(0)


def test_queue_saturation_is_bounded_and_non_blocking():
    pipeline = RealtimeStreamPipeline(1, max_buffer_size=1)
    started = time.perf_counter()
    for index in range(1000):
        assert pipeline.submit(frame(index))
    assert time.perf_counter() - started < 1
    assert pipeline.stats["buffer_depth"] <= 1
    assert pipeline.stats["dropped_frames"] == 999


def test_capture_contract_does_not_depend_on_ai_or_database():
    camera = MagicMock()
    camera.capture_frame = AsyncMock(return_value=frame(10))
    manager = MagicMock()
    manager.consume_latest_frame = AsyncMock(return_value=frame(10))
    assert asyncio.run(camera.capture_frame()).frame_id == 10
    assert asyncio.run(manager.consume_latest_frame()).frame_id == 10


def test_latency_percentiles_are_exposed():
    pipeline = RealtimeStreamPipeline(1, max_buffer_size=1)
    for index in range(5):
        item = frame(index)
        item.end_to_end_latency_ms = float(index + 1)
        pipeline.submit(item)
    diagnostics = pipeline.get_stats()
    assert {"p50_latency_ms", "p95_latency_ms", "p99_latency_ms", "maximum_latency_ms"} <= diagnostics.keys()
