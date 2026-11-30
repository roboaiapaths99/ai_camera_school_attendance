"""
Unit tests for database module.
"""
import pytest
from unittest.mock import AsyncMock, patch
from app.database import Database
from app.config import Settings


@pytest.mark.asyncio
async def test_database_initialize(settings):
    """Test database initialization."""
    db = Database(settings)
    await db.initialize()
    
    assert db.engine is not None
    assert db.async_session_maker is not None
    
    await db.close()


@pytest.mark.asyncio
async def test_database_close(settings):
    """Test database close."""
    db = Database(settings)
    await db.initialize()
    
    assert db.engine is not None
    
    await db.close()
    
    # Engine should still be accessible but connection pool should be disposed
    assert db.engine is not None
