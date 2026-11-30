"""
Database configuration and connection management.
Uses SQLAlchemy with PostgreSQL.
"""
from contextlib import asynccontextmanager
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
    async_sessionmaker,
)
from sqlalchemy import text
from sqlalchemy.orm import declarative_base

from app.config import Settings
from app.logging import get_logger

logger = get_logger(__name__)

# Base class for all ORM models
Base = declarative_base()


class Database:
    """Database connection manager."""
    
    def __init__(self, settings: Settings):
        self.settings = settings
        self.engine = None
        self.async_session_maker = None
    
    async def initialize(self) -> None:
        """Initialize database connection pool."""
        logger.info("Initializing database connection pool")
        
        database_url = self.settings.database.effective_async_url(self.settings.environment)
        engine_options = {
            "echo": self.settings.debug,
            "pool_pre_ping": True,
            "hide_parameters": True,
        }
        if not database_url.startswith("sqlite+aiosqlite"):
            engine_options.update({"pool_size": 10, "max_overflow": 20})

        self.engine = create_async_engine(database_url, **engine_options)
        
        self.async_session_maker = async_sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        if database_url.startswith("sqlite+aiosqlite"):
            # Local development fallback: keep the dashboard functional without Docker/PostgreSQL.
            import app.models.models  # noqa: F401

            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        
        logger.info("Database connection pool initialized")
    
    async def close(self) -> None:
        """Close database connection pool."""
        if self.engine:
            logger.info("Closing database connection pool")
            await self.engine.dispose()
            logger.info("Database connection pool closed")
    
    @asynccontextmanager
    async def get_session(self):
        """Get a database session."""
        if not self.async_session_maker:
            raise RuntimeError("Database not initialized")
        
        async with self.async_session_maker() as session:
            try:
                yield session
            except Exception as e:
                await session.rollback()
                logger.error(f"Database error: {e}")
                raise
            finally:
                await session.close()
    
    async def health_check(self) -> bool:
        """Check database health by running a simple query."""
        try:
            if not self.async_session_maker:
                return False
            
            async with self.async_session_maker() as session:
                await session.execute(text("SELECT 1"))
                return True
        except Exception as e:
            logger.error(f"Database health check failed: {e}")
            return False


# Global database instance
_database: Database | None = None


def get_database() -> Database:
    """Get the global database instance."""
    global _database
    if _database is None:
        raise RuntimeError("Database not initialized")
    return _database


def initialize_database(settings: Settings) -> Database:
    """Initialize and return the global database instance."""
    global _database
    _database = Database(settings)
    return _database
