"""
Camera service - Business logic for camera management.
"""
from datetime import datetime
from sqlalchemy import select, desc, func
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List

from app.models.models import Camera, CameraStatus
from app.models.schemas import CameraCreate, CameraUpdate, CameraResponse
from app.core.exceptions import NotFoundError, DatabaseError
from app.logging import get_logger

logger = get_logger(__name__)


class CameraService:
    """Service for camera-related operations."""
    
    def __init__(self, db_session: AsyncSession):
        self.db = db_session
    
    async def create_camera(self, camera_data: CameraCreate) -> CameraResponse:
        """Create a new camera."""
        try:
            camera = Camera(
                name=camera_data.name,
                description=camera_data.description,
                camera_type=camera_data.camera_type,
                stream_url=camera_data.stream_url,
                location=camera_data.location,
                username=camera_data.username,
                password=camera_data.password,
                is_active=camera_data.is_active,
                status=CameraStatus.INACTIVE,
            )
            self.db.add(camera)
            await self.db.commit()
            await self.db.refresh(camera)
            
            logger.info(f"Camera created: {camera.id} ({camera.name})")
            return CameraResponse.model_validate(camera)
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to create camera: {e}")
            raise DatabaseError(f"Failed to create camera: {str(e)}")
    
    async def get_camera(self, camera_id: int) -> CameraResponse:
        """Get a camera by ID."""
        try:
            result = await self.db.execute(
                select(Camera).where(Camera.id == camera_id)
            )
            camera = result.scalars().first()
            
            if not camera:
                raise NotFoundError(f"Camera {camera_id} not found")
            
            return CameraResponse.model_validate(camera)
        except NotFoundError:
            raise
        except Exception as e:
            logger.error(f"Failed to get camera {camera_id}: {e}")
            raise DatabaseError(f"Failed to get camera: {str(e)}")
    
    async def list_cameras(self, skip: int = 0, limit: int = 20) -> tuple[List[CameraResponse], int]:
        """List all cameras with pagination."""
        try:
            # Get total count
            total = await self.db.scalar(select(func.count()).select_from(Camera))
            
            # Get paginated results
            result = await self.db.execute(
                select(Camera)
                .order_by(desc(Camera.created_at))
                .offset(skip)
                .limit(limit)
            )
            cameras = result.scalars().all()
            
            return [CameraResponse.model_validate(c) for c in cameras], total
        except Exception as e:
            logger.error(f"Failed to list cameras: {e}")
            raise DatabaseError(f"Failed to list cameras: {str(e)}")
    
    async def update_camera(
        self,
        camera_id: int,
        update_data: CameraUpdate
    ) -> CameraResponse:
        """Update a camera."""
        try:
            result = await self.db.execute(
                select(Camera).where(Camera.id == camera_id)
            )
            camera = result.scalars().first()
            
            if not camera:
                raise NotFoundError(f"Camera {camera_id} not found")
            
            # Update fields (explicitly allow clearing nullable fields with None)
            update_dict = update_data.model_dump(exclude_unset=True)
            for key, value in update_dict.items():
                setattr(camera, key, value)
            
            camera.updated_at = datetime.utcnow()
            await self.db.commit()
            await self.db.refresh(camera)
            
            logger.info(f"Camera updated: {camera.id}")
            return CameraResponse.model_validate(camera)
        except NotFoundError:
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to update camera {camera_id}: {e}")
            raise DatabaseError(f"Failed to update camera: {str(e)}")
    
    async def delete_camera(self, camera_id: int) -> None:
        """Delete a camera."""
        try:
            result = await self.db.execute(
                select(Camera).where(Camera.id == camera_id)
            )
            camera = result.scalars().first()
            
            if not camera:
                raise NotFoundError(f"Camera {camera_id} not found")
            
            await self.db.delete(camera)
            await self.db.commit()
            
            logger.info(f"Camera deleted: {camera_id}")
        except NotFoundError:
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to delete camera {camera_id}: {e}")
            raise DatabaseError(f"Failed to delete camera: {str(e)}")
    
    async def update_camera_status(
        self,
        camera_id: int,
        status: CameraStatus,
        last_error: Optional[str] = None
    ) -> None:
        """Update camera status and optionally last error."""
        try:
            result = await self.db.execute(
                select(Camera).where(Camera.id == camera_id)
            )
            camera = result.scalars().first()
            
            if not camera:
                raise NotFoundError(f"Camera {camera_id} not found")
            
            camera.status = status.value if isinstance(status, CameraStatus) else status
            camera.last_error = last_error
            
            camera.updated_at = datetime.utcnow()
            await self.db.commit()
            
            logger.info(f"Camera {camera_id} status updated to {status}")
        except NotFoundError:
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to update camera status for {camera_id}: {e}")
            raise DatabaseError(f"Failed to update camera status: {str(e)}")
