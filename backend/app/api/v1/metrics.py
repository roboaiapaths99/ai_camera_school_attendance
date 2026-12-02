"""
Metrics API endpoints.
"""
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_database
from app.models.schemas import CameraMetricsResponse, SystemMetricsResponse
from app.services.metrics_service import MetricsService
from app.core.exceptions import DatabaseError
from app.logging import get_logger
from app.auth import require_administrator

router = APIRouter(prefix="/metrics", tags=["metrics"], dependencies=[Depends(require_administrator)])
logger = get_logger(__name__)


async def get_db_session() -> AsyncSession:
    """Get database session."""
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


@router.get("/system", response_model=SystemMetricsResponse)
async def get_system_metrics(
    db: AsyncSession = Depends(get_db_session)
):
    """Get system-wide metrics."""
    try:
        service = MetricsService(db)
        return await service.get_system_metrics()
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting system metrics: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/camera/{camera_id}", response_model=CameraMetricsResponse)
async def get_camera_metrics(
    camera_id: int,
    db: AsyncSession = Depends(get_db_session)
):
    """Get metrics for a specific camera."""
    try:
        service = MetricsService(db)
        metrics = await service.get_camera_metrics(camera_id)
        
        if not metrics:
            raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")
        
        return metrics
    except HTTPException:
        raise
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting camera metrics: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/time-range", response_model=dict)
async def get_metrics_for_time_range(
    camera_id: int | None = Query(None),
    hours_back: int = Query(1, ge=1, le=720),
    db: AsyncSession = Depends(get_db_session)
):
    """Get metrics for a specific time range."""
    try:
        service = MetricsService(db)
        return await service.get_metrics_for_time_range(
            camera_id=camera_id,
            hours_back=hours_back
        )
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting time range metrics: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
