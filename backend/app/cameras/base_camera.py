"""
Camera abstraction and types.
Defines protocol-agnostic interface for all camera implementations.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional, Dict, Any
import json
from urllib.parse import urlsplit, urlunsplit


class CameraType(str, Enum):
    """Supported camera types."""
    RTSP = "rtsp"
    WEBCAM = "webcam"
    ONVIF = "onvif"
    HTTP_MJPEG = "http_mjpeg"
    NVR_CHANNEL = "nvr_channel"


class CameraState(str, Enum):
    """Camera connection lifecycle states."""
    CREATED = "created"              # Initial state, not connected
    CONNECTING = "connecting"        # Attempting to connect
    ONLINE = "online"                # Connected and streaming
    DEGRADED = "degraded"            # Connected but experiencing issues
    RECONNECTING = "reconnecting"    # Lost connection, attempting to reconnect
    OFFLINE = "offline"              # Disconnected, idle


class CameraHealthStatus(str, Enum):
    """Camera health status."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass
class FrameData:
    """A captured video frame with metadata."""
    
    frame_id: int                          # Sequential frame number
    timestamp: datetime                    # UTC timestamp
    data: Any                              # Decoded NumPy frame or encoded bytes at an API boundary
    width: Optional[int] = None            # Frame width
    height: Optional[int] = None           # Frame height
    encoding: str = "raw"                  # Encoding format (raw, h264, mjpeg)
    capture_latency_ms: Optional[float] = None      # Time from camera exposure to local capture
    decode_latency_ms: Optional[float] = None       # Time spent decoding compressed frame
    queue_latency_ms: Optional[float] = None        # Time waiting in bounded queue
    processing_latency_ms: Optional[float] = None   # Time spent by AI consumer processing the frame
    end_to_end_latency_ms: Optional[float] = None   # Total latency from source capture to AI consumption
    source_timestamp: Optional[datetime] = None
    local_capture_timestamp: Optional[datetime] = None
    decode_timestamp: Optional[datetime] = None
    processing_start_timestamp: Optional[datetime] = None
    processing_end_timestamp: Optional[datetime] = None
    frame_age_at_processing_ms: Optional[float] = None


@dataclass
class CameraHealth:
    """Camera health information."""
    
    state: CameraState = CameraState.CREATED
    connected: bool = False
    health_status: CameraHealthStatus = CameraHealthStatus.UNHEALTHY
    
    # Timing
    last_frame_timestamp: Optional[datetime] = None
    last_error_timestamp: Optional[datetime] = None
    connection_time: Optional[datetime] = None
    
    # Metrics
    frames_captured: int = 0
    frames_dropped: int = 0
    stream_errors: int = 0
    reconnect_count: int = 0
    
    # Performance
    source_fps: float = 0.0           # Expected FPS from camera
    capture_fps: float = 0.0          # Actual capture FPS
    last_error: Optional[str] = None
    last_successful_decode: Optional[datetime] = None
    consecutive_errors: int = 0
    backend: str = "opencv"
    resolution: Optional[str] = None
    codec: Optional[str] = None
    frame_age_ms: float = 0.0
    health_score: float = 0.0
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "state": self.state.value,
            "connected": self.connected,
            "health_status": self.health_status.value,
            "last_frame_timestamp": self.last_frame_timestamp.isoformat() if self.last_frame_timestamp else None,
            "last_error_timestamp": self.last_error_timestamp.isoformat() if self.last_error_timestamp else None,
            "connection_time": self.connection_time.isoformat() if self.connection_time else None,
            "frames_captured": self.frames_captured,
            "frames_dropped": self.frames_dropped,
            "stream_errors": self.stream_errors,
            "reconnect_count": self.reconnect_count,
            "source_fps": self.source_fps,
            "capture_fps": self.capture_fps,
            "last_error": self.last_error,
            "last_successful_decode": self.last_successful_decode.isoformat() if self.last_successful_decode else None,
            "consecutive_errors": self.consecutive_errors,
            "backend": self.backend,
            "resolution": self.resolution,
            "codec": self.codec,
            "frame_age_ms": self.frame_age_ms,
            "health_score": self.health_score,
        }

@dataclass
class CameraConfig:
    """Camera configuration."""
    
    camera_id: int                           # Database ID
    name: str                               # Display name
    camera_type: CameraType                # Type (RTSP, ONVIF, etc.)
    stream_url: str                         # Stream URL
    username: Optional[str] = None          # Credentials
    password: Optional[str] = None
    location: Optional[str] = None          # Location description
    
    # Connection parameters
    connect_timeout_seconds: float = 10.0   # Connection timeout
    read_timeout_seconds: float = 30.0      # Read timeout
    reconnect_timeout_seconds: float = 30.0 # Watchdog timeout before reconnect
    buffer_size: int = 10                  # Legacy metadata buffer setting
    frame_ttl_seconds: int = 5              # Frame time-to-live in buffer
    max_buffer_size: int = 1               # Explicit queue limit for realtime pipeline
    frame_drop_policy: str = "latest"      # Prefer newest frame over backlog growth
    target_processing_fps: float = 8.0     # Desired AI processing throughput
    
    # Performance parameters
    expected_fps: float = 25.0               # Expected source FPS
    retry_on_error: bool = True
    retry_interval_seconds: int = 5
    max_retries: int = 0  # 0 = infinite retries
    low_latency_mode: bool = True
    video_backend: str = "opencv"
    freshness_timeout_seconds: float = 3.0
    reconnect_delay_seconds: float = 1.0
    max_reconnect_delay_seconds: float = 30.0
    health_check_interval_seconds: float = 1.0
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for logging."""
        return {
            "camera_id": self.camera_id,
            "name": self.name,
            "camera_type": self.camera_type.value,
            "stream_url": self._redacted_stream_url()[:50] + ("..." if len(self._redacted_stream_url()) > 50 else ""),
            "location": self.location,
            "expected_fps": self.expected_fps,
            "buffer_size": self.buffer_size,
        }

    def _redacted_stream_url(self) -> str:
        parsed = urlsplit(self.stream_url)
        host = parsed.hostname or parsed.netloc
        if parsed.port:
            host += f":{parsed.port}"
        return urlunsplit((parsed.scheme, host, parsed.path, parsed.query, parsed.fragment))


    CameraHealth.DEGRADED = CameraHealthStatus.DEGRADED


class CameraProtocol(ABC):
    """Abstract base protocol for all camera implementations."""
    
    def __init__(self, config: CameraConfig):
        self.config = config
        self._health = CameraHealth(
            state=CameraState.CREATED,
            source_fps=config.expected_fps,
        )
        self._frame_counter = 0
    
    @property
    def health(self) -> CameraHealth:
        """Get current health status."""
        return self._health
    
    @property
    def state(self) -> CameraState:
        """Get current state."""
        return self._health.state
    
    @property
    def connected(self) -> bool:
        """Check if camera is connected."""
        return self._health.connected
    
    @abstractmethod
    async def connect(self) -> bool:
        """
        Establish camera connection.
        Returns True on success, False on failure.
        """
        pass
    
    @abstractmethod
    async def disconnect(self) -> None:
        """Close camera connection gracefully."""
        pass
    
    @abstractmethod
    async def capture_frame(self) -> Optional[FrameData]:
        """
        Capture a single frame from the stream.
        Returns FrameData on success, None on failure.
        
        Non-blocking: Should return quickly even if stream is slow.
        """
        pass
    
    @abstractmethod
    async def close(self) -> None:
        """Close and cleanup resources."""
        pass
    
    def _update_state(self, state: CameraState) -> None:
        """Update camera state."""
        self._health.state = state
    
    def _update_error(self, error: str) -> None:
        """Record an error."""
        self._health.last_error = error
        self._health.last_error_timestamp = datetime.utcnow()
        self._health.stream_errors += 1
        self._health.health_status = CameraHealthStatus.DEGRADED
