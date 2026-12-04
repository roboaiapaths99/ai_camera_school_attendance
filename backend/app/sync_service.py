"""Offline-first cloud synchronization for locally committed attendance."""
from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Protocol


@dataclass
class SyncItem:
    """Durable outbox item; idempotency_key is stable across retries."""

    id: int
    entity_type: str
    entity_id: str
    payload: dict[str, Any]
    idempotency_key: str
    attempts: int = 0
    synced_at: Optional[datetime] = None
    last_error: Optional[str] = None


class CloudSyncClient(Protocol):
    async def send(self, item: SyncItem) -> None:
        """Send an item using its idempotency key."""


class OfflineCloudSync:
    """Bounded async outbox processor; local attendance never waits for it."""

    def __init__(self, client: Optional[CloudSyncClient] = None, max_queue_size: int = 10000):
        self.client = client
        self.max_queue_size = max_queue_size
        self._queue: asyncio.Queue[SyncItem] = asyncio.Queue(maxsize=max_queue_size)
        self._items: dict[str, SyncItem] = {}
        self._retry_tasks: set[asyncio.Task] = set()
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    @staticmethod
    def make_key(entity_type: str, entity_id: str) -> str:
        return hashlib.sha256(f"{entity_type}:{entity_id}".encode()).hexdigest()

    async def enqueue(self, entity_type: str, entity_id: str, payload: dict[str, Any]) -> SyncItem:
        key = self.make_key(entity_type, entity_id)
        existing = self._items.get(key)
        if existing:
            return existing
        item = SyncItem(len(self._items) + 1, entity_type, entity_id, payload, key)
        if len(self._items) >= self.max_queue_size:
            synced_keys = [k for k, v in self._items.items() if v.synced_at is not None]
            for k in synced_keys[: max(1, len(self._items) - self.max_queue_size + 1)]:
                self._items.pop(k, None)
        self._items[key] = item
        await self._queue.put(item)
        return item

    def start(self) -> None:
        if self.client and (not self._task or self._task.done()):
            self._stop.clear()
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop.set()
        for retry_task in list(self._retry_tasks):
            retry_task.cancel()
        self._retry_tasks.clear()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _requeue_after_delay(self, item: SyncItem, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            if not self._stop.is_set() and not item.synced_at:
                await self._queue.put(item)
        except asyncio.CancelledError:
            pass

    async def _run(self) -> None:
        while not self._stop.is_set():
            item = await self._queue.get()
            try:
                if self.client:
                    await self.client.send(item)
                    item.synced_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    item.last_error = None
            except Exception as exc:
                item.attempts += 1
                item.last_error = str(exc)
                delay = min(60, 2 ** min(item.attempts, 5))
                if not item.synced_at:
                    task = asyncio.create_task(self._requeue_after_delay(item, delay))
                    self._retry_tasks.add(task)
                    task.add_done_callback(self._retry_tasks.discard)
            finally:
                self._queue.task_done()

    def status(self) -> dict[str, Any]:
        return {
            "cloud_configured": self.client is not None,
            "pending": sum(1 for item in self._items.values() if item.synced_at is None),
            "synced": sum(1 for item in self._items.values() if item.synced_at is not None),
            "failed_attempts": sum(item.attempts for item in self._items.values()),
        }


class HttpCloudSyncClient:
    """Optional HTTP transport; cloud errors remain local outbox retries."""

    def __init__(self, endpoint: str, token: str):
        self.endpoint = endpoint.rstrip("/")
        self.token = token

    async def send(self, item: SyncItem) -> None:
        import httpx
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"{self.endpoint}/sync",
                json={"type": item.entity_type, "id": item.entity_id, "payload": item.payload},
                headers={"Authorization": f"Bearer {self.token}", "Idempotency-Key": item.idempotency_key},
            )
            response.raise_for_status()


class DatabaseSyncOutbox:
    """Durable MongoDB outbox for attendance and other local records."""

    def __init__(self, session_factory, client: Optional[CloudSyncClient] = None):
        self.session_factory = session_factory
        self.client = client

    async def enqueue(self, entity_type: str, entity_id: str, payload: dict[str, Any]) -> str:
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError
        from app.models.models import CloudSyncOutbox

        key = OfflineCloudSync.make_key(entity_type, entity_id)
        async with self.session_factory() as session:
            existing = (await session.execute(select(CloudSyncOutbox).where(CloudSyncOutbox.idempotency_key == key))).scalar_one_or_none()
            if existing:
                return key
            session.add(CloudSyncOutbox(entity_type=entity_type, entity_id=entity_id, payload=json.dumps(payload), idempotency_key=key))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
        return key

    async def sync_pending(self, limit: int = 100) -> int:
        from sqlalchemy import select
        from app.models.models import CloudSyncOutbox

        if not self.client:
            return 0
        synced = 0
        async with self.session_factory() as session:
            rows = (await session.execute(select(CloudSyncOutbox).where(CloudSyncOutbox.synced_at.is_(None)).order_by(CloudSyncOutbox.created_at).limit(limit))).scalars().all()
            for row in rows:
                item = SyncItem(row.id, row.entity_type, row.entity_id, json.loads(row.payload), row.idempotency_key, row.attempts, row.synced_at, row.last_error)
                try:
                    await self.client.send(item)
                    row.synced_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    row.last_error = None
                    synced += 1
                except Exception as exc:
                    row.attempts += 1
                    row.last_error = str(exc)
            await session.commit()
        return synced
