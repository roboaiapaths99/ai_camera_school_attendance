"""Offline-first sync and duplicate prevention tests."""
import pytest

from app.sync_service import OfflineCloudSync


@pytest.mark.asyncio
async def test_outbox_deduplicates_entity_and_reports_offline_state():
    outbox = OfflineCloudSync()
    first = await outbox.enqueue("attendance", "event-1", {"state": "PRESENT"})
    second = await outbox.enqueue("attendance", "event-1", {"state": "PRESENT"})

    assert first is second
    assert outbox.status()["pending"] == 1
    assert outbox.status()["cloud_configured"] is False


def test_sync_key_is_stable():
    assert OfflineCloudSync.make_key("attendance", "event-1") == OfflineCloudSync.make_key("attendance", "event-1")
    assert OfflineCloudSync.make_key("attendance", "event-1") != OfflineCloudSync.make_key("attendance", "event-2")
