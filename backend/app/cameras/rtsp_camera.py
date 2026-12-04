"""OpenCV camera implementation for RTSP streams and local webcams."""
import asyncio
import cv2
import sys
import time
from datetime import datetime, timezone
from typing import Optional
from threading import Event, Lock, Thread

from app.cameras.base_camera import (
    CameraProtocol,
    CameraConfig,
    CameraType,
    CameraState,
    CameraHealth,
    CameraHealthStatus,
    FrameData,
)
from app.logging import get_logger

logger = get_logger(__name__)


def open_webcam(device_index: int):
    """Prefer DirectShow for Windows webcams, then let OpenCV choose a backend."""
    if sys.platform == "win32":
        capture = cv2.VideoCapture(device_index, cv2.CAP_DSHOW)
        if capture.isOpened():
            return capture
        capture.release()
    return cv2.VideoCapture(device_index)


class RTSPCamera(CameraProtocol):
    """RTSP camera implementation using OpenCV."""
    
    def __init__(self, config: CameraConfig):
        super().__init__(config)
        self._cap = None
        self._frame_thread = None
        self._stop_event = Event()
        self._health_lock = Lock()
        self._current_frame: Optional[FrameData] = None
        self._last_frame_time = time.time()
        self._fps_samples = []
        self._max_fps_samples = 30
        self._last_published_frame_id: Optional[int] = None
        self._health.backend = config.video_backend
        self._source_label = (
            f"webcam index {config.stream_url}"
            if config.camera_type == CameraType.WEBCAM
            else "HTTP/MJPEG stream"
            if config.camera_type == CameraType.HTTP_MJPEG
            else "RTSP stream"
        )
    
    async def connect(self) -> bool:
        """
        Open an RTSP stream or local webcam using OpenCV.
        """
        try:
            logger.info(
                f"Opening {self._source_label} for camera: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
            self._update_state(CameraState.CONNECTING)
            
            self._cap = await asyncio.to_thread(self._create_video_capture)
            
            if self._cap is None or not self._cap.isOpened():
                raise RuntimeError(f"Could not open {self._source_label}")
            
            # Try to read a frame with timeout
            loop = asyncio.get_event_loop()
            ret = await asyncio.wait_for(
                loop.run_in_executor(None, self._try_read_frame),
                timeout=self.config.connect_timeout_seconds
            )
            
            if not ret:
                self._cap.release()
                self._cap = None
                raise RuntimeError(f"Could not read a frame from {self._source_label}")
            
            # Get camera properties
            width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            self._health.resolution = f"{width}x{height}"
            
            logger.info(
                f"Connected to camera: {self.config.name} ({width}x{height})",
                extra={"extra_fields": {
                    "camera_id": self.config.camera_id,
                    "resolution": f"{width}x{height}"
                }}
            )
            
            # Update health
            self._health.connected = True
            self._health.connection_time = datetime.utcnow()
            self._health.consecutive_errors = 0
            self._update_state(CameraState.ONLINE)
            
            # Start frame capture thread
            self._stop_event.clear()
            self._frame_thread = Thread(target=self._frame_capture_loop, daemon=True)
            self._frame_thread.start()
            
            return True
        
        except asyncio.TimeoutError:
            error_msg = f"Connection timeout after {self.config.connect_timeout_seconds}s"
            logger.error(error_msg, extra={"extra_fields": {"camera_id": self.config.camera_id}})
            self._update_error(error_msg)
            self._update_state(CameraState.OFFLINE)
            if self._cap:
                self._cap.release()
                self._cap = None
            return False

        except Exception as e:
            error_msg = f"Failed to connect to camera: {str(e)}"
            logger.error(error_msg, extra={"extra_fields": {"camera_id": self.config.camera_id}})
            self._update_error(error_msg)
            self._update_state(CameraState.OFFLINE)

            if self._cap:
                self._cap.release()
                self._cap = None

            return False

    def _create_video_capture(self):
        """Create a capture using a device index for webcams or a stream URL otherwise."""
        if self.config.camera_type == CameraType.WEBCAM:
            device_index = int(self.config.stream_url)
            if device_index < 0:
                raise ValueError("Webcam index must be zero or greater")
            return open_webcam(device_index)

        backend_api = {
            "ffmpeg": getattr(cv2, "CAP_FFMPEG", None),
            "gstreamer": getattr(cv2, "CAP_GSTREAMER", None),
        }.get(self.config.video_backend, cv2.CAP_FFMPEG)
        timeouts = [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(self.config.connect_timeout_seconds * 1000),
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(self.config.read_timeout_seconds * 1000),
        ]
        return cv2.VideoCapture(self.config.stream_url, backend_api, timeouts)
    
    async def disconnect(self) -> None:
        """Close RTSP connection gracefully."""
        try:
            logger.info(
                f"Disconnecting from RTSP camera: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
            
            # Signal frame thread to stop
            self._stop_event.set()
            
            # Wait for frame thread to stop
            if self._frame_thread and self._frame_thread.is_alive():
                await asyncio.to_thread(self._frame_thread.join, self.config.read_timeout_seconds + 1)
            
            # Release VideoCapture
            if self._cap:
                await asyncio.to_thread(self._cap.release)
                self._cap = None
            
            # Update health
            self._health.connected = False
            self._update_state(CameraState.OFFLINE)
            
            logger.info(
                f"Disconnected from RTSP camera: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
        
        except Exception as e:
            logger.error(
                f"Error disconnecting from RTSP camera: {str(e)}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
    
    async def capture_frame(self) -> Optional[FrameData]:
        """
        Get the most recent captured frame (latest-frame policy).
        Non-blocking: Returns immediately with cached frame.
        """
        return self._current_frame
    
    async def close(self) -> None:
        """Close and cleanup resources."""
        await self.disconnect()
    
    def _try_read_frame(self) -> bool:
        """Try to read a frame from the stream (blocking)."""
        try:
            ret, _ = self._cap.read()
            return ret
        except Exception:
            return False
    
    def _frame_capture_loop(self) -> None:
        """
        Continuously capture frames in background thread.
        Implements bounded latest-frame buffer pattern.
        Drops stale frames, never accumulates latency.
        """
        try:
            while not self._stop_event.is_set():
                if not self._cap or not self._cap.isOpened():
                    # Connection lost
                    with self._health_lock:
                        self._health.connected = False
                        if self._health.state in (CameraState.ONLINE, CameraState.DEGRADED):
                            self._update_state(CameraState.RECONNECTING)
                    time.sleep(0.1)
                    continue
                
                try:
                    # Read frame with timeout
                    ret, frame = self._cap.read()
                    
                    if not ret or frame is None:
                        # Failed to read frame
                        error_msg = f"Could not read a frame from {self._source_label}"
                        with self._health_lock:
                            self._update_error(error_msg)
                            self._health.consecutive_errors += 1
                            
                            if self._health.consecutive_errors >= 10:
                                self._health.connected = False
                                self._update_state(CameraState.RECONNECTING)
                            elif self._health.state == CameraState.ONLINE:
                                self._update_state(CameraState.DEGRADED)
                        
                        time.sleep(0.1)
                        continue
                    
                    # Calculate FPS
                    current_time = time.time()
                    time_delta = current_time - self._last_frame_time
                    self._last_frame_time = current_time
                    
                    if time_delta > 0:
                        current_fps = 1.0 / time_delta
                        self._fps_samples.append(current_fps)
                        
                        # Keep only last N samples
                        if len(self._fps_samples) > self._max_fps_samples:
                            self._fps_samples.pop(0)
                        
                        # Update average FPS
                        if self._fps_samples:
                            with self._health_lock:
                                self._health.capture_fps = sum(self._fps_samples) / len(self._fps_samples)
                    
                    # Create frame data
                    frame_data = FrameData(
                        frame_id=self._frame_counter,
                        timestamp=datetime.utcnow(),
                        data=frame,
                        width=frame.shape[1],
                        height=frame.shape[0],
                        encoding="bgr24",
                        processing_latency_ms=time_delta * 1000,
                        source_timestamp=datetime.utcnow(),
                        local_capture_timestamp=datetime.utcnow(),
                        decode_timestamp=datetime.utcnow(),
                    )
                    
                    self._frame_counter += 1
                    self._health.frames_captured += 1
                    self._health.last_frame_timestamp = frame_data.timestamp
                    self._health.last_successful_decode = frame_data.decode_timestamp
                    self._health.consecutive_errors = 0
                    self._health.health_score = 1.0
                    self._health.health_status = CameraHealthStatus.HEALTHY
                    
                    # Update state to ONLINE if was DEGRADED
                    if self._health.state == CameraState.DEGRADED:
                        self._update_state(CameraState.ONLINE)
                    
                    # Apply bounded latest-frame policy
                    # Discard previous frame (keep only the newest)
                    self._current_frame = frame_data
                
                except Exception as e:
                    error_msg = f"Error capturing frame: {str(e)}"
                    self._update_error(error_msg)
                    logger.warning(
                        error_msg,
                        extra={"extra_fields": {"camera_id": self.config.camera_id}}
                    )
                    time.sleep(0.1)
        
        except Exception as e:
            logger.error(
                f"Frame capture thread error: {str(e)}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
        
        finally:
            logger.debug(
                f"Frame capture thread stopped: {self.config.name}",
                extra={"extra_fields": {"camera_id": self.config.camera_id}}
            )
