"""Camera-agnostic face detection, quality checks, embeddings, and recognition."""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from app.config import read_secret
from threading import Lock
from typing import Optional, Sequence

import cv2
import numpy as np

from app.detection_types import BoundingBox


@dataclass
class FaceQuality:
    passed: bool
    blur_score: float
    face_size: int
    lighting_score: float
    angle_degrees: Optional[float] = None
    occlusion_score: float = 0.0
    reasons: list[str] = field(default_factory=list)


@dataclass
class DetectedFace:
    bounding_box: BoundingBox
    landmarks: Optional[np.ndarray] = None
    quality: Optional[FaceQuality] = None


@dataclass(frozen=True)
class RosterEmbedding:
    student_id: int
    embedding: np.ndarray


@dataclass
class RecognitionResult:
    track_id: int
    student_id: Optional[int]
    confidence: float
    similarity: float
    status: str
    quality: Optional[FaceQuality]
    timestamp: datetime
    cached: bool = False

    def to_dict(self) -> dict:
        result = {
            "track_id": self.track_id,
            "student_id": self.student_id,
            "confidence": self.confidence,
            "similarity": self.similarity,
            "status": self.status,
            "cached": self.cached,
            "timestamp": self.timestamp.isoformat(),
        }
        if self.quality:
            result["quality"] = {
                "passed": self.quality.passed,
                "blur_score": self.quality.blur_score,
                "face_size": self.quality.face_size,
                "lighting_score": self.quality.lighting_score,
                "angle_degrees": self.quality.angle_degrees,
                "occlusion_score": self.quality.occlusion_score,
                "reasons": self.quality.reasons,
            }
        return result


class FaceDetector(ABC):
    @abstractmethod
    def detect(self, image: np.ndarray) -> list[DetectedFace]:
        raise NotImplementedError


class OpenCVFaceDetector(FaceDetector):
    """Portable detector adapter; replace with a production landmark detector."""

    def __init__(self, cascade_path: Optional[str] = None):
        path = cascade_path or cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        self._cascade = cv2.CascadeClassifier(path)
        if self._cascade.empty():
            raise RuntimeError(f"Unable to load face detector: {path}")

    def detect(self, image: np.ndarray) -> list[DetectedFace]:
        if image is None or image.size == 0:
            return []
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
        faces = self._cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
        return [DetectedFace(BoundingBox(int(x), int(y), int(x + width), int(y + height), 1.0, "face")) for x, y, width, height in faces]


class FaceEmbeddingModel(ABC):
    name = "unknown"

    @abstractmethod
    def embed(self, aligned_faces: Sequence[np.ndarray]) -> list[np.ndarray]:
        raise NotImplementedError


class InsightFaceEmbeddingModel(FaceEmbeddingModel):
    """Optional InsightFace adapter; framework-specific code stays here."""

    name = "insightface"

    def __init__(self, model_name: str = "buffalo_l", providers: Optional[list[str]] = None):
        try:
            from insightface.app import FaceAnalysis
            import onnxruntime
        except ImportError as exc:
            raise RuntimeError("Install insightface and onnxruntime to use this embedding model") from exc
        available = onnxruntime.get_available_providers()
        selected = providers or [
            provider for provider in ("CUDAExecutionProvider", "CPUExecutionProvider")
            if provider in available
        ]
        self._app = FaceAnalysis(name=model_name, providers=selected)
        self._app.prepare(ctx_id=0 if "CUDAExecutionProvider" in selected else -1)

    def embed(self, aligned_faces: Sequence[np.ndarray]) -> list[np.ndarray]:
        result = []
        for image in aligned_faces:
            faces = self._app.get(image)
            if not faces and image is not None and image.size:
                padded = cv2.copyMakeBorder(image, 48, 48, 48, 48, cv2.BORDER_CONSTANT)
                faces = self._app.get(padded)
            if not faces:
                result.append(np.array([], dtype=np.float32))
            else:
                vector = np.asarray(faces[0].embedding, dtype=np.float32)
                result.append(vector / max(np.linalg.norm(vector), 1e-12))
        return result


class FaceQualityChecker:
    def __init__(self, min_face_size: int = 64, min_blur_score: float = 60.0, min_lighting: float = 35.0, max_angle_degrees: float = 35.0, max_occlusion_score: float = 0.6):
        self.min_face_size = min_face_size
        self.min_blur_score = min_blur_score
        self.min_lighting = min_lighting
        self.max_angle_degrees = max_angle_degrees
        self.max_occlusion_score = max_occlusion_score

    def check(self, face_image: np.ndarray, detected: DetectedFace) -> FaceQuality:
        if face_image is None or face_image.size == 0:
            return FaceQuality(False, 0.0, 0, 0.0, 0.0, 0.0, ["insufficient_face_size"])
        gray = cv2.cvtColor(face_image, cv2.COLOR_BGR2GRAY) if len(face_image.shape) == 3 else face_image
        blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        lighting = float(np.mean(gray))
        size = min(face_image.shape[:2]) if face_image.size else 0
        angle = self._estimate_angle(detected.landmarks)
        occlusion = float(getattr(detected, "occlusion_score", 0.0))
        reasons = []
        if blur < self.min_blur_score:
            reasons.append("blur")
        if size < self.min_face_size:
            reasons.append("insufficient_face_size")
        if lighting < self.min_lighting or lighting > 235:
            reasons.append("poor_lighting")
        if angle is not None and abs(angle) > self.max_angle_degrees:
            reasons.append("extreme_angle")
        if occlusion > self.max_occlusion_score:
            reasons.append("occlusion")
        return FaceQuality(not reasons, blur, size, lighting, angle, occlusion, reasons)

    @staticmethod
    def _estimate_angle(landmarks: Optional[np.ndarray]) -> Optional[float]:
        if landmarks is None or len(landmarks) < 2:
            return None
        left, right = landmarks[0], landmarks[1]
        return float(np.degrees(np.arctan2(right[1] - left[1], right[0] - left[0])))


class EmbeddingCipher:
    """Encrypt embeddings before persistence; key must be supplied outside source code."""

    def __init__(self, key: Optional[str] = None):
        try:
            from cryptography.fernet import Fernet
        except ImportError as exc:
            raise RuntimeError("Install cryptography for secure embedding storage") from exc
        local_key = Path(__file__).resolve().parents[2] / "secrets" / "face_embedding_key"
        raw_key = key or read_secret("FACE_EMBEDDING_KEY")
        if not raw_key and os.getenv("ENVIRONMENT", "development") == "development" and local_key.is_file():
            raw_key = local_key.read_text(encoding="utf-8").strip()
        if not raw_key:
            raise ValueError("FACE_EMBEDDING_KEY is required")
        self._fernet = Fernet(raw_key.encode())

    def encrypt(self, embedding: np.ndarray) -> str:
        payload = embedding.astype(np.float32).tobytes()
        return self._fernet.encrypt(payload).decode()

    def decrypt(self, encrypted: str, dimensions: int) -> np.ndarray:
        payload = self._fernet.decrypt(encrypted.encode())
        return np.frombuffer(payload, dtype=np.float32, count=dimensions)


class LocalFaceModel:
    """Detect, align, and embed faces with the bundled OpenCV models."""

    name = "opencv-sface-int8"

    def __init__(self):
        directory = Path(__file__).resolve().parents[1] / "face_models"
        try:
            self.detector = cv2.FaceDetectorYN.create(
                str(directory / "face_detection_yunet_2023mar.onnx"), "", (320, 320), 0.88,
            )
            self.recognizer = cv2.FaceRecognizerSF.create(
                str(directory / "face_recognition_sface_2021dec_int8.onnx"), "",
            )
        except cv2.error as exc:
            raise RuntimeError("The bundled face-recognition models could not be loaded.") from exc
        self.lock = Lock()

    def embeddings(self, image: np.ndarray, *, enrollment: bool = False) -> list[np.ndarray]:
        height, width = image.shape[:2]
        if max(height, width) > 960:
            scale = 960 / max(height, width)
            image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
        with self.lock:
            self.detector.setInputSize((image.shape[1], image.shape[0]))
            _, faces = self.detector.detect(image)
            if enrollment and (faces is None or len(faces) != 1):
                raise ValueError("Choose a clear photo of exactly one front-facing person.")
            vectors = []
            for face in faces if faces is not None else ():
                if min(face[2:4]) < 50:
                    continue
                aligned = self.recognizer.alignCrop(image, face)
                vector = self.recognizer.feature(aligned).reshape(-1)
                length = float(np.linalg.norm(vector))
                if length > 0:
                    vectors.append(vector.copy() / length)
            if enrollment and not vectors:
                raise ValueError("The face is too small. Use a closer, well-lit photo.")
            return vectors


@lru_cache(maxsize=1)
def get_local_face_model() -> LocalFaceModel:
    return LocalFaceModel()


class YuNetFaceDetector(FaceDetector):
    """Landmark-aware face detector backed by the bundled YuNet ONNX model."""

    def __init__(self, model: Optional[LocalFaceModel] = None):
        self._model = model or get_local_face_model()

    def detect(self, image: np.ndarray) -> list[DetectedFace]:
        if image is None or image.size == 0:
            return []
        height, width = image.shape[:2]
        with self._model.lock:
            self._model.detector.setInputSize((width, height))
            _, faces = self._model.detector.detect(image)
        detected: list[DetectedFace] = []
        for face in faces if faces is not None else ():
            x, y, w, h = int(face[0]), int(face[1]), int(face[2]), int(face[3])
            score = float(face[14]) if len(face) > 14 else 1.0
            landmarks = tuple((float(face[i]), float(face[i + 1])) for i in range(4, 14, 2))
            detected.append(DetectedFace(BoundingBox(x, y, x + w, y + h, score, "face"), landmarks=landmarks))
        return detected


class LocalFaceEmbeddingAdapter(FaceEmbeddingModel):
    """Adapter exposing bundled SFace recognizer via the FaceEmbeddingModel interface."""

    name = LocalFaceModel.name

    def __init__(self, model: Optional[LocalFaceModel] = None):
        self._model = model or get_local_face_model()

    def embed(self, aligned_faces: Sequence[np.ndarray]) -> list[np.ndarray]:
        result = []
        for face in aligned_faces:
            if face is None or not face.size:
                result.append(np.array([], dtype=np.float32))
                continue
            with self._model.lock:
                h, w = face.shape[:2]
                self._model.detector.setInputSize((w, h))
                _, faces = self._model.detector.detect(face)
                if faces is not None and len(faces) > 0:
                    aligned = self._model.recognizer.alignCrop(face, faces[0])
                else:
                    aligned = cv2.resize(face, (112, 112), interpolation=cv2.INTER_AREA) if (h, w) != (112, 112) else face
                vector = self._model.recognizer.feature(aligned).reshape(-1)
            norm = float(np.linalg.norm(vector))
            result.append((vector.copy() / norm).astype(np.float32) if norm > 0 else np.array([], dtype=np.float32))
        return result


class FaceRecognitionService:
    """Roster-scoped, cached, temporally confirmed recognition."""

    def __init__(self, detector: FaceDetector, embedding_model: FaceEmbeddingModel, quality_checker: Optional[FaceQualityChecker] = None, similarity_threshold: float = 0.55, confirmation_frames: int = 3, recognition_interval_seconds: float = 0.5, cache_ttl_seconds: float = 5.0):
        if not 0 < similarity_threshold <= 1:
            raise ValueError("similarity_threshold must be between 0 and 1")
        self.detector = detector
        self.embedding_model = embedding_model
        self.quality_checker = quality_checker or FaceQualityChecker()
        self.similarity_threshold = similarity_threshold
        self.confirmation_frames = max(2, confirmation_frames)
        self.recognition_interval_seconds = max(0.0, recognition_interval_seconds)
        self.cache_ttl_seconds = max(0.1, cache_ttl_seconds)
        self._cache: dict[int, tuple[float, RecognitionResult]] = {}
        self._evidence: dict[int, list[tuple[datetime, Optional[int], float]]] = {}

    def recognize(self, image: np.ndarray, track_id: int, person_box: BoundingBox, roster: Sequence[RosterEmbedding], now: Optional[datetime] = None) -> RecognitionResult:
        current = now or datetime.now(timezone.utc)
        cached = self._cache.get(track_id)
        monotonic_now = time.monotonic()
        if cached and monotonic_now - cached[0] < self.recognition_interval_seconds:
            result = cached[1]
            return RecognitionResult(result.track_id, result.student_id, result.confidence, result.similarity, result.status, result.quality, current, True)

        crop = self._crop(image, person_box)
        if crop is None:
            return self._store(track_id, RecognitionResult(track_id, None, 0.0, 0.0, "unknown", None, current))
        detected_faces = self.detector.detect(crop)
        if not detected_faces:
            return self._store(track_id, RecognitionResult(track_id, None, 0.0, 0.0, "unknown", None, current))
        face = max(detected_faces, key=lambda item: item.bounding_box.x2 - item.bounding_box.x1)
        face_crop = self._crop(crop, face.bounding_box)
        if face_crop is None:
            return self._store(track_id, RecognitionResult(track_id, None, 0.0, 0.0, "quality_rejected", None, current))
        quality = self.quality_checker.check(face_crop, face)
        if not quality.passed:
            return self._store(track_id, RecognitionResult(track_id, None, 0.0, 0.0, "quality_rejected", quality, current))
        aligned = cv2.resize(face_crop, (112, 112), interpolation=cv2.INTER_AREA)
        vectors = self.embedding_model.embed([aligned])
        if not vectors or not vectors[0].size or not roster:
            return self._store(track_id, RecognitionResult(track_id, None, 0.0, 0.0, "unknown", quality, current))
        vector = vectors[0] / max(np.linalg.norm(vectors[0]), 1e-12)
        similarities = [(entry.student_id, self._similarity(vector, entry.embedding)) for entry in roster]
        student_id, similarity = max(similarities, key=lambda item: item[1])
        candidate = student_id if similarity >= self.similarity_threshold else None
        evidence = [(seen_at, identity, score) for seen_at, identity, score in self._evidence.get(track_id, []) if (current - seen_at).total_seconds() <= self.cache_ttl_seconds]
        evidence.append((current, candidate, similarity))
        evidence = evidence[-self.confirmation_frames:]
        self._evidence[track_id] = evidence
        stable = len(evidence) >= self.confirmation_frames and candidate is not None and all(identity == candidate for _, identity, _ in evidence)
        status = "confirmed" if stable else ("candidate" if candidate is not None else "unknown")
        result = RecognitionResult(track_id, candidate if stable else None, float(similarity), float(similarity), status, quality, current)
        return self._store(track_id, result)

    def expire(self) -> None:
        now = time.monotonic()
        self._cache = {track_id: item for track_id, item in self._cache.items() if now - item[0] < self.cache_ttl_seconds}
        current_utc = datetime.now(timezone.utc)
        self._evidence = {
            track_id: [
                entry for entry in entries
                if (current_utc - (entry[0] if entry[0].tzinfo else entry[0].replace(tzinfo=timezone.utc))).total_seconds() <= self.cache_ttl_seconds
            ]
            for track_id, entries in self._evidence.items()
        }
        self._evidence = {track_id: entries for track_id, entries in self._evidence.items() if entries}

    def _store(self, track_id: int, result: RecognitionResult) -> RecognitionResult:
        self._cache[track_id] = (time.monotonic(), result)
        return result

    @staticmethod
    def _similarity(first: np.ndarray, second: np.ndarray) -> float:
        normalized = second / max(np.linalg.norm(second), 1e-12)
        return float(np.dot(first, normalized))

    @staticmethod
    def _crop(image: np.ndarray, box: BoundingBox) -> Optional[np.ndarray]:
        height, width = image.shape[:2]
        x1, y1 = max(0, box.x1), max(0, box.y1)
        x2, y2 = min(width, box.x2), min(height, box.y2)
        return image[y1:y2, x1:x2].copy() if x2 > x1 and y2 > y1 else None

    @staticmethod
    def _align(image: np.ndarray, face: DetectedFace, size: int = 112) -> np.ndarray:
        # Landmark-aware affine alignment can be supplied by a detector adapter.
        crop = FaceRecognitionService._crop(image, face.bounding_box)
        return cv2.resize(crop if crop is not None else image, (size, size), interpolation=cv2.INTER_AREA)
