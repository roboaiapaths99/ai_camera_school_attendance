"""
Configuration management using Pydantic Settings.
Supports environment variables with dev/prod separation.
"""
from typing import Literal
import os
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from dotenv import dotenv_values
from pydantic_settings import BaseSettings
from pydantic import Field, validator


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1].strip()
    return value


def read_secret(name: str) -> str | None:
    path = os.getenv(f"{name}_FILE")
    if path:
        try:
            value = _strip_quotes(Path(path).read_text(encoding="utf-8-sig"))
        except OSError:
            raise RuntimeError(f"{name}_FILE could not be read") from None
        if not value:
            raise RuntimeError(f"{name}_FILE is empty")
        return value
    value = os.getenv(name)
    if value:
        return _strip_quotes(value)

    # The local development .env is loaded by Pydantic Settings, but these
    # secret lookups also run outside a Settings instance (for example during
    # authentication). Read the same file as a fallback when no process
    # environment variable is present.
    env_path = Path(__file__).resolve().parents[1] / ".env"
    return dotenv_values(env_path).get(name) or None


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
        configured_url = read_secret("DB_URI") or read_secret("MONGODB_URI")
        if configured_url:
            return configured_url
        if self.user:
            return f"mongodb://{quote(self.user, safe='')}:{quote(self._password(), safe='')}@{self.host}:{self.port}/"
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
        return read_secret("DB_PASSWORD") or self.password
    
    class Config:
        env_prefix = "DB_"


class RedisSettings(BaseSettings):
    """Redis cache configuration."""
    
    host: str = Field(default="localhost", description="Redis host")
    port: int = Field(default=6379, description="Redis port")
    db: int = Field(default=0, description="Redis database number")
    password: str | None = Field(default=None, description="Redis password")
    mode: Literal["disabled", "optional", "required"] = "disabled"
    tls: bool = False
    ttl: int = Field(default=3600, description="Default TTL for keys (seconds)")
    
    @property
    def url(self) -> str:
        """Redis connection URL."""
        password = read_secret("REDIS_PASSWORD") or self.password
        scheme = "rediss" if self.tls else "redis"
        credentials = f":{quote(password, safe='')}@" if password else ""
        return f"{scheme}://{credentials}{self.host}:{self.port}/{self.db}"
    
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
    debug: bool | None = Field(default=None, description="Debug mode")
    
    # Server
    host: str = Field(default="127.0.0.1", description="Server host")
    port: int = Field(default=8000, description="Server port")
    reload: bool | None = Field(default=None, description="Auto-reload on code changes")
    
    # Sub-settings
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    cloud_sync_enabled: bool = Field(default=False)
    cloud_sync_url: str | None = Field(default=None)
    cloud_sync_token: str | None = Field(default=None)
    biometric_attendance_enabled: bool | None = None
    video_backend: Literal["opencv", "ffmpeg", "gstreamer"] = Field(default="opencv")
    frame_age_healthy_ms: float = Field(default=250.0, gt=0)
    frame_age_degraded_ms: float = Field(default=500.0, gt=0)
    frame_age_warning_ms: float = Field(default=1000.0, gt=0)
    cors_origins: str = Field(default="https://ai-attendance.technula.com")
    
    @property
    def biometric_attendance_allowed(self) -> bool:
        if self.biometric_attendance_enabled is not None:
            return self.biometric_attendance_enabled
        return self.environment != "production"

    @validator("debug", pre=True, always=True)
    def set_debug(cls, v, values):
        """Default debug mode to True in development unless explicitly set."""
        environment = values.get("environment", "development")
        if v is None:
            return environment == "development"
        if isinstance(v, str) and v.lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            return False
        return v
    
    @validator("reload", pre=True, always=True)
    def set_reload(cls, v, values):
        """Default reload to True in development unless explicitly set."""
        environment = values.get("environment", "development")
        if v is None:
            return environment == "development"
        if isinstance(v, str) and v.lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            return False
        return v
    
    class Config:
        env_file = ".env"
        env_nested_delimiter = "__"
        case_sensitive = False
        extra = "ignore"


def get_settings() -> Settings:
    """Get application settings."""
    return Settings()


def validate_production_settings(settings: Settings) -> None:
    """Fail startup before serving traffic with incomplete production settings."""
    if settings.environment != "production":
        return
    from cryptography.fernet import Fernet

    auth_secret = read_secret("AUTH_SECRET")
    username = read_secret("AUTH_USERNAME")
    password = read_secret("AUTH_PASSWORD")
    if not auth_secret or len(auth_secret) < 32:
        raise RuntimeError("Production requires an AUTH_SECRET of at least 32 characters")
    if not username or ":" in username or len(username) > 100 or not password or len(password) < 16:
        raise RuntimeError("Set AUTH_USERNAME and a production AUTH_PASSWORD of at least 16 characters")
    for name in ("FACE_EMBEDDING_KEY", "CAMERA_CREDENTIAL_KEY"):
        key = read_secret(name)
        try:
            Fernet((key or "").encode())
        except ValueError:
            raise RuntimeError(f"Production requires a valid Fernet key in {name} or {name}_FILE") from None
    mongo = urlsplit(settings.database.mongo_url)
    options = parse_qs(mongo.query.lower())
    tls = options.get("tls", options.get("ssl", [str(mongo.scheme == "mongodb+srv").lower()]))
    insecure_options = ("tlsinsecure", "tlsallowinvalidcertificates", "tlsallowinvalidhostnames")
    if not mongo.username or not mongo.password or tls != ["true"] or any(
        any(val in {"true", "1", "yes"} for val in options.get(option, [])) for option in insecure_options
    ):
        raise RuntimeError("Production MongoDB requires authenticated access and verified TLS")
    if settings.redis.mode != "disabled" and (
        not settings.redis.tls or not (read_secret("REDIS_PASSWORD") or settings.redis.password)
    ):
        raise RuntimeError("Production Redis requires TLS and a managed password when enabled")
