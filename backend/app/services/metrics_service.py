"""
Metrics service - Business logic for metrics aggregation and reporting.
"""
from datetime import datetime, timedelta
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from app.models.models import Detection, Camera, CameraStatus
from app.models.schemas import CameraMetricsResponse, SystemMetricsResponse
from app.core.exceptions import DatabaseError
from app.logging import get_logger

logger = get_logger(__name__)


class MetricsService:
    """Service for metrics aggregation and reporting."""
    
    def __init__(self, db_session: AsyncSession):
        self.db = db_session
    
    async def get_camera_metrics(self, camera_id: int) -> Optional[CameraMetricsResponse]:
        """Get metrics for a specific camera."""
        try:
            # Get camera info
            camera_result = await self.db.execute(
                select(Camera).where(Camera.id == camera_id)
            )
            camera = camera_result.scalars().first()
            
            if not camera:
                return None
            
            # Get detection stats
            stats_result = await self.db.execute(
                select(
                    func.count(Detection.id).label("total_detections"),
                    func.avg(Detection.num_people).label("avg_people"),
                    func.avg(Detection.processing_latency_ms).label("avg_latency_ms"),
                    func.max(Detection.timestamp).label("last_detection"),
                ).where(Detection.camera_id == camera_id)
            )
            
            row = stats_result.first()
            
            return CameraMetricsResponse(
                camera_id=camera.id,
                camera_name=camera.name,
                total_detections=row[0] or 0,
                avg_people_per_frame=float(row[1]) if row[1] else 0.0,
                avg_processing_latency_ms=float(row[2]) if row[2] else 0.0,
                last_detection_timestamp=row[3],
            )
        except Exception as e:
            logger.error(f"Failed to get camera metrics for {camera_id}: {e}")
            raise DatabaseError(f"Failed to get camera metrics: {str(e)}")
    
    async def get_system_metrics(self) -> SystemMetricsResponse:
        """Get system-wide metrics."""
        try:
            # Get camera stats
            cameras_result = await self.db.execute(select(Camera))
            all_cameras = cameras_result.scalars().all()
            
            total_cameras = len(all_cameras)
            active_cameras = sum(1 for c in all_cameras if c.status == CameraStatus.ACTIVE)
            
            # Get detection stats
            stats_result = await self.db.execute(
                select(
                    func.count(Detection.id).label("total_detections"),
                    func.avg(Detection.processing_latency_ms).label("avg_latency_ms"),
                ).select_from(Detection)
            )
            
            row = stats_result.first()
            total_detections = row[0] or 0
            avg_latency_ms = float(row[1]) if row[1] else 0.0
            
            # Get individual camera metrics
            camera_metrics = []
            for camera in all_cameras:
                metrics = await self.get_camera_metrics(camera.id)
                if metrics:
                    camera_metrics.append(metrics)
            
            return SystemMetricsResponse(
                timestamp=datetime.utcnow(),
                total_cameras=total_cameras,
                active_cameras=active_cameras,
                total_detections=total_detections,
                avg_processing_latency_ms=avg_latency_ms,
                cameras=camera_metrics,
            )
        except Exception as e:
            logger.error(f"Failed to get system metrics: {e}")
            raise DatabaseError(f"Failed to get system metrics: {str(e)}")
    
    async def get_metrics_for_time_range(
        self,
        camera_id: Optional[int] = None,
        hours_back: int = 1
    ) -> dict:
        """Get metrics for a specific time range."""
        try:
            cutoff_time = datetime.utcnow() - timedelta(hours=hours_back)
            
            query = select(
                func.count(Detection.id).label("detections"),
                func.avg(Detection.num_people).label("avg_people"),
                func.avg(Detection.processing_latency_ms).label("avg_latency_ms"),
                func.avg(Detection.capture_to_detection_latency_ms).label("avg_capture_latency_ms"),
            ).where(Detection.timestamp >= cutoff_time)
            
            if camera_id:
                query = query.where(Detection.camera_id == camera_id)
            
            result = await self.db.execute(query)
            row = result.first()
            
            return {
                "time_range_hours": hours_back,
                "total_detections": row[0] or 0,
                "avg_people_per_frame": float(row[1]) if row[1] else 0.0,
                "avg_processing_latency_ms": float(row[2]) if row[2] else 0.0,
                "avg_capture_latency_ms": float(row[3]) if row[3] else 0.0,
            }
        except Exception as e:
            logger.error(f"Failed to get metrics for time range: {e}")
            raise DatabaseError(f"Failed to get metrics for time range: {str(e)}")
