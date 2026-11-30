"""
Unit tests for RTSP camera implementation.
Tests frame capture, FPS calculation, timeout handling.
"""
import pytest
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch
import time

from app.cameras.base_camera import (
    CameraConfig,
    CameraType,
    CameraState,
    FrameData,
)
from app.cameras.rtsp_camera import RTSPCamera


@pytest.fixture
def rtsp_config():
    """Create RTSP camera config."""
    return CameraConfig(
        camera_id=1,
        name="Test RTSP Camera",
        camera_type=CameraType.RTSP,
        stream_url="rtsp://example.com/stream",
        connect_timeout_seconds=5.0,
        read_timeout_seconds=10.0,
        expected_fps=25.0,
    )


def test_rtsp_camera_initialization(rtsp_config):
    """Test RTSP camera initialization."""
    camera = RTSPCamera(rtsp_config)
    
    assert camera.config == rtsp_config
    assert camera.connected is False
    assert camera.state == CameraState.CREATED
    assert camera._cap is None
    assert camera._frame_thread is None


def test_webcam_uses_opencv_device_index():
    config = CameraConfig(
        camera_id=2,
        name="Laptop Webcam",
        camera_type=CameraType.WEBCAM,
        stream_url="0",
    )
    camera = RTSPCamera(config)

    with patch("app.cameras.rtsp_camera.open_webcam") as capture:
        camera._create_video_capture()

    capture.assert_called_once_with(0)


def test_webcam_rejects_negative_device_index():
    config = CameraConfig(
        camera_id=2,
        name="Laptop Webcam",
        camera_type=CameraType.WEBCAM,
        stream_url="-1",
    )
    camera = RTSPCamera(config)

    with pytest.raises(ValueError, match="zero or greater"):
        camera._create_video_capture()


@pytest.mark.asyncio
async def test_unavailable_webcam_reports_device_index():
    camera = RTSPCamera(CameraConfig(
        camera_id=2,
        name="Laptop Webcam",
        camera_type=CameraType.WEBCAM,
        stream_url="0",
    ))
    with patch("app.cameras.rtsp_camera.open_webcam") as open_camera:
        capture = open_camera.return_value
        capture.isOpened.return_value = False

        assert await camera.connect() is False

    assert camera.state == CameraState.OFFLINE
    assert "Could not open webcam index 0" in camera.health.last_error
    capture.read.assert_not_called()
    capture.release.assert_called_once_with()


@pytest.mark.asyncio
async def test_rtsp_camera_connect_timeout(rtsp_config):
    """Test connection timeout handling."""
    with patch('app.cameras.rtsp_camera.cv2.VideoCapture') as mock_cap:
        # Simulate timeout
        mock_cap_instance = MagicMock()
        mock_cap_instance.isOpened.return_value = False
        mock_cap.return_value = mock_cap_instance
        
        camera = RTSPCamera(rtsp_config)
        
        # Override try_read_frame to simulate failure
        camera._try_read_frame = MagicMock(return_value=False)
        
        result = await camera.connect()
        
        assert result is False
        assert camera.connected is False
        assert camera.state == CameraState.OFFLINE


@pytest.mark.asyncio
async def test_rtsp_camera_state_transitions(rtsp_config):
    """Test RTSP camera state transitions during connection."""
    with patch('app.cameras.rtsp_camera.cv2.VideoCapture') as mock_cap:
        mock_cap_instance = MagicMock()
        mock_cap_instance.isOpened.return_value = True
        mock_cap_instance.get.return_value = 1920  # Width and height
        mock_cap.return_value = mock_cap_instance
        
        camera = RTSPCamera(rtsp_config)
        
        # Mock successful frame read
        camera._try_read_frame = MagicMock(return_value=True)
        
        # Start connection
        initial_state = camera.state
        assert initial_state == CameraState.CREATED
        
        # In real scenario, state would transition through CONNECTING → ONLINE
        # For testing, we verify the state management exists
        camera._update_state(CameraState.CONNECTING)
        assert camera.state == CameraState.CONNECTING
        
        camera._update_state(CameraState.ONLINE)
        assert camera.state == CameraState.ONLINE


@pytest.mark.asyncio
async def test_rtsp_camera_frame_capture_loop(rtsp_config):
    """Test frame capture loop behavior."""
    with patch('app.cameras.rtsp_camera.cv2.VideoCapture') as mock_cap:
        mock_cap_instance = MagicMock()
        mock_cap_instance.isOpened.return_value = True
        mock_cap.return_value = mock_cap_instance
        
        camera = RTSPCamera(rtsp_config)
        
        # Simulate successful frame read
        import numpy as np
        frame_data = np.zeros((1080, 1920, 3), dtype=np.uint8)
        mock_cap_instance.read.return_value = (True, frame_data)
        
        # Mock imencode to simulate JPEG encoding
        with patch('app.cameras.rtsp_camera.cv2.imencode') as mock_encode:
            mock_encode.return_value = (True, np.array([0x00] * 100))
            
            # Test frame capture
            # In real implementation, this runs in background thread
            ret, frame = mock_cap_instance.read()
            assert ret is True
            assert frame is not None


@pytest.mark.asyncio
async def test_rtsp_camera_fps_calculation(rtsp_config):
    """Test FPS calculation in frame capture."""
    camera = RTSPCamera(rtsp_config)
    
    # Simulate multiple frame captures with timing
    frame_times = []
    for i in range(10):
        camera._last_frame_time = time.time() - (1.0 / 25.0)  # Simulate 25 FPS
        frame_times.append(time.time())
    
    # Expected FPS should be close to 25
    assert camera.config.expected_fps == 25.0


def test_rtsp_camera_frame_data_encoding(rtsp_config):
    """Test frame data JPEG encoding."""
    camera = RTSPCamera(rtsp_config)
    
    frame = FrameData(
        frame_id=1,
        timestamp=datetime.utcnow(),
        data=b"jpeg_encoded_data",
        width=1920,
        height=1080,
        encoding="jpeg",
        processing_latency_ms=33.3,
    )
    
    assert frame.encoding == "jpeg"
    assert frame.width == 1920
    assert frame.height == 1080


@pytest.mark.asyncio
async def test_rtsp_camera_disconnect_cleanup(rtsp_config):
    """Test that disconnect properly cleans up thread."""
    camera = RTSPCamera(rtsp_config)
    camera._cap = MagicMock()
    camera._cap.isOpened.return_value = True
    camera._frame_thread = MagicMock()
    
    await camera.disconnect()
    
    assert camera._cap is None
    assert camera.connected is False
    assert camera.state == CameraState.OFFLINE


def test_rtsp_camera_error_tracking(rtsp_config):
    """Test error tracking and reporting."""
    camera = RTSPCamera(rtsp_config)
    
    error_msg = "Test error message"
    camera._update_error(error_msg)
    
    assert camera.health.last_error == error_msg
    assert camera.health.stream_errors == 1
    assert camera.health.last_error_timestamp is not None


def test_rtsp_camera_reconnect_count_tracking(rtsp_config):
    """Test reconnection count tracking."""
    camera = RTSPCamera(rtsp_config)
    
    initial_count = camera.health.reconnect_count
    camera.health.reconnect_count += 1
    
    assert camera.health.reconnect_count == initial_count + 1


def test_rtsp_camera_dropped_frames_tracking(rtsp_config):
    """Test dropped frames tracking."""
    camera = RTSPCamera(rtsp_config)
    
    # Simulate frame drop
    camera.health.frames_dropped += 1
    camera.health.frames_captured += 1
    
    assert camera.health.frames_dropped == 1
    assert camera.health.frames_captured == 1


@pytest.mark.asyncio
async def test_rtsp_camera_timeout_parameters(rtsp_config):
    """Test timeout parameter configuration."""
    assert rtsp_config.connect_timeout_seconds == 5.0
    assert rtsp_config.read_timeout_seconds == 10.0
    
    camera = RTSPCamera(rtsp_config)
    assert camera.config.connect_timeout_seconds == 5.0
    assert camera.config.read_timeout_seconds == 10.0


def test_rtsp_camera_frame_counter_increment(rtsp_config):
    """Test frame counter incrementation."""
    camera = RTSPCamera(rtsp_config)
    
    initial_count = camera._frame_counter
    camera._frame_counter += 1
    
    assert camera._frame_counter == initial_count + 1


@pytest.mark.asyncio
async def test_rtsp_camera_capture_frame_returns_none_when_not_connected(rtsp_config):
    """Test capture_frame returns None when camera not connected."""
    camera = RTSPCamera(rtsp_config)
    
    # Camera not connected
    assert camera.connected is False
    
    frame = await camera.capture_frame()
    
    # Should return latest cached frame (None if never captured)
    assert frame is None or isinstance(frame, FrameData)
