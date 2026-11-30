"""
Pytest configuration and shared fixtures.
"""
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from unittest.mock import AsyncMock, MagicMock

from app.database import Base
from app.config import Settings, DatabaseSettings, RedisSettings, LoggingSettings


@pytest.fixture
def settings():
    """Provide test settings."""
    return Settings(
        environment="testing",
        debug=True,
        database=DatabaseSettings(
            host="localhost",
            port=5432,
            name="test_db",
            user="postgres",
            password="postgres",
        ),
        redis=RedisSettings(
            host="localhost",
            port=6379,
            db=1,  # Use different database for testing
        ),
        logging=LoggingSettings(level="DEBUG", format="json"),
    )


@pytest_asyncio.fixture
async def async_db_session(settings):
    """Create async test database session."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
    )
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    async_session = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    
    async with async_session() as session:
        yield session
    
    await engine.dispose()


@pytest.fixture
def mock_redis():
    """Provide mock Redis client."""
    mock = AsyncMock()
    mock.get = AsyncMock(return_value=None)
    mock.set = AsyncMock(return_value=True)
    mock.delete = AsyncMock(return_value=True)
    mock.exists = AsyncMock(return_value=False)
    mock.ping = AsyncMock(return_value=True)
    return mock


@pytest.fixture
def mock_database():
    """Provide mock database."""
    mock = MagicMock()
    mock.health_check = AsyncMock(return_value=True)
    return mock
