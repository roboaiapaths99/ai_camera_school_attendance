"""
Core utilities and constants
"""
from app.core.exceptions import (
    AppException,
    ValidationError,
    NotFoundError,
    DatabaseError,
    CacheError,
    ConfigurationError,
)
from app.core.constants import (
    MAX_CAMERAS,
    MAX_PEOPLE_PER_FRAME,
    MAX_FRAME_BUFFER_SIZE,
    FRAME_TTL_SECONDS,
)

__all__ = [
    "AppException",
    "ValidationError",
    "NotFoundError",
    "DatabaseError",
    "CacheError",
    "ConfigurationError",
    "MAX_CAMERAS",
    "MAX_PEOPLE_PER_FRAME",
    "MAX_FRAME_BUFFER_SIZE",
    "FRAME_TTL_SECONDS",
]
