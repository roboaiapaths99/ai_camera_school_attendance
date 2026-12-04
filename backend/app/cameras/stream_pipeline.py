"""Realtime video pipeline with bounded latest-frame semantics.

The pipeline intentionally prefers dropping stale frames over allowing a
continuously increasing backlog. This keeps capture and AI inference near
real-time even if the AI consumer is slower than the camera.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import threading
import time
from typing import Deque, Dict, Optional

from app.cameras.base_camera import FrameData


@dataclass
class LatencySampleWindow:
    """Rolling samples for latency metrics."""

    capture: Deque[float] = field(default_factory=lambda: deque(maxlen=120))
    decode: Deque[float] = field(default_factory=lambda: deque(maxlen=120))
    queue: Deque[float] = field(default_factory=lambda: deque(maxlen=120))
    processing: Deque[float] = field(default_factory=lambda: deque(maxlen=120))
    end_to_end: Deque[float] = field(default_factory=lambda: deque(maxlen=120))


class RealtimeStreamPipeline:
    """Bounded, latest-frame pipeline for camera feeds.

    Design goals:
    - capture and decode are independent from AI consumption
    - only the newest frame is kept in the active queue
    - stale frames are dropped when the consumer cannot keep up
    - queue depth is bounded and cannot grow without limit
    - latency metrics are tracked per frame and exposed for diagnostics
    """

    def __init__(
        self,
        camera_id: int,
        max_buffer_size: int = 1,
        target_processing_fps: float = 8.0,
        frame_drop_policy: str = "latest",
        reconnect_timeout_seconds: float = 30.0,
        read_timeout_seconds: float = 30.0,
    ):
        self.camera_id = camera_id
        self.max_buffer_size = max(max_buffer_size, 1)
        self.target_processing_fps = float(target_processing_fps)
        self.frame_drop_policy = frame_drop_policy
        self.reconnect_timeout_seconds = float(reconnect_timeout_seconds)
        self.read_timeout_seconds = float(read_timeout_seconds)

        self._lock = threading.Lock()
        self._queue: Deque[FrameData] = deque(maxlen=self.max_buffer_size)
        self._latest_frame: Optional[FrameData] = None
        self._latency_samples = LatencySampleWindow()
        self._stats: Dict[str, float | int | str | bool | None] = {
            "camera_id": camera_id,
            "buffer_depth": 0,
            "dropped_frames": 0,
            "processed_frames": 0,
            "total_frames_received": 0,
            "latest_frame_age_ms": 0.0,
            "capture_latency_ms": 0.0,
            "decode_latency_ms": 0.0,
            "queue_latency_ms": 0.0,
            "processing_latency_ms": 0.0,
            "end_to_end_latency_ms": 0.0,
            "target_processing_fps": self.target_processing_fps,
            "max_buffer_size": self.max_buffer_size,
            "frame_drop_policy": self.frame_drop_policy,
            "current_processing_fps": 0.0,
            "last_frame_id": None,
            "watchdog_ok": True,
        }
        self._last_processing_time: Optional[float] = None

    @staticmethod
    def _calculate_age_ms(frame_timestamp: datetime) -> float:
        return max(0.0, (datetime.utcnow() - frame_timestamp).total_seconds() * 1000.0)

    def _average(self, samples: Deque[float]) -> float:
        if not samples:
            return 0.0
        return sum(samples) / len(samples)

    def _record_latency(self, frame: FrameData) -> None:
        for field_name, value in (
            ("capture_latency_ms", frame.capture_latency_ms),
            ("decode_latency_ms", frame.decode_latency_ms),
            ("queue_latency_ms", frame.queue_latency_ms),
            ("processing_latency_ms", frame.processing_latency_ms),
            ("end_to_end_latency_ms", frame.end_to_end_latency_ms),
        ):
            if value is None:
                continue
            sample_bucket = getattr(self._latency_samples, field_name.replace("_latency_ms", ""))
            sample_bucket.append(float(value))

        self._stats["capture_latency_ms"] = self._average(self._latency_samples.capture)
        self._stats["decode_latency_ms"] = self._average(self._latency_samples.decode)
        self._stats["queue_latency_ms"] = self._average(self._latency_samples.queue)
        self._stats["processing_latency_ms"] = self._average(self._latency_samples.processing)
        self._stats["end_to_end_latency_ms"] = self._average(self._latency_samples.end_to_end)

    def submit(self, frame: Optional[FrameData]) -> bool:
        """Submit a newly captured or decoded frame.

        If the queue is full, the oldest stale frame is dropped to keep the queue
        shallow and bounded. This is the preferred trade-off over increasing
        queue delay.
        """
        if frame is None:
            return False

        with self._lock:
            if len(self._queue) >= self.max_buffer_size:
                dropped = len(self._queue) - self.max_buffer_size + 1
                self._queue.popleft()
                self._stats["dropped_frames"] = int(self._stats["dropped_frames"]) + dropped
            self._queue.append(frame)
            self._latest_frame = frame
            self._stats["total_frames_received"] = int(self._stats["total_frames_received"]) + 1
            self._stats["last_frame_id"] = frame.frame_id
            self._stats["buffer_depth"] = len(self._queue)
            self._stats["latest_frame_age_ms"] = self._calculate_age_ms(frame.timestamp)
            self._record_latency(frame)
            return True

    def get_latest_frame(self) -> Optional[FrameData]:
        """Return the newest available frame without waiting."""
        with self._lock:
            if not self._queue:
                return None
            frame = self._queue[-1]
            self._stats["latest_frame_age_ms"] = self._calculate_age_ms(frame.timestamp)
            self._stats["buffer_depth"] = len(self._queue)
            return frame

    def consume_latest(self) -> Optional[FrameData]:
        """Fetch the newest frame for AI inference.

        The consumer always gets the newest available frame; stale work is dropped
        instead of processed out of order.
        """
        with self._lock:
            if not self._queue:
                return None

            frame = self._queue[-1]
            processing_start = datetime.utcnow()
            frame.processing_start_timestamp = processing_start
            frame.frame_age_at_processing_ms = max(0.0, (processing_start - (frame.local_capture_timestamp or frame.timestamp)).total_seconds() * 1000.0)
            frame.queue_latency_ms = frame.frame_age_at_processing_ms
            self._latency_samples.queue.append(frame.frame_age_at_processing_ms)
            self._latency_samples.end_to_end.append(frame.frame_age_at_processing_ms)
            self._stats["frame_age_at_processing_start_ms"] = frame.frame_age_at_processing_ms
            self._queue.clear()
            self._stats["processed_frames"] = int(self._stats["processed_frames"]) + 1
            self._stats["buffer_depth"] = 0

            if self._last_processing_time is not None:
                elapsed = time.monotonic() - self._last_processing_time
                if elapsed > 0:
                    self._stats["current_processing_fps"] = 1.0 / elapsed
            self._last_processing_time = time.monotonic()
            return frame

    def consume_latest_batch(self, batch_size: int) -> list[FrameData]:
        """Consume the newest bounded batch and discard older queued work."""
        with self._lock:
            if not self._queue:
                return []
            frames = list(self._queue)[-max(1, batch_size):]
            self._queue.clear()
            processing_start = datetime.utcnow()
            for frame in frames:
                frame.processing_start_timestamp = processing_start
                frame.frame_age_at_processing_ms = max(0.0, (processing_start - (frame.local_capture_timestamp or frame.timestamp)).total_seconds() * 1000.0)
                frame.queue_latency_ms = frame.frame_age_at_processing_ms
                self._latency_samples.queue.append(frame.frame_age_at_processing_ms)
                self._latency_samples.end_to_end.append(frame.frame_age_at_processing_ms)
            if frames:
                self._stats["frame_age_at_processing_start_ms"] = frames[-1].frame_age_at_processing_ms
            self._stats["processed_frames"] = int(self._stats["processed_frames"]) + len(frames)
            self._stats["buffer_depth"] = 0
            now_mono = time.monotonic()
            if self._last_processing_time is not None:
                elapsed = now_mono - self._last_processing_time
                if elapsed > 0:
                    self._stats["current_processing_fps"] = len(frames) / elapsed
            self._last_processing_time = now_mono
            return frames

    def mark_processed(self, frame: Optional[FrameData], processing_latency_ms: Optional[float] = None) -> Optional[FrameData]:
        """Record AI processing timing for a frame."""
        if frame is None:
            return None
        with self._lock:
            if processing_latency_ms is not None:
                self._latency_samples.processing.append(float(processing_latency_ms))
                self._stats["processing_latency_ms"] = self._average(self._latency_samples.processing)
            return frame

    @property
    def stats(self) -> Dict[str, float | int | str | bool | None]:
        """Convenience accessor for pipeline diagnostics."""
        return self.get_stats()

    def get_stats(self) -> Dict[str, float | int | str | bool | None]:
        """Return diagnostic stats for the stream."""
        with self._lock:
            metrics = dict(self._stats)
            metrics["buffer_depth"] = len(self._queue)
            metrics["latest_frame_age_ms"] = self._calculate_age_ms(self._latest_frame.timestamp) if self._latest_frame else 0.0
            age = float(metrics["latest_frame_age_ms"])
            metrics["frame_age_status"] = "healthy" if age < 250 else "degraded" if age < 500 else "warning" if age <= 1000 else "critical"
            metrics["capture_latency_ms"] = self._average(self._latency_samples.capture)
            metrics["decode_latency_ms"] = self._average(self._latency_samples.decode)
            metrics["queue_latency_ms"] = self._average(self._latency_samples.queue)
            metrics["processing_latency_ms"] = self._average(self._latency_samples.processing)
            metrics["end_to_end_latency_ms"] = self._average(self._latency_samples.end_to_end)
            latency_samples = list(self._latency_samples.end_to_end)
            metrics["p50_latency_ms"] = self._percentile(latency_samples, 50)
            metrics["p95_latency_ms"] = self._percentile(latency_samples, 95)
            metrics["p99_latency_ms"] = self._percentile(latency_samples, 99)
            metrics["maximum_latency_ms"] = max(latency_samples) if latency_samples else 0.0
            metrics["processing_fps"] = metrics["current_processing_fps"]
            metrics["queue_depth"] = metrics["buffer_depth"]
            metrics["current_processing_fps"] = float(metrics.get("current_processing_fps", 0.0))
            return metrics

    @staticmethod
    def _percentile(values: list[float], percentile: int) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, round((percentile / 100) * (len(ordered) - 1)))]

    def diagnostics(self) -> Dict[str, object]:
        stats = self.get_stats()
        return {
            "camera_id": self.camera_id,
            "stream_status": "healthy" if stats.get("watchdog_ok", True) else "degraded",
            **stats,
        }


class CameraWatchdog:
    """Monitor stream health and flag stale or timed-out frames."""

    def __init__(self, camera_id: int, timeout_seconds: float = 30.0):
        self.camera_id = camera_id
        self.timeout_seconds = timeout_seconds
        self._last_frame_time: Optional[datetime] = None

    def update(self, frame: Optional[FrameData]) -> bool:
        if frame is None:
            return False
        self._last_frame_time = frame.timestamp
        return True

    def is_healthy(self) -> bool:
        if self._last_frame_time is None:
            return False
        age_ms = (datetime.utcnow() - self._last_frame_time).total_seconds() * 1000.0
        return age_ms <= self.timeout_seconds * 1000.0
