"""
Unit tests for camera abstraction and lifecycle.
"""
import pytest
from datetime import datetime

from app.cameras.base_camera import (
    CameraConfig,
    CameraState,
    CameraHealth,
    FrameData,
    CameraType,
    CameraHealthStatus,
)


def test_camera_config_creation():
    """Test camera configuration creation."""
    config = CameraConfig(
        camera_id=1,
        name="Test Camera",
        camera_type=CameraType.RTSP,
        stream_url="rtsp://example.com/stream",
        username="user",
        password="pass",
        location="Room 101",
    )
    
    assert config.camera_id == 1
    assert config.name == "Test Camera"
    assert config.camera_type == CameraType.RTSP
    assert config.stream_url == "rtsp://example.com/stream"
    assert config.username == "user"
    assert config.password == "pass"
    assert config.location == "Room 101"


def test_camera_config_to_dict():
    """Test camera config serialization."""
    config = CameraConfig(
        camera_id=1,
        name="Test Camera",
        camera_type=CameraType.RTSP,
        stream_url="rtsp://example.com/stream" + "x" * 100,  # Long URL
        location="Room 101",
    )
    
    config_dict = config.to_dict()
    
    assert config_dict["camera_id"] == 1
    assert config_dict["name"] == "Test Camera"
    assert config_dict["camera_type"] == "rtsp"
    assert "..." in config_dict["stream_url"]  # Should be truncated


def test_camera_health_initialization():
    """Test camera health status initialization."""
    health = CameraHealth()
    
    assert health.state == CameraState.CREATED
    assert health.connected is False
    assert health.health_status == CameraHealthStatus.UNHEALTHY
    assert health.frames_captured == 0
    assert health.frames_dropped == 0
    assert health.stream_errors == 0
    assert health.reconnect_count == 0


def test_camera_health_to_dict():
    """Test camera health serialization."""
    health = CameraHealth(
        state=CameraState.ONLINE,
        connected=True,
        health_status=CameraHealthStatus.HEALTHY,
        frames_captured=100,
        stream_errors=2,
    )
    
    health_dict = health.to_dict()
    
    assert health_dict["state"] == "online"
    assert health_dict["connected"] is True
    assert health_dict["health_status"] == "healthy"
    assert health_dict["frames_captured"] == 100
    assert health_dict["stream_errors"] == 2


def test_frame_data_creation():
    """Test frame data creation."""
    timestamp = datetime.utcnow()
    frame_data = FrameData(
        frame_id=1,
        timestamp=timestamp,
        data=b"fake_frame_data",
        width=1920,
        height=1080,
        encoding="jpeg",
        processing_latency_ms=33.33,
    )
    
    assert frame_data.frame_id == 1
    assert frame_data.timestamp == timestamp
    assert frame_data.data == b"fake_frame_data"
    assert frame_data.width == 1920
    assert frame_data.height == 1080
    assert frame_data.encoding == "jpeg"
    assert frame_data.processing_latency_ms == 33.33


def test_camera_state_transitions():
    """Test camera state transitions."""
    health = CameraHealth()
    
    # Initial state
    assert health.state == CameraState.CREATED
    
    # Transition to CONNECTING
    health.state = CameraState.CONNECTING
    assert health.state == CameraState.CONNECTING
    
    # Transition to ONLINE
    health.state = CameraState.ONLINE
    health.connected = True
    assert health.state == CameraState.ONLINE
    assert health.connected is True
    
    # Transition to DEGRADED
    health.state = CameraState.DEGRADED
    assert health.state == CameraState.DEGRADED
    
    # Transition to RECONNECTING
    health.state = CameraState.RECONNECTING
    health.connected = False
    assert health.state == CameraState.RECONNECTING
    assert health.connected is False
    
    # Transition to OFFLINE
    health.state = CameraState.OFFLINE
    assert health.state == CameraState.OFFLINE


def test_camera_config_defaults():
    """Test camera config default values."""
    config = CameraConfig(
        camera_id=1,
        name="Test",
        camera_type=CameraType.RTSP,
        stream_url="rtsp://example.com/stream",
    )
    
    # Check defaults
    assert config.connect_timeout_seconds == 10.0
    assert config.read_timeout_seconds == 30.0
    assert config.buffer_size == 10
    assert config.frame_ttl_seconds == 5
    assert config.expected_fps == 25.0
    assert config.retry_on_error is True
    assert config.retry_interval_seconds == 5
    assert config.max_retries == 0  # Infinite retries


def test_camera_type_enum():
    """Test camera type enumeration."""
    assert CameraType.RTSP.value == "rtsp"
    assert CameraType.ONVIF.value == "onvif"
    assert CameraType.HTTP_MJPEG.value == "http_mjpeg"
    assert CameraType.NVR_CHANNEL.value == "nvr_channel"


def test_camera_state_enum():
    """Test camera state enumeration."""
    states = [
        CameraState.CREATED,
        CameraState.CONNECTING,
        CameraState.ONLINE,
        CameraState.DEGRADED,
        CameraState.RECONNECTING,
        CameraState.OFFLINE,
    ]
    
    state_values = [s.value for s in states]
    expected_values = [
        "created",
        "connecting",
        "online",
        "degraded",
        "reconnecting",
        "offline",
    ]
    
    assert state_values == expected_values
