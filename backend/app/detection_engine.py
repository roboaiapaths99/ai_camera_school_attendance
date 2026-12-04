"""Framework-neutral real-time person detection."""
from __future__ import annotations

import asyncio
import os
import statistics
import time
from datetime import datetime, timezone
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import cv2
import numpy as np

from app.cameras.base_camera import FrameData
from app.detection_types import BoundingBox
from app.face_recognition import FaceRecognitionService, RosterEmbedding
from app.logging import get_logger
from app.tracking import MultiPersonTracker, TrackState

logger = get_logger(__name__)


@dataclass
class DetectionResult:
    """Model output and timing for one frame."""

    frame_id: int
    timestamp: float
    detections: list[BoundingBox] = field(default_factory=list)
    inference_latency_ms: float = 0.0
    processing_device: str = "cpu"
    debug_frame: Optional[bytes] = None


class PersonDetectionModel(ABC):
    """Replaceable model boundary; no framework types cross this interface."""

    device: str = "cpu"

    @abstractmethod
    def infer(self, images: Sequence[np.ndarray], confidence_threshold: float) -> list[list[BoundingBox]]:
        """Run batch inference and return one detection list per image."""
        raise NotImplementedError


class UltralyticsPersonModel(PersonDetectionModel):
    """YOLO adapter. Ultralytics remains isolated to this adapter."""

    def __init__(self, model_path: str = "yolo11n.pt", device: Optional[str] = None):
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise RuntimeError("Install ultralytics to use the YOLO person detector") from exc
        self.model = YOLO(model_path)
        requested = device or ("cuda:0" if self._cuda_available() else "cpu")
        self.device = requested if requested.startswith("cuda") and self._cuda_available() else "cpu"

    @staticmethod
    def _cuda_available() -> bool:
        try:
            import torch
            return bool(torch.cuda.is_available())
        except ImportError:
            return False

    def infer(self, images: Sequence[np.ndarray], confidence_threshold: float) -> list[list[BoundingBox]]:
        results = self.model.predict(
            source=list(images),
            conf=confidence_threshold,
            classes=[0],
            device=self.device,
            verbose=False,
        )
        output: list[list[BoundingBox]] = []
        for result in results:
            boxes: list[BoundingBox] = []
            if result.boxes is not None:
                for coordinates, confidence in zip(result.boxes.xyxy.tolist(), result.boxes.conf.tolist()):
                    x1, y1, x2, y2 = (int(value) for value in coordinates)
                    boxes.append(BoundingBox(x1, y1, x2, y2, float(confidence)))
            output.append(boxes)
        return output


def load_detection_model(model_path: Optional[str] = None, device: Optional[str] = None) -> PersonDetectionModel:
    """Load the configured adapter without coupling the application to one framework."""
    return UltralyticsPersonModel(model_path or os.getenv("PERSON_DETECTION_MODEL", "yolo11n.pt"), device or os.getenv("DETECTION_DEVICE"))


class DetectionMetrics:
    """Rolling runtime metrics for operations and benchmarking."""

    def __init__(self, sample_limit: int = 300):
        self._inference_times: list[float] = []
        self._end_to_end_times: list[float] = []
        self.frames_received = 0
        self.frames_processed = 0
        self.dropped_frames = 0
        self.device_processing_ms = 0.0
        self.cpu_processing_ms = 0.0
        self._sample_limit = sample_limit
        self._started = time.monotonic()

    def record(self, frame: FrameData, inference_ms: float, device: str) -> None:
        self.frames_processed += 1
        self._inference_times.append(inference_ms)
        ts = frame.timestamp if frame.timestamp.tzinfo else frame.timestamp.replace(tzinfo=timezone.utc)
        self._end_to_end_times.append(max(0.0, (time.time() - ts.timestamp()) * 1000))
        self._inference_times = self._inference_times[-self._sample_limit:]
        self._end_to_end_times = self._end_to_end_times[-self._sample_limit:]
        if device.startswith("cuda"):
            self.device_processing_ms += inference_ms
        else:
            self.cpu_processing_ms += inference_ms

    def to_dict(self) -> dict[str, Any]:
        elapsed = max(time.monotonic() - self._started, 0.001)
        return {
            "source_fps": self.frames_received / elapsed,
            "inference_fps": self.frames_processed / elapsed,
            "average_inference_time_ms": statistics.fmean(self._inference_times) if self._inference_times else 0.0,
            "p95_inference_time_ms": self._percentile(self._inference_times, 95),
            "dropped_frames": self.dropped_frames,
            "end_to_end_latency_ms": statistics.fmean(self._end_to_end_times) if self._end_to_end_times else 0.0,
            "gpu_processing_time_ms": self.device_processing_ms,
            "cpu_processing_time_ms": self.cpu_processing_ms,
            "frames_received": self.frames_received,
            "frames_processed": self.frames_processed,
        }

    @staticmethod
    def _percentile(values: list[float], percentile: int) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = min(len(ordered) - 1, max(0, round((percentile / 100) * (len(ordered) - 1))))
        return ordered[index]


class RealTimeDetectionWorker:
    """Non-blocking consumer that never controls or blocks camera capture."""

    def __init__(self, camera_manager: Any, model: PersonDetectionModel, confidence_threshold: float = 0.5, batch_size: int = 1, debug_overlay: bool = False, tracker: Optional[MultiPersonTracker] = None, face_recognizer: Optional[FaceRecognitionService] = None, face_roster: Sequence[RosterEmbedding] = (), student_names: Optional[dict[int, str]] = None):
        if not 0 < confidence_threshold <= 1:
            raise ValueError("confidence_threshold must be between 0 and 1")
        self.camera_manager = camera_manager
        self.model = model
        self.confidence_threshold = confidence_threshold
        self.batch_size = max(1, batch_size)
        self.debug_overlay = debug_overlay
        self.metrics = DetectionMetrics()
        self.latest_result: Optional[DetectionResult] = None
        self.tracker = tracker or MultiPersonTracker()
        self.latest_tracks: list[TrackState] = []
        self.last_error: Optional[str] = None
        self.face_recognizer = face_recognizer
        self.face_roster = list(face_roster)
        self.student_names = student_names or {}
        self.latest_recognitions: list[dict[str, Any]] = []
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    @staticmethod
    def _decode_frame(data: Any) -> Optional[np.ndarray]:
        if isinstance(data, np.ndarray):
            return data
        return cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if hasattr(self.camera_manager, "consume_latest_batch"):
                    frames = await self.camera_manager.consume_latest_batch(self.batch_size)
                else:
                    frame = await self.camera_manager.consume_latest_frame()
                    frames = [frame] if frame is not None else []
                if not frames:
                    await asyncio.sleep(0.005)
                    continue
                self.metrics.frames_received += len(frames)
                processing_start = datetime.now(timezone.utc)
                started = time.perf_counter()
                images = await asyncio.gather(*(asyncio.to_thread(self._decode_frame, frame.data) for frame in frames))
                valid = [(frame, image) for frame, image in zip(frames, images) if image is not None]
                self.metrics.dropped_frames += len(frames) - len(valid)
                if not valid:
                    continue
                try:
                    detections = await asyncio.to_thread(self.model.infer, [image for _, image in valid], self.confidence_threshold)
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                    logger.exception("Person detection inference failed")
                    await asyncio.sleep(0.5)
                    continue
                inference_ms = (time.perf_counter() - started) * 1000
                per_frame_inference_ms = inference_ms / len(valid)
                for idx, (frame, image) in enumerate(valid):
                    frame_dets = detections[idx] if idx < len(detections) else []
                    result = DetectionResult(frame.frame_id, time.time(), frame_dets, per_frame_inference_ms, self.model.device)
                    self.latest_tracks = self.tracker.update(
                        result.detections,
                        datetime.fromtimestamp(result.timestamp, tz=timezone.utc),
                    )
                    if idx == len(valid) - 1:
                        self.latest_recognitions = []
                        if self.face_recognizer and self.face_roster:
                            self.face_recognizer.expire()
                            for track in self.latest_tracks:
                                if track.current_status != "active":
                                    continue
                                recognized = await asyncio.to_thread(
                                    self.face_recognizer.recognize,
                                    image,
                                    track.track_id,
                                    track.bounding_box,
                                    self.face_roster,
                                )
                                track.recognition_status = recognized.status
                                if recognized.status == "confirmed" and recognized.student_id is not None:
                                    self.latest_recognitions.append({
                                        **recognized.to_dict(),
                                        "student_name": self.student_names.get(recognized.student_id, "Enrolled student"),
                                    })
                        if self.debug_overlay:
                            result.debug_frame = await asyncio.to_thread(self.draw_debug_overlay, image, result.detections)
                        self.latest_result = result
                        frame.processing_end_timestamp = datetime.now(timezone.utc)
                        frame.processing_start_timestamp = processing_start
                        frame.processing_latency_ms = inference_ms
                    self.metrics.record(frame, per_frame_inference_ms, self.model.device)
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = str(exc)
                logger.exception("Detection worker loop error")
                await asyncio.sleep(0.5)

    @staticmethod
    def draw_debug_overlay(image: np.ndarray, detections: Sequence[BoundingBox]) -> bytes:
        output = image.copy()
        for box in detections:
            cv2.rectangle(output, (box.x1, box.y1), (box.x2, box.y2), (0, 220, 0), 2)
            cv2.putText(output, f"person {box.confidence:.2f}", (box.x1, max(20, box.y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 220, 0), 2)
        encoded, buffer = cv2.imencode(".jpg", output)
        return buffer.tobytes() if encoded else b""
