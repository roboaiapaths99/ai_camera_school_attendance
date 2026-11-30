"""
Health check endpoints for service monitoring.
"""
from datetime import datetime
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_database
from app.redis_client import get_redis
from app.models.schemas import HealthResponse, ServiceHealth
from app.logging import get_logger

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger(__name__)


async def get_db_session() -> AsyncSession:
    """Get database session."""
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


@router.get("/live", response_model=HealthResponse)
async def liveness_probe():
    """
    Liveness probe for Kubernetes/Docker.
    Returns 200 if the service is running.
    """
    try:
        database = get_database()
        redis = get_redis()
        
        db_health = ServiceHealth(status="healthy")
        redis_health = ServiceHealth(status="healthy")
        
        # Check database
        if not await database.health_check():
            db_health = ServiceHealth(
                status="unhealthy",
                details="Database connection failed"
            )
        
        # Check Redis
        if not await redis.health_check():
            redis_health = ServiceHealth(
                status="unhealthy",
                details="Redis connection failed"
            )
        
        # Determine overall status
        overall_status = "healthy"
        if db_health.status == "unhealthy" or redis_health.status == "unhealthy":
            overall_status = "unhealthy"
        
        return HealthResponse(
            status=overall_status,
            timestamp=datetime.utcnow(),
            database=db_health,
            redis=redis_health,
            uptime_seconds=0,  # TODO: Track actual uptime
        )
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return HealthResponse(
            status="unhealthy",
            timestamp=datetime.utcnow(),
            database=ServiceHealth(
                status="unhealthy",
                details=str(e)
            ),
            redis=ServiceHealth(
                status="unhealthy",
                details=str(e)
            ),
            uptime_seconds=0,
        )


@router.get("/ready", response_model=HealthResponse)
async def readiness_probe():
    """
    Readiness probe for Kubernetes/Docker.
    Returns 200 only if the service is ready to accept traffic.
    """
    try:
        database = get_database()
        redis = get_redis()
        
        # Both database and Redis must be healthy
        db_ok = await database.health_check()
        redis_ok = await redis.health_check()
        
        db_health = ServiceHealth(status="healthy" if db_ok else "unhealthy")
        redis_health = ServiceHealth(status="healthy" if redis_ok else "unhealthy")
        
        status = "healthy" if (db_ok and redis_ok) else "unhealthy"
        
        return HealthResponse(
            status=status,
            timestamp=datetime.utcnow(),
            database=db_health,
            redis=redis_health,
            uptime_seconds=0,
        )
    except Exception as e:
        logger.error(f"Readiness check failed: {e}")
        return HealthResponse(
            status="unhealthy",
            timestamp=datetime.utcnow(),
            database=ServiceHealth(status="unhealthy", details=str(e)),
            redis=ServiceHealth(status="unhealthy", details=str(e)),
            uptime_seconds=0,
        )
