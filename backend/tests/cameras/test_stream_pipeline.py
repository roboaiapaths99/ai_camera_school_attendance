from datetime import datetime, timedelta

from app.cameras.base_camera import CameraConfig, CameraType, FrameData
from app.cameras.stream_pipeline import RealtimeStreamPipeline


def make_frame(frame_id: int, timestamp: datetime) -> FrameData:
    return FrameData(
        frame_id=frame_id,
        timestamp=timestamp,
        data=b"frame-data",
        width=1920,
        height=1080,
        encoding="jpeg",
        processing_latency_ms=40.0,
        capture_latency_ms=15.0,
        decode_latency_ms=8.0,
        queue_latency_ms=5.0,
        end_to_end_latency_ms=68.0,
    )


def test_pipeline_keeps_only_latest_frame_when_consumer_is_slow():
    pipeline = RealtimeStreamPipeline(camera_id=9, max_buffer_size=3, target_processing_fps=8.0)

    now = datetime.utcnow()
    for i in range(1, 10):
        frame = make_frame(i, now + timedelta(milliseconds=i * 50))
        pipeline.submit(frame)

    latest = pipeline.get_latest_frame()
    assert latest is not None
    assert latest.frame_id == 9
    assert pipeline.stats["dropped_frames"] >= 1
    assert pipeline.stats["buffer_depth"] <= 3
    assert pipeline.stats["latest_frame_age_ms"] >= 0


def test_pipeline_records_latency_metrics():
    pipeline = RealtimeStreamPipeline(camera_id=9, max_buffer_size=3, target_processing_fps=8.0)
    frame = make_frame(1, datetime.utcnow())

    pipeline.submit(frame)
    latest = pipeline.get_latest_frame()

    assert latest is not None
    assert latest.capture_latency_ms == 15.0
    assert latest.decode_latency_ms == 8.0
    assert latest.queue_latency_ms == 5.0
    assert latest.processing_latency_ms == 40.0
    assert latest.end_to_end_latency_ms == 68.0
    assert "capture_latency_ms" in pipeline.stats
