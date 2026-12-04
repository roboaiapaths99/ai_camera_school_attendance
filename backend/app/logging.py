"""
Structured logging configuration.
Provides JSON or plain text logging with correlation IDs and timestamps.
"""
import contextvars
import json
import logging
import sys
import uuid
from datetime import datetime
from typing import Any, Literal

from app.config import Settings


class CorrelationIDFilter(logging.Filter):
    """Add correlation ID to log records."""
    
    def __init__(self):
        super().__init__()
        self.correlation_id: str | None = None
    
    def filter(self, record: logging.LogRecord) -> bool:
        """Add correlation ID to the record."""
        if not hasattr(record, "correlation_id"):
            record.correlation_id = RequestContextVar.get_correlation_id() or self.correlation_id or str(uuid.uuid4())
        return True
    
    def set_correlation_id(self, correlation_id: str) -> None:
        """Set the correlation ID for this context."""
        self.correlation_id = correlation_id


class JSONFormatter(logging.Formatter):
    """Format logs as JSON with structured fields."""
    
    def format(self, record: logging.LogRecord) -> str:
        """Format the log record as JSON."""
        log_data = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None),
        }
        
        # Add exception info if present
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)
        
        # Add extra fields
        if hasattr(record, "extra_fields"):
            log_data.update(record.extra_fields)
        
        return json.dumps(log_data)


class PlainFormatter(logging.Formatter):
    """Format logs as plain text with structured fields."""
    
    def format(self, record: logging.LogRecord) -> str:
        """Format the log record as plain text."""
        timestamp = datetime.utcnow().isoformat() + "Z"
        correlation_id = getattr(record, "correlation_id", "N/A")
        
        result = (
            f"[{timestamp}] [{record.levelname}] [{correlation_id}] "
            f"{record.name}: {record.getMessage()}"
        )
        
        if record.exc_info:
            result += f"\n{self.formatException(record.exc_info)}"
        
        return result


def setup_logging(settings: Settings) -> None:
    """Configure logging for the application."""
    # Get root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(settings.logging.level)
    
    # Clear existing handlers
    root_logger.handlers = []
    
    # Create correlation filter
    correlation_filter = CorrelationIDFilter()
    
    # Create formatter
    if settings.logging.format == "json":
        formatter = JSONFormatter()
    else:
        formatter = PlainFormatter()
    
    # Create and configure stdout handler
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(settings.logging.level)
    stdout_handler.setFormatter(formatter)
    stdout_handler.addFilter(correlation_filter)
    
    # Add handler to root logger
    root_logger.addHandler(stdout_handler)
    
    # Set level for specific libraries
    logging.getLogger("uvicorn").setLevel(logging.INFO)
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING if not settings.debug else logging.INFO)
    logging.getLogger("aiosqlite").setLevel(logging.INFO)
    logging.getLogger("pymongo").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.LoggerAdapter:
    """Get a logger with correlation ID support."""
    logger = logging.getLogger(name)
    return logging.LoggerAdapter(logger, {})


class RequestContextVar:
    """Async- and thread-safe storage for request context."""

    _correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("correlation_id", default=None)

    @classmethod
    def set_correlation_id(cls, correlation_id: str) -> None:
        """Set the correlation ID."""
        cls._correlation_id.set(correlation_id)

    @classmethod
    def get_correlation_id(cls) -> str | None:
        """Get the correlation ID."""
        return cls._correlation_id.get()
