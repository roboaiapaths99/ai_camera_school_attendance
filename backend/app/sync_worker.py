"""Long-running edge outbox worker; cloud is optional and never on the camera path."""
from __future__ import annotations

import asyncio
import os

from app.config import get_settings
from app.database import initialize_database
from app.sync_service import DatabaseSyncOutbox, HttpCloudSyncClient


async def run() -> None:
    settings = get_settings()
    endpoint = settings.cloud_sync_url
    token = settings.cloud_sync_token or os.getenv("CLOUD_SYNC_TOKEN", "")
    client = HttpCloudSyncClient(endpoint, token) if settings.cloud_sync_enabled and endpoint and token else None
    database = initialize_database(settings)
    await database.initialize()
    outbox = DatabaseSyncOutbox(database.async_session_maker, client)
    try:
        while True:
            if client:
                await outbox.sync_pending()
            await asyncio.sleep(10)
    finally:
        await database.close()


if __name__ == "__main__":
    asyncio.run(run())
