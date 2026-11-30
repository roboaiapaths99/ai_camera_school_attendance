"""Focused tests for the independent real-time detection consumer."""
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import cv2
import numpy as np
import pytest

from app.cameras.base_camera import FrameData
from app.detection_engine import BoundingBox, PersonDetectionModel, RealTimeDetectionWorker
from app.face_recognition import RecognitionResult, RosterEmbedding


class FakeModel(PersonDetectionModel):
    device = "cpu"

    def infer(self, images, confidence_threshold):
        assert len(images) == 1
        return [[BoundingBox(1, 2, 10, 20, confidence_threshold), BoundingBox(20, 2, 30, 20, 0.9)]]


class FakeFaceRecognizer:
    def recognize(self, image, track_id, person_box, roster):
        return RecognitionResult(
            track_id=track_id,
            student_id=42,
            confidence=0.99,
            similarity=0.99,
            status="confirmed",
            quality=None,
            timestamp=datetime.now(),
        )


def encoded_frame(frame_id: int) -> FrameData:
    image = np.zeros((40, 40, 3), dtype=np.uint8)
    _, buffer = cv2.imencode(".jpg", image)
    return FrameData(frame_id, datetime.utcnow(), buffer.tobytes(), 40, 40, "jpeg")


@pytest.mark.asyncio
async def test_worker_consumes_latest_frame_and_supports_multiple_people():
    manager = MagicMock(spec=["consume_latest_frame"])
    manager.consume_latest_frame = AsyncMock(side_effect=[encoded_frame(2), None])
    worker = RealTimeDetectionWorker(manager, FakeModel(), confidence_threshold=0.6, debug_overlay=True)

    worker._task = __import__("asyncio").create_task(worker._run())
    await __import__("asyncio").sleep(0.1)
    await worker.stop()

    assert worker.latest_result.frame_id == 2
    assert len(worker.latest_result.detections) == 2
    assert worker.latest_result.debug_frame
    assert worker.metrics.frames_processed == 1
    assert worker.metrics.cpu_processing_ms >= 0


@pytest.mark.asyncio
async def test_worker_emits_confirmed_enrolled_student_names():
    manager = MagicMock(spec=["consume_latest_frame"])
    manager.consume_latest_frame = AsyncMock(side_effect=[encoded_frame(3), None])
    roster = [RosterEmbedding(42, np.array([1.0, 0.0], dtype=np.float32))]
    worker = RealTimeDetectionWorker(
        manager,
        FakeModel(),
        face_recognizer=FakeFaceRecognizer(),
        face_roster=roster,
        student_names={42: "Ada Lovelace"},
    )

    worker._task = __import__("asyncio").create_task(worker._run())
    await __import__("asyncio").sleep(0.1)
    await worker.stop()

    assert len(worker.latest_recognitions) == 2
    assert all(item["student_name"] == "Ada Lovelace" for item in worker.latest_recognitions)
