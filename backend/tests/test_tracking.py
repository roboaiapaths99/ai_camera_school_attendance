"""Track lifecycle and identity stability tests."""
from datetime import datetime, timedelta, timezone

from app.detection_types import BoundingBox
from app.tracking import MultiPersonTracker


def box(x: int, confidence: float = 0.9) -> BoundingBox:
    return BoundingBox(x, 10, x + 20, 60, confidence)


def test_multiple_people_keep_ids_across_motion_and_order_changes():
    tracker = MultiPersonTracker(iou_threshold=0.2, max_missed_frames=2)
    first = tracker.update([box(10), box(100)])
    ids_by_x = {track.bounding_box.x1: track.track_id for track in first}

    second = tracker.update([box(105), box(15)])

    assert {track.track_id for track in second} == set(ids_by_x.values())
    assert next(track for track in second if track.bounding_box.x1 == 15).track_id == ids_by_x[10]
    assert next(track for track in second if track.bounding_box.x1 == 105).track_id == ids_by_x[100]


def test_track_becomes_lost_then_removed_after_miss_tolerance():
    tracker = MultiPersonTracker(max_missed_frames=1)
    timestamp = datetime.now(timezone.utc)
    created = tracker.update([box(10)], timestamp)
    track_id = created[0].track_id

    lost = tracker.update([], timestamp + timedelta(milliseconds=40))
    assert lost[0].track_id == track_id
    assert lost[0].current_status == "lost"
    assert lost[0].recognition_status == "not_started"

    assert tracker.update([], timestamp + timedelta(milliseconds=80)) == []


def test_new_person_gets_new_id_after_old_track_removed():
    tracker = MultiPersonTracker(max_missed_frames=1)
    first = tracker.update([box(10)])
    tracker.update([])
    tracker.update([])
    replacement = tracker.update([box(10)])

    assert replacement[0].track_id != first[0].track_id
