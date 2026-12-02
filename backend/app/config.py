"""
Configuration management using Pydantic Settings.
Supports environment variables with dev/prod separation.
"""
from typing import Literal
import os
from pydantic_settings import BaseSettings
from pydantic import Field, validator


class DatabaseSettings(BaseSettings):
    """MongoDB database configuration."""
    
    host: str = Field(default="localhost", description="Database host")
    port: int = Field(default=27017, description="MongoDB port")
    name: str = Field(default="attendance_db", description="Database name")
    user: str = Field(default="", description="MongoDB user")
    password: str = Field(default="", description="MongoDB password")

    @property
    def mongo_url(self) -> str:
        """MongoDB connection URI, including optional credentials."""
        configured_url = os.getenv("DB_URI") or os.getenv("MONGODB_URI")
        if configured_url:
            return configured_url
        if self.user:
            return f"mongodb://{self.user}:{self._password()}@{self.host}:{self.port}/"
        return f"mongodb://{self.host}:{self.port}/"
    
    @property
    def url(self) -> str:
        """Legacy alias retained for integrations; use ``mongo_url``."""
        return f"postgresql://{self.user}:{self._password()}@{self.host}:{self.port}/{self.name}"
    
    @property
    def async_url(self) -> str:
        """Legacy URL alias retained for older integrations."""
        configured_url = os.getenv("DATABASE_URL")
        if configured_url:
            if configured_url.startswith("postgresql://"):
                return configured_url.replace("postgresql://", "postgresql+asyncpg://", 1)
            if configured_url.startswith("sqlite:///"):
                return configured_url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
            return configured_url
        return f"postgresql+asyncpg://{self.user}:{self._password()}@{self.host}:{self.port}/{self.name}"

    def effective_async_url(self, environment: str) -> str:
        """Return the configured MongoDB URI for compatibility with callers."""
        return self.mongo_url

    def _password(self) -> str:
        path = os.getenv("DB_PASSWORD_FILE")
        if path and os.path.exists(path):
            return open(path, encoding="utf-8").read().strip()
        return self.password
    
    class Config:
        env_prefix = "DB_"


class RedisSettings(BaseSettings):
    """Redis cache configuration."""
    
    host: str = Field(default="localhost", description="Redis host")
    port: int = Field(default=6379, description="Redis port")
    db: int = Field(default=0, description="Redis database number")
    password: str | None = Field(default=None, description="Redis password")
    ttl: int = Field(default=3600, description="Default TTL for keys (seconds)")
    
    @property
    def url(self) -> str:
        """Redis connection URL."""
        password = self.password
        path = os.getenv("REDIS_PASSWORD_FILE")
        if path and os.path.exists(path):
            password = open(path, encoding="utf-8").read().strip()
        if password:
            return f"redis://:{password}@{self.host}:{self.port}/{self.db}"
        return f"redis://{self.host}:{self.port}/{self.db}"
    
    class Config:
        env_prefix = "REDIS_"


class LoggingSettings(BaseSettings):
    """Logging configuration."""
    
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO",
        description="Logging level"
    )
    format: Literal["json", "plain"] = Field(
        default="json",
        description="Log format (json or plain text)"
    )
    
    class Config:
        env_prefix = "LOG_"


class Settings(BaseSettings):
    """Main application settings."""
    
    # App
    app_name: str = Field(default="School Attendance System", description="Application name")
    environment: Literal["development", "production", "testing"] = Field(
        default="development",
        description="Environment mode"
    )
    debug: bool = Field(default=False, description="Debug mode")
    
    # Server
    host: str = Field(default="0.0.0.0", description="Server host")
    port: int = Field(default=8000, description="Server port")
    reload: bool = Field(default=False, description="Auto-reload on code changes")
    
    # Sub-settings
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    cloud_sync_enabled: bool = Field(default=False)
    cloud_sync_url: str | None = Field(default=None)
    cloud_sync_token: str | None = Field(default=None)
    video_backend: Literal["opencv", "ffmpeg", "gstreamer"] = Field(default="opencv")
    frame_age_healthy_ms: float = Field(default=250.0, gt=0)
    frame_age_degraded_ms: float = Field(default=500.0, gt=0)
    frame_age_warning_ms: float = Field(default=1000.0, gt=0)
    
    @validator("debug", pre=True, always=True)
    def set_debug(cls, v, values):
        """Enable debug mode in development."""
        environment = values.get("environment", "development")
        if environment == "development":
            return True
        if isinstance(v, str) and v.lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            return False
        return v
    
    @validator("reload", pre=True, always=True)
    def set_reload(cls, v, values):
        """Enable reload in development."""
        environment = values.get("environment", "development")
        if environment == "development":
            return True
        if isinstance(v, str) and v.lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            return False
        return v
    
    class Config:
        env_file = ".env"
        env_nested_delimiter = "__"
        case_sensitive = False


def get_settings() -> Settings:
    """Get application settings."""
    return Settings()
