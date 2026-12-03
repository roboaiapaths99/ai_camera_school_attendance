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

def test_production_requires_managed_admin_and_verified_service_connections(monkeypatch):
    from cryptography.fernet import Fernet
    from app.config import validate_production_settings

    for name in ("AUTH_SECRET", "AUTH_USERNAME", "AUTH_PASSWORD", "FACE_EMBEDDING_KEY",
                 "CAMERA_CREDENTIAL_KEY", "DB_URI", "REDIS_PASSWORD"):
        monkeypatch.delenv(f"{name}_FILE", raising=False)
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    settings = Settings(environment="production")
    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        validate_production_settings(settings)
    monkeypatch.setenv("AUTH_SECRET", "a" * 32)
    monkeypatch.setenv("AUTH_USERNAME", "test-admin")
    monkeypatch.setenv("AUTH_PASSWORD", "a-test-password-only")
    for name in ("FACE_EMBEDDING_KEY", "CAMERA_CREDENTIAL_KEY"):
        monkeypatch.setenv(name, Fernet.generate_key().decode())
    monkeypatch.setenv("DB_URI", "mongodb://db-user:test-password@db.example.test/?tls=false")
    with pytest.raises(RuntimeError, match="verified TLS"):
        validate_production_settings(settings)
    monkeypatch.setenv("DB_URI", "mongodb://db-user:test-password@db.example.test/?tls=true")
    validate_production_settings(settings)
    assert not settings.biometric_attendance_allowed
    with pytest.raises(RuntimeError, match="Production Redis requires TLS"):
        validate_production_settings(Settings(environment="production", redis=RedisSettings(mode="required")))
