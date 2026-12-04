"""Framework-neutral multi-person tracking from detector bounding boxes."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Optional, Sequence

from app.detection_types import BoundingBox


@dataclass
class TrackState:
    """Observable lifecycle state for one tracked person."""

    track_id: int
    bounding_box: BoundingBox
    first_seen: datetime
    last_seen: datetime
    confidence: float
    current_status: str = "active"
    recognition_status: str = "not_started"
    missed_frames: int = 0

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["first_seen"] = self.first_seen.isoformat()
        payload["last_seen"] = self.last_seen.isoformat()
        return payload


@dataclass
class _Track:
    state: TrackState
    velocity_x: float = 0.0
    velocity_y: float = 0.0


class MultiPersonTracker:
    """Lightweight online tracker with bounded lifecycle memory.

    Matching is global greedy IoU association with motion prediction. The
    tracker consumes detector output only and has no recognition dependency.
    """

    def __init__(self, iou_threshold: float = 0.3, max_missed_frames: int = 10, max_distance: float = 120.0):
        if not 0 <= iou_threshold <= 1:
            raise ValueError("iou_threshold must be between 0 and 1")
        self.iou_threshold = iou_threshold
        self.max_missed_frames = max(1, max_missed_frames)
        self.max_distance = max(1.0, max_distance)
        self._tracks: dict[int, _Track] = {}
        self._next_id = 1

    def update(self, detections: Sequence[BoundingBox], timestamp: Optional[datetime] = None) -> list[TrackState]:
        now = timestamp or datetime.now(timezone.utc)
        candidates = set(self._tracks)
        assignments: list[tuple[int, BoundingBox]] = []

        # Greedy best-match association avoids assigning one detection twice.
        for detection in sorted(detections, key=lambda item: item.confidence, reverse=True):
            best_id = None
            best_score = 0.0
            for track_id in candidates:
                track = self._tracks[track_id]
                predicted = self._predicted_box(track.state.bounding_box, track.velocity_x, track.velocity_y)
                pred_center = self._center(predicted)
                det_center = self._center(detection)
                distance = ((det_center[0] - pred_center[0]) ** 2 + (det_center[1] - pred_center[1]) ** 2) ** 0.5
                if distance > self.max_distance:
                    continue
                score = self._iou(predicted, detection)
                if score >= self.iou_threshold and score > best_score:
                    best_id, best_score = track_id, score
            if best_id is not None:
                candidates.remove(best_id)
                assignments.append((best_id, detection))
            else:
                assignments.append((self._next_id, detection))
                self._next_id += 1

        assigned_ids = set()
        for track_id, detection in assignments:
            assigned_ids.add(track_id)
            if track_id not in self._tracks:
                self._tracks[track_id] = _Track(TrackState(track_id, detection, now, now, detection.confidence))
                continue
            track = self._tracks[track_id]
            previous = track.state.bounding_box
            old_center = self._center(previous)
            new_center = self._center(detection)
            steps = track.state.missed_frames + 1
            track.velocity_x = (new_center[0] - old_center[0]) / steps
            track.velocity_y = (new_center[1] - old_center[1]) / steps
            track.state.bounding_box = detection
            track.state.last_seen = now
            track.state.confidence = detection.confidence
            track.state.current_status = "active"
            track.state.missed_frames = 0

        for track_id in list(self._tracks):
            if track_id in assigned_ids:
                continue
            track = self._tracks[track_id]
            track.state.missed_frames += 1
            track.velocity_x *= 0.8
            track.velocity_y *= 0.8
            track.state.current_status = "lost" if track.state.missed_frames <= self.max_missed_frames else "removed"
            if track.state.current_status == "removed":
                del self._tracks[track_id]

        return self.active_tracks(include_lost=True)

    def active_tracks(self, include_lost: bool = False) -> list[TrackState]:
        statuses = {"active", "lost"} if include_lost else {"active"}
        return [track.state for track in self._tracks.values() if track.state.current_status in statuses]

    def reset(self) -> None:
        self._tracks.clear()

    @staticmethod
    def _center(box: BoundingBox) -> tuple[float, float]:
        return ((box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2)

    @classmethod
    def _predicted_box(cls, box: BoundingBox, velocity_x: float, velocity_y: float) -> BoundingBox:
        return BoundingBox(
            int(box.x1 + velocity_x), int(box.y1 + velocity_y),
            int(box.x2 + velocity_x), int(box.y2 + velocity_y), box.confidence, box.label,
        )

    @staticmethod
    def _iou(first: BoundingBox, second: BoundingBox) -> float:
        left, top = max(first.x1, second.x1), max(first.y1, second.y1)
        right, bottom = min(first.x2, second.x2), min(first.y2, second.y2)
        intersection = max(0, right - left) * max(0, bottom - top)
        first_area = max(0, first.x2 - first.x1) * max(0, first.y2 - first.y1)
        second_area = max(0, second.x2 - second.x1) * max(0, second.y2 - second.y1)
        union = first_area + second_area - intersection
        return intersection / union if union else 0.0
