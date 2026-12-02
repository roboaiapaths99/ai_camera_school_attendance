"""
Detection API endpoints.
"""
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_database
from app.models.schemas import (
    DetectionCreate,
    DetectionResponse,
    DetectionListResponse,
)
from app.services.detection_service import DetectionService
from app.core.exceptions import NotFoundError, DatabaseError, ValidationError
from app.logging import get_logger
from app.auth import require_administrator

router = APIRouter(prefix="/detections", tags=["detections"], dependencies=[Depends(require_administrator)])
logger = get_logger(__name__)


async def get_db_session() -> AsyncSession:
    """Get database session."""
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


@router.post("/", response_model=DetectionResponse, status_code=201)
async def create_detection(
    detection_data: DetectionCreate,
    db: AsyncSession = Depends(get_db_session)
):
    """Create a new detection record."""
    try:
        service = DetectionService(db)
        return await service.create_detection(detection_data)
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error creating detection: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{detection_id}", response_model=DetectionResponse)
async def get_detection(
    detection_id: int,
    db: AsyncSession = Depends(get_db_session)
):
    """Get a detection by ID."""
    try:
        service = DetectionService(db)
        return await service.get_detection(detection_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting detection: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/", response_model=DetectionListResponse)
async def list_detections(
    camera_id: int | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    hours_back: int = Query(24, ge=1, le=720),
    db: AsyncSession = Depends(get_db_session)
):
    """List detections with optional filtering."""
    try:
        service = DetectionService(db)
        detections, total = await service.list_detections(
            camera_id=camera_id,
            skip=skip,
            limit=limit,
            hours_back=hours_back
        )
        return DetectionListResponse(total=total, items=detections)
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error listing detections: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/camera/{camera_id}", response_model=DetectionListResponse)
async def get_camera_detections(
    camera_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db_session)
):
    """Get detections for a specific camera."""
    try:
        service = DetectionService(db)
        detections, total = await service.get_detections_for_camera(
            camera_id=camera_id,
            skip=skip,
            limit=limit
        )
        return DetectionListResponse(total=total, items=detections)
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting camera detections: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
