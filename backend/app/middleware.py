"""
FastAPI middleware for request/response logging and metrics tracking.
"""
import time
import uuid
from typing import Callable
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.logging import get_logger, RequestContextVar

logger = get_logger(__name__)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """
    Middleware to log all HTTP requests and responses with correlation IDs.
    Tracks request latency and response status.
    """
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        """Process request and log details."""
        # Generate or extract correlation ID
        correlation_id = request.headers.get(
            "x-correlation-id",
            str(uuid.uuid4())
        )
        RequestContextVar.set_correlation_id(correlation_id)
        
        # Record request start time
        start_time = time.time()
        
        # Log request
        logger.info(
            f"Request: {request.method} {request.url.path}",
            extra={"extra_fields": {
                "method": request.method,
                "path": request.url.path,
                "query": str(request.url.query) if request.url.query else None,
            }}
        )
        
        # Process request
        try:
            response = await call_next(request)
        except Exception as e:
            # Log error
            elapsed_time = time.time() - start_time
            logger.error(
                f"Request failed: {e}",
                extra={"extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "elapsed_ms": elapsed_time * 1000,
                    "error": str(e),
                }}
            )
            raise
        
        # Record response details
        elapsed_time = time.time() - start_time
        
        # Log response
        log_level = "info" if 200 <= response.status_code < 400 else "warning"
        logger.log(
            logging.INFO if log_level == "info" else logging.WARNING,
            f"Response: {request.method} {request.url.path} -> {response.status_code}",
            extra={"extra_fields": {
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "elapsed_ms": round(elapsed_time * 1000, 2),
            }}
        )
        
        # Add correlation ID to response headers
        response.headers["x-correlation-id"] = correlation_id
        
        return response


# Import logging after defining the middleware
import logging
