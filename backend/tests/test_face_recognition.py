"""Face quality, roster matching, caching, and temporal confirmation tests."""
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np

from app.detection_types import BoundingBox
from app.face_recognition import (
    DetectedFace,
    FaceEmbeddingModel,
    FaceRecognitionService,
    FaceDetector,
    RosterEmbedding,
    EmbeddingCipher,
)


class FakeDetector(FaceDetector):
    def detect(self, image):
        return [DetectedFace(BoundingBox(10, 10, 110, 110, 1.0, "face"))]


class FakeEmbeddingModel(FaceEmbeddingModel):
    name = "test-model"

    def embed(self, aligned_faces):
        return [np.array([1.0, 0.0, 0.0], dtype=np.float32) for _ in aligned_faces]


def textured_image():
    image = np.zeros((160, 160, 3), dtype=np.uint8)
    for y in range(160):
        for x in range(160):
            image[y, x] = ((x * 7) % 255, (y * 5) % 255, ((x + y) * 3) % 255)
    return image


def test_temporal_confirmation_and_roster_scoping():
    service = FaceRecognitionService(FakeDetector(), FakeEmbeddingModel(), similarity_threshold=0.8, confirmation_frames=3, recognition_interval_seconds=0)
    roster = [RosterEmbedding(42, np.array([1.0, 0.0, 0.0], dtype=np.float32))]
    image = textured_image()
    box = BoundingBox(0, 0, 160, 160, 1.0)
    now = datetime.now(timezone.utc)

    results = [service.recognize(image, 9, box, roster, now + timedelta(seconds=i)) for i in range(3)]

    assert [result.status for result in results] == ["candidate", "candidate", "confirmed"]
    assert results[0].student_id is None
    assert results[-1].student_id == 42
    assert results[-1].quality.passed


def test_quality_rejects_small_blurry_face_before_embedding():
    service = FaceRecognitionService(FakeDetector(), FakeEmbeddingModel(), recognition_interval_seconds=0)
    roster = [RosterEmbedding(42, np.array([1.0, 0.0, 0.0], dtype=np.float32))]
    image = np.zeros((40, 40, 3), dtype=np.uint8)
    result = service.recognize(image, 1, BoundingBox(0, 0, 40, 40, 1.0), roster)

    assert result.status == "quality_rejected"
    assert "insufficient_face_size" in result.quality.reasons
    assert "blur" in result.quality.reasons


def test_embeddings_are_encrypted_at_rest():
    from cryptography.fernet import Fernet

    vector = np.array([0.1, 0.2, 0.3], dtype=np.float32)
    cipher = EmbeddingCipher(Fernet.generate_key().decode())
    encrypted = cipher.encrypt(vector)

    assert encrypted != vector.tobytes().decode("latin1")
    np.testing.assert_allclose(cipher.decrypt(encrypted, 3), vector)
