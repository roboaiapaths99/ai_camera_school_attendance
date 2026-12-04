"""
Camera API endpoints.
"""
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_database
from app.models.schemas import (
    CameraCreate,
    CameraUpdate,
    CameraResponse,
    CameraListResponse,
)
from app.services.camera_service import CameraService
from app.core.exceptions import NotFoundError, DatabaseError
from app.logging import get_logger
from app.auth import require_authenticated, require_administrator

router = APIRouter(prefix="/cameras", tags=["cameras"], dependencies=[Depends(require_authenticated)])
logger = get_logger(__name__)


async def get_db_session() -> AsyncSession:
    """Get database session."""
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


@router.post("/", response_model=CameraResponse, status_code=201, dependencies=[Depends(require_administrator)])
async def create_camera(
    camera_data: CameraCreate,
    db: AsyncSession = Depends(get_db_session)
):
    """Create a new camera."""
    try:
        service = CameraService(db)
        return await service.create_camera(camera_data)
    except DatabaseError as e:
        logger.error("Camera database operation failed: %s", e)
        raise HTTPException(status_code=500, detail="Database operation failed")
    except Exception as e:
        logger.error(f"Unexpected error creating camera: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{camera_id}", response_model=CameraResponse)
async def get_camera(
    camera_id: int,
    db: AsyncSession = Depends(get_db_session)
):
    """Get a camera by ID."""
    try:
        service = CameraService(db)
        return await service.get_camera(camera_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DatabaseError as e:
        logger.error("Camera database operation failed: %s", e)
        raise HTTPException(status_code=500, detail="Database operation failed")
    except Exception as e:
        logger.error(f"Unexpected error getting camera: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/", response_model=CameraListResponse)
async def list_cameras(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db_session)
):
    """List all cameras."""
    try:
        service = CameraService(db)
        cameras, total = await service.list_cameras(skip=skip, limit=limit)
        return CameraListResponse(total=total, items=cameras)
    except DatabaseError as e:
        logger.error("Camera database operation failed: %s", e)
        raise HTTPException(status_code=500, detail="Database operation failed")
    except Exception as e:
        logger.error(f"Unexpected error listing cameras: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.put("/{camera_id}", response_model=CameraResponse, dependencies=[Depends(require_administrator)])
async def update_camera(
    camera_id: int,
    camera_data: CameraUpdate,
    db: AsyncSession = Depends(get_db_session)
):
    """Update a camera."""
    try:
        service = CameraService(db)
        return await service.update_camera(camera_id, camera_data)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DatabaseError as e:
        logger.error("Camera database operation failed: %s", e)
        raise HTTPException(status_code=500, detail="Database operation failed")
    except Exception as e:
        logger.error(f"Unexpected error updating camera: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete("/{camera_id}", status_code=204, dependencies=[Depends(require_administrator)])
async def delete_camera(
    camera_id: int,
    db: AsyncSession = Depends(get_db_session)
):
    """Delete a camera."""
    try:
        from app.api.v1 import camera_lifecycle, detection_runtime

        worker = detection_runtime._workers.pop(camera_id, None)
        if worker:
            await worker.stop()
        async with camera_lifecycle._get_camera_lock(camera_id):
            manager = camera_lifecycle._camera_managers.pop(camera_id, None)
            if manager:
                await manager.disconnect()
        service = CameraService(db)
        await service.delete_camera(camera_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DatabaseError as e:
        logger.error("Camera database operation failed: %s", e)
        raise HTTPException(status_code=500, detail="Database operation failed")
    except Exception as e:
        logger.error(f"Unexpected error deleting camera: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
