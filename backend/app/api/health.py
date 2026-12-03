"""Health probes for the application and its configured dependencies."""
import asyncio
from datetime import datetime, timezone
from time import monotonic

from fastapi import APIRouter, Response

from app.config import get_settings
from app.database import get_database
from app.logging import get_logger
from app.models.schemas import HealthResponse, ServiceHealth
from app.redis_client import get_redis

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger(__name__)
_started = monotonic()


def _response(status: str, database: ServiceHealth, redis: ServiceHealth) -> HealthResponse:
    return HealthResponse(
        status=status, timestamp=datetime.now(timezone.utc), database=database, redis=redis,
        uptime_seconds=monotonic() - _started,
    )


async def _check(service, name: str) -> ServiceHealth:
    try:
        if await asyncio.wait_for(service().health_check(), timeout=2):
            return ServiceHealth(status="healthy")
    except Exception:
        logger.warning("%s readiness check failed", name)
    return ServiceHealth(status="unhealthy", details=f"{name} is unavailable")


@router.get("/live", response_model=HealthResponse)
async def liveness_probe():
    """Return 200 while the server can answer requests."""
    return _response("healthy", ServiceHealth(status="not_checked"), ServiceHealth(status="not_checked"))


@router.get("/ready", response_model=HealthResponse)
async def readiness_probe(response: Response):
    """Return 503 when a required dependency is unavailable."""
    mode = get_settings().redis.mode
    database = await _check(get_database, "MongoDB")
    redis = ServiceHealth(status="disabled") if mode == "disabled" else await _check(get_redis, "Redis")
    ready = database.status == "healthy" and (mode != "required" or redis.status == "healthy")
    if not ready:
        response.status_code = 503
    return _response("healthy" if ready else "unhealthy", database, redis)
