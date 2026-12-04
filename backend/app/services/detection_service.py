"""
Detection service - Business logic for detection management.
"""
from datetime import datetime, timedelta
from sqlalchemy import select, func, desc
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, List

from app.models.models import Detection, Camera
from app.models.schemas import DetectionCreate, DetectionResponse
from app.core.exceptions import NotFoundError, DatabaseError, ValidationError
from app.logging import get_logger

logger = get_logger(__name__)


class DetectionService:
    """Service for detection-related operations."""
    
    def __init__(self, db_session: AsyncSession):
        self.db = db_session
    
    async def create_detection(self, detection_data: DetectionCreate) -> DetectionResponse:
        """Create a new detection record."""
        try:
            # Verify camera exists
            result = await self.db.execute(
                select(Camera).where(Camera.id == detection_data.camera_id)
            )
            camera = result.scalars().first()
            
            if not camera:
                raise ValidationError(f"Camera {detection_data.camera_id} not found")
            
            # Create detection
            detection = Detection(
                camera_id=detection_data.camera_id,
                frame_number=detection_data.frame_number,
                timestamp=detection_data.timestamp,
                num_people=detection_data.num_people,
                detection_model=detection_data.detection_model,
                detection_version=detection_data.detection_version,
                average_confidence=detection_data.average_confidence,
                min_confidence=detection_data.min_confidence,
                max_confidence=detection_data.max_confidence,
                processing_latency_ms=detection_data.processing_latency_ms,
                capture_to_detection_latency_ms=detection_data.capture_to_detection_latency_ms,
            )
            
            self.db.add(detection)
            
            # Update camera's last_frame_timestamp monotonically
            if camera.last_frame_timestamp is None or detection_data.timestamp >= camera.last_frame_timestamp:
                camera.last_frame_timestamp = detection_data.timestamp
            
            await self.db.commit()
            await self.db.refresh(detection)
            
            logger.info(
                f"Detection created: {detection.id} for camera {detection_data.camera_id} "
                f"with {detection_data.num_people} people"
            )
            return DetectionResponse.model_validate(detection)
        except ValidationError:
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error(f"Failed to create detection: {e}")
            raise DatabaseError(f"Failed to create detection: {str(e)}")
    
    async def get_detection(self, detection_id: int) -> DetectionResponse:
        """Get a detection by ID."""
        try:
            result = await self.db.execute(
                select(Detection).where(Detection.id == detection_id)
            )
            detection = result.scalars().first()
            
            if not detection:
                raise NotFoundError(f"Detection {detection_id} not found")
            
            return DetectionResponse.model_validate(detection)
        except NotFoundError:
            raise
        except Exception as e:
            logger.error(f"Failed to get detection {detection_id}: {e}")
            raise DatabaseError(f"Failed to get detection: {str(e)}")
    
    async def list_detections(
        self,
        camera_id: Optional[int] = None,
        skip: int = 0,
        limit: int = 20,
        hours_back: int = 24
    ) -> tuple[List[DetectionResponse], int]:
        """List detections with optional camera filter and time range."""
        try:
            # Build query
            query = select(Detection)
            count_query = select(func.count()).select_from(Detection)
            
            # Filter by camera if specified
            if camera_id is not None:
                query = query.where(Detection.camera_id == camera_id)
                count_query = count_query.where(Detection.camera_id == camera_id)
            
            # Filter by time range
            cutoff_time = datetime.utcnow() - timedelta(hours=hours_back)
            query = query.where(Detection.timestamp >= cutoff_time)
            count_query = count_query.where(Detection.timestamp >= cutoff_time)
            
            # Get total count
            total = await self.db.scalar(count_query) or 0
            
            # Get paginated results
            result = await self.db.execute(
                query
                .order_by(desc(Detection.timestamp))
                .offset(skip)
                .limit(limit)
            )
            detections = result.scalars().all()
            
            return [DetectionResponse.model_validate(d) for d in detections], total
        except Exception as e:
            logger.error(f"Failed to list detections: {e}")
            raise DatabaseError(f"Failed to list detections: {str(e)}")
    
    async def get_detections_for_camera(
        self,
        camera_id: int,
        skip: int = 0,
        limit: int = 20
    ) -> tuple[List[DetectionResponse], int]:
        """Get detections for a specific camera."""
        return await self.list_detections(
            camera_id=camera_id,
            skip=skip,
            limit=limit
        )
    
    async def get_camera_detection_stats(self, camera_id: int) -> dict:
        """Get detection statistics for a camera."""
        try:
            result = await self.db.execute(
                select(
                    func.count(Detection.id).label("total_detections"),
                    func.avg(Detection.num_people).label("avg_people"),
                    func.max(Detection.num_people).label("max_people"),
                    func.min(Detection.num_people).label("min_people"),
                    func.avg(Detection.processing_latency_ms).label("avg_latency_ms"),
                    func.max(Detection.timestamp).label("last_detection"),
                ).where(Detection.camera_id == camera_id)
            )
            
            row = result.first()
            
            return {
                "total_detections": row[0] or 0,
                "avg_people": float(row[1]) if row[1] else 0,
                "max_people": row[2] or 0,
                "min_people": row[3] or 0,
                "avg_latency_ms": float(row[4]) if row[4] else 0,
                "last_detection": row[5],
            }
        except Exception as e:
            logger.error(f"Failed to get camera detection stats: {e}")
            raise DatabaseError(f"Failed to get camera detection stats: {str(e)}")
