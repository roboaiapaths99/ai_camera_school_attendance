"""
Camera connection manager.
Handles camera lifecycle, reconnection logic, and health tracking.
"""
import asyncio
from datetime import datetime
from time import monotonic
from typing import Dict, Optional

from app.cameras.base_camera import (
    CameraProtocol,
    CameraConfig,
    CameraState,
    CameraType,
    CameraHealth,
)
from app.cameras.rtsp_camera import RTSPCamera
from app.cameras.frame_buffer import FrameBuffer
from app.cameras.stream_pipeline import RealtimeStreamPipeline, CameraWatchdog
from app.logging import get_logger

logger = get_logger(__name__)


class CameraConnectionManager:
    """
    Manages camera connection lifecycle.
    Handles:
    - Connection establishment with retry logic
    - State transitions
    - Reconnection on failure
    - Clean shutdown
    """
    
    def __init__(self, config: CameraConfig):
        self.config = config
        self._camera: Optional[CameraProtocol] = None
        self._frame_buffer: Optional[FrameBuffer] = None
        self._pipeline: Optional[RealtimeStreamPipeline] = None
        self._watchdog: Optional[CameraWatchdog] = None
        self._monitor_task: Optional[asyncio.Task] = None
        self._shutdown_event = asyncio.Event()
        self._last_submitted_frame_id: Optional[int] = None
        self._opened_at = 0.0
        self._reconnect_count = 0
    
    async def connect(self) -> bool:
        """
        Connect to camera and start frame capture.
        Returns True on success, False on failure.
        """
        try:
            logger.info(
                f"Connecting to camera: {self.config.name}",
                extra={"extra_fields": {"camera": self.config.to_dict()}}
            )
            
            # Create camera instance based on type
            if self.config.camera_type in {
                CameraType.RTSP, CameraType.WEBCAM, CameraType.HTTP_MJPEG
            }:
                self._camera = RTSPCamera(self.config)
            else:
                logger.error(
                    f"Unsupported camera type: {self.config.camera_type}",
                    extra={"extra_fields": {"camera_id": self.config.camera_id}}
                )
                return False
            
            # Attempt connection
            if not await self._camera.connect():
                logger.warning(
                    f"Failed to connect to camera: {self.config.name}",
                    extra={"extra_fields": {"camera_id": self.config.camera_id}}
                )
                return False
            
            # Initialize bounded buffer and realtime pipeline
            self._pipeline = RealtimeStreamPipeline(
                camera_id=self.config.camera_id,
                max_buffer_size=self.config.max_buffer_size,
                target_processing_fps=self.config.target_processing_fps,
                frame_drop_policy="latest",
                reconnect_timeout_seconds=self.config.reconnect_timeout_seconds,
                read_timeout_seconds=self.config.read_timeout_seconds,
            )
            self._watchdog = CameraWatchdog(
                camera_id=self.config.camera_id,
                timeout_seconds=self.config.freshness_timeout_seconds,
            )
            
            # Start monitor task
            self._opened_at = monotonic()
            self._shutdown_event.clear()
            self._monitor_task = asyncio.create_task(self._monitor_connection())
            
            logger.info(
                f"Connected to camera: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
            
            return True
        
        except Exception as e:
            logger.error(
                f"Unexpected error connecting to camera: {str(e)}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
            return False
    
    async def disconnect(self) -> None:
        """Disconnect from camera and stop frame capture."""
        try:
            logger.info(
                f"Disconnecting from camera: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
            
            # Signal shutdown
            self._shutdown_event.set()
            
            # Cancel monitor task
            if self._monitor_task and not self._monitor_task.done():
                self._monitor_task.cancel()
                try:
                    await asyncio.wait_for(self._monitor_task, timeout=2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass
            
            # Disconnect camera
            if self._camera:
                await self._camera.disconnect()
                self._camera = None
            
            self._pipeline = None
            self._watchdog = None
            self._frame_buffer = None
            self._last_submitted_frame_id = None
            
            logger.info(
                f"Disconnected from camera: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
        
        except Exception as e:
            logger.error(
                f"Error disconnecting from camera: {str(e)}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
    
    async def get_health(self) -> CameraHealth:
        """Get camera health status."""
        if self._camera:
            self._camera.health.reconnect_count = self._reconnect_count
            return self._camera.health
        
        return CameraHealth(
            state=CameraState.RECONNECTING if self._monitor_task and not self._monitor_task.done() else CameraState.OFFLINE,
            connected=False,
            reconnect_count=self._reconnect_count,
        )

    async def get_diagnostics(self) -> dict:
        """Return realtime stream diagnostics, including latency and watchdog status."""
        health = await self.get_health()
        pipeline_stats = self._pipeline.get_stats() if self._pipeline else {}
        watchdog_ok = self._watchdog.is_healthy() if self._watchdog else False
        latest = self._pipeline.get_latest_frame() if self._pipeline else None
        if latest:
            health.frame_age_ms = max(0.0, (datetime.utcnow() - (latest.local_capture_timestamp or latest.timestamp)).total_seconds() * 1000.0)
        health.health_score = 1.0 if watchdog_ok else 0.0
        return {
            "camera_id": self.config.camera_id,
            "name": self.config.name,
            "state": health.state.value,
            "connected": health.connected,
            "health_status": health.health_status.value if health.health_status else "unknown",
            "watchdog_ok": watchdog_ok,
            "reconnect_count": health.reconnect_count,
            "consecutive_errors": health.consecutive_errors,
            "last_frame_timestamp": health.last_frame_timestamp.isoformat() if health.last_frame_timestamp else None,
            "last_successful_decode": health.last_successful_decode.isoformat() if health.last_successful_decode else None,
            "stream_errors": health.stream_errors,
            "frames_captured": health.frames_captured,
            "frames_dropped": health.frames_dropped,
            "capture_fps": health.capture_fps,
            "source_fps": health.source_fps,
            "last_error": health.last_error,
            "backend": self.config.video_backend,
            "stream_url_without_credentials": self.config.to_dict()["stream_url"],
            "ai_status": "unknown",
            **pipeline_stats,
        }

    async def consume_latest_frame(self):
        """Consume only the newest available frame, skipping stale ones."""
        if not self._pipeline:
            return None
        return self._pipeline.consume_latest()

    async def consume_latest_batch(self, batch_size: int):
        """Consume a bounded newest batch for batch-capable inference."""
        if not self._pipeline:
            return []
        return self._pipeline.consume_latest_batch(batch_size)

    async def get_latest_frame(self):
        """Return the newest frame bytes for preview consumers."""
        if not self._pipeline or not self._watchdog or not self._watchdog.is_healthy():
            return None
        return self._pipeline.get_latest_frame()
    
    async def get_latest_frame_metadata(self) -> Optional[dict]:
        """Get metadata of the latest frame."""
        if not self._pipeline:
            return None
        frame = self._pipeline.get_latest_frame()
        if frame:
            return {
                "frame_id": frame.frame_id,
                "timestamp": frame.timestamp.isoformat(),
                "width": frame.width,
                "height": frame.height,
                "encoding": frame.encoding,
                "processing_latency_ms": frame.processing_latency_ms,
            }
        
        return None
    
    async def _monitor_connection(self) -> None:
        """
        Monitor camera connection and handle reconnection.
        Runs in background task.
        """
        retry_count = 0
        
        while not self._shutdown_event.is_set():
            try:
                # Check if camera is still connected
                if self._camera and self._camera.connected:
                    # Capture frames continuously without blocking AI consumers.
                    frame = await self._camera.capture_frame()
                    if frame is not None and frame.frame_id != self._last_submitted_frame_id:
                        self._last_submitted_frame_id = frame.frame_id
                        if self._pipeline:
                            self._pipeline.submit(frame)
                            self._watchdog.update(frame)

                    if (self._watchdog and not self._watchdog.is_healthy()
                            and monotonic() - self._opened_at >= self.config.freshness_timeout_seconds):
                        self._camera.health.connected = False
                        self._camera._update_state(CameraState.RECONNECTING)
                    
                    # Small delay to prevent busy-waiting while keeping the loop responsive.
                    await asyncio.sleep(0.01)
                    retry_count = 0
                
                else:
                    # Connection lost, attempt reconnection
                    if self._camera:
                        logger.warning(
                            f"Camera connection lost: {self.config.name}",
                            extra={"extra_fields": {"camera_id": self.config.camera_id}}
                        )
                        
                        # Cleanup old connection
                        await self._camera.disconnect()
                        self._camera = None
                        self._pipeline = None
                    
                    # Attempt reconnection
                    if not self.config.retry_on_error:
                        logger.info(
                            f"Reconnection disabled for camera: {self.config.name}",
                            extra={"extra_fields": {"camera_id": self.config.camera_id}}
                        )
                        break
                    
                    # Check max retries
                    if self.config.max_retries > 0 and retry_count >= self.config.max_retries:
                        logger.error(
                            f"Max retries exceeded for camera: {self.config.name}",
                            extra={"extra_fields": {
                                "camera_id": self.config.camera_id,
                                "max_retries": self.config.max_retries,
                            }}
                        )
                        break
                    
                    # Wait before retrying
                    retry_interval = min(
                        self.config.retry_interval_seconds * (2 ** retry_count),  # Exponential backoff
                        300  # Cap at 5 minutes
                    )
                    
                    logger.info(
                        f"Reconnecting to camera: {self.config.name} (attempt {retry_count + 1})",
                        extra={"extra_fields": {
                            "camera_id": self.config.camera_id,
                            "retry_interval_seconds": retry_interval,
                        }}
                    )
                    
                    await asyncio.sleep(min(retry_interval, self.config.max_reconnect_delay_seconds))
                    retry_count += 1
                    
                    # Attempt to reconnect
                    if await self._connect_camera():
                        self._reconnect_count += 1
                        retry_count = 0
            
            except asyncio.CancelledError:
                logger.debug(
                    f"Monitor task cancelled: {self.config.name}",
                    extra={"extra_fields": {"camera_id": self.config.camera_id}}
                )
                break
            
            except Exception as e:
                logger.error(
                    f"Unexpected error in monitor task: {str(e)}",
                    extra={"extra_fields": {"camera_id": self.config.camera_id}}
                )
                await asyncio.sleep(1.0)
    
    async def _connect_camera(self) -> bool:
        """Attempt to connect to camera (internal)."""
        try:
            if self.config.camera_type in {
                CameraType.RTSP, CameraType.WEBCAM, CameraType.HTTP_MJPEG
            }:
                self._camera = RTSPCamera(self.config)
            else:
                return False
            
            if await self._camera.connect():
                self._pipeline = RealtimeStreamPipeline(
                    camera_id=self.config.camera_id,
                    max_buffer_size=self.config.max_buffer_size,
                    target_processing_fps=self.config.target_processing_fps,
                    frame_drop_policy="latest",
                    reconnect_timeout_seconds=self.config.reconnect_timeout_seconds,
                    read_timeout_seconds=self.config.read_timeout_seconds,
                )
                self._watchdog = CameraWatchdog(self.config.camera_id, self.config.freshness_timeout_seconds)
                self._last_submitted_frame_id = None
                self._opened_at = monotonic()
                logger.info(
                    f"Reconnected to camera: {self.config.name}",
                    extra={"extra_fields": {"camera_id": self.config.camera_id}}
                )
                return True
            
            return False
        
        except Exception as e:
            logger.error(
                f"Error connecting to camera: {str(e)}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
            return False
