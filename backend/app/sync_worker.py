"""Long-running edge outbox worker; cloud is optional and never on the camera path."""
from __future__ import annotations

import asyncio
import os

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.sync_service import DatabaseSyncOutbox, HttpCloudSyncClient


async def run() -> None:
    settings = get_settings()
    endpoint = settings.cloud_sync_url
    token = settings.cloud_sync_token or os.getenv("CLOUD_SYNC_TOKEN", "")
    client = HttpCloudSyncClient(endpoint, token) if settings.cloud_sync_enabled and endpoint and token else None
    engine = create_async_engine(settings.database.async_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    outbox = DatabaseSyncOutbox(sessions, client)
    try:
        while True:
            if client:
                await outbox.sync_pending()
            await asyncio.sleep(10)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
