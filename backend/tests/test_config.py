"""
Unit tests for configuration management.
"""
import pytest
from app.config import Settings, DatabaseSettings, RedisSettings, LoggingSettings


def test_database_settings_url():
    """Test database URL construction."""
    db = DatabaseSettings(
        host="localhost",
        port=5432,
        name="test_db",
        user="postgres",
        password="secret",
    )
    
    assert db.url == "postgresql://postgres:secret@localhost:5432/test_db"


def test_database_settings_async_url():
    """Test async database URL construction."""
    db = DatabaseSettings(
        host="localhost",
        port=5432,
        name="test_db",
        user="postgres",
        password="secret",
    )
    
    assert db.async_url == "postgresql+asyncpg://postgres:secret@localhost:5432/test_db"


def test_redis_settings_url():
    """Test Redis URL construction without password."""
    redis = RedisSettings(
        host="localhost",
        port=6379,
        db=0,
    )
    
    assert redis.url == "redis://localhost:6379/0"


def test_redis_settings_url_with_password():
    """Test Redis URL construction with password."""
    redis = RedisSettings(
        host="localhost",
        port=6379,
        db=0,
        password="secret",
    )
    
    assert redis.url == "redis://:secret@localhost:6379/0"


def test_settings_debug_in_development():
    """Test that debug is enabled in development."""
    settings = Settings(environment="development")
    assert settings.debug is True


def test_settings_debug_disabled_in_production():
    """Test that debug is disabled in production."""
    settings = Settings(environment="production", debug=False)
    assert settings.debug is False


def test_settings_reload_in_development():
    """Test that reload is enabled in development."""
    settings = Settings(environment="development")
    assert settings.reload is True


def test_settings_reload_disabled_in_production():
    """Test that reload is disabled in production."""
    settings = Settings(environment="production", reload=False)
    assert settings.reload is False
