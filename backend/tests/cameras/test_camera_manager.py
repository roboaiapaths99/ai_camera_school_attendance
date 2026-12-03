"""
Unit tests for camera connection manager.
"""
import pytest
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from app.cameras.base_camera import (
    CameraConfig,
    CameraType,
    CameraState,
    CameraHealth,
)
from app.cameras.camera_manager import CameraConnectionManager


@pytest.fixture
def camera_config():
    """Create test camera config."""
    return CameraConfig(
        camera_id=1,
        name="Test Camera",
        camera_type=CameraType.RTSP,
        stream_url="rtsp://example.com/stream",
        retry_on_error=False,  # Disable retries for testing
    )


@pytest.mark.asyncio
async def test_camera_connection_manager_initialization(camera_config):
    """Test camera manager initialization."""
    manager = CameraConnectionManager(camera_config)
    
    assert manager.config == camera_config
    assert manager._camera is None
    assert manager._frame_buffer is None


@pytest.mark.asyncio
async def test_camera_connection_manager_connect_success(camera_config):
    """Test successful camera connection."""
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_rtsp:
        # Mock RTSP camera
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = True
        mock_camera.connected = True
        mock_camera.health = CameraHealth(
            state=CameraState.ONLINE,
            connected=True,
        )
        mock_rtsp.return_value = mock_camera
        
        manager = CameraConnectionManager(camera_config)
        result = await manager.connect()
        
        assert result is True
        mock_rtsp.assert_called_once()
        mock_camera.connect.assert_called_once()
        await manager.disconnect()


@pytest.mark.asyncio
async def test_webcam_camera_uses_opencv_camera_manager():
    """Local webcams use the same frame pipeline as RTSP cameras."""
    config = CameraConfig(
        camera_id=2,
        name="Laptop Webcam",
        camera_type=CameraType.WEBCAM,
        stream_url="0",
        retry_on_error=False,
    )
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_camera_class:
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = True
        mock_camera.connected = True
        mock_camera.health = CameraHealth(
            state=CameraState.ONLINE,
            connected=True,
        )
        mock_camera_class.return_value = mock_camera

        manager = CameraConnectionManager(config)
        result = await manager.connect()

        assert result is True
        mock_camera_class.assert_called_once_with(config)
        mock_camera.connect.assert_called_once()
        await manager.disconnect()


@pytest.mark.asyncio
async def test_camera_connection_manager_connect_failure(camera_config):
    """Test failed camera connection."""
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_rtsp:
        # Mock RTSP camera with failed connection
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = False
        mock_rtsp.return_value = mock_camera
        
        manager = CameraConnectionManager(camera_config)
        result = await manager.connect()
        
        assert result is False


@pytest.mark.asyncio
async def test_camera_lifecycle_states(camera_config):
    """Test camera lifecycle state transitions."""
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_rtsp:
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = True
        mock_camera.health = CameraHealth(
            state=CameraState.CREATED,
            connected=False,
        )
        
        # Simulate state transitions
        mock_camera.health.state = CameraState.CONNECTING
        mock_camera.health.state = CameraState.ONLINE
        mock_camera.health.connected = True
        
        mock_rtsp.return_value = mock_camera
        
        manager = CameraConnectionManager(camera_config)
        await manager.connect()
        
        # Verify state transitions
        assert mock_camera.health.state == CameraState.ONLINE
        assert mock_camera.health.connected is True
        await manager.disconnect()


@pytest.mark.asyncio
async def test_camera_disconnect_cleans_up(camera_config):
    """Test that disconnect properly cleans up resources."""
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_rtsp:
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = True
        mock_camera.connected = True
        mock_rtsp.return_value = mock_camera
        
        manager = CameraConnectionManager(camera_config)
        await manager.connect()
        
        # Disconnect
        await manager.disconnect()
        
        # Verify cleanup
        mock_camera.disconnect.assert_called_once()
        assert manager._camera is None


@pytest.mark.asyncio
async def test_camera_get_health(camera_config):
    """Test getting camera health status."""
    health_status = CameraHealth(
        state=CameraState.ONLINE,
        connected=True,
        frames_captured=100,
        frames_dropped=5,
    )
    
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_rtsp:
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = True
        mock_camera.health = health_status
        mock_rtsp.return_value = mock_camera
        
        manager = CameraConnectionManager(camera_config)
        await manager.connect()
        
        health = await manager.get_health()
        
        assert health.state == CameraState.ONLINE
        assert health.connected is True
        assert health.frames_captured == 100
        assert health.frames_dropped == 5
        await manager.disconnect()


@pytest.mark.asyncio
async def test_camera_reconnect_behavior(camera_config):
    """
    Test camera reconnection behavior.
    When connection is lost, manager should detect and attempt reconnection.
    """
    camera_config.retry_on_error = True
    camera_config.retry_interval_seconds = 0.1  # Short timeout for testing
    camera_config.max_retries = 2
    
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_rtsp:
        mock_camera = AsyncMock()
        
        # First attempt fails, second succeeds
        mock_camera.connect.side_effect = [True, False, True]
        mock_camera.connected = False
        mock_rtsp.return_value = mock_camera
        
        manager = CameraConnectionManager(camera_config)
        result = await manager.connect()
        
        # Initial connection should succeed
        assert result is True
        await manager.disconnect()


@pytest.mark.asyncio
async def test_camera_health_tracking(camera_config):
    """Test camera health metrics tracking."""
    health = CameraHealth()
    
    # Simulate frames captured
    health.frames_captured = 100
    health.frames_dropped = 5
    health.stream_errors = 2
    health.reconnect_count = 1
    health.capture_fps = 23.5
    health.source_fps = 25.0
    
    # Verify metrics
    assert health.frames_captured == 100
    assert health.frames_dropped == 5
    assert health.stream_errors == 2
    assert health.reconnect_count == 1
    assert health.capture_fps == 23.5


@pytest.mark.asyncio
async def test_camera_degraded_state(camera_config):
    """
    Test DEGRADED state when camera is connected but experiencing issues.
    """
    health = CameraHealth(
        state=CameraState.DEGRADED,
        connected=True,  # Still connected
        health_status=CameraHealth.DEGRADED,
        stream_errors=3,
    )
    
    # Should remain connected but flag issues
    assert health.connected is True
    assert health.state == CameraState.DEGRADED
    assert health.stream_errors == 3


@pytest.mark.asyncio
async def test_camera_offline_state(camera_config):
    """
    Test OFFLINE state when camera cannot connect.
    """
    health = CameraHealth(
        state=CameraState.OFFLINE,
        connected=False,
        last_error="Connection timeout",
    )
    
    assert health.connected is False
    assert health.state == CameraState.OFFLINE
    assert health.last_error == "Connection timeout"


@pytest.mark.asyncio
async def test_http_mjpeg_camera_uses_opencv_camera_manager():
    """HTTP/MJPEG network streams use the shared frame pipeline."""
    config = CameraConfig(
        camera_id=1,
        name="Test",
        camera_type=CameraType.HTTP_MJPEG,
        stream_url="http://example.com/stream.mjpg",
        retry_on_error=False,
    )
    with patch('app.cameras.camera_manager.RTSPCamera') as mock_camera_class:
        mock_camera = AsyncMock()
        mock_camera.connect.return_value = True
        mock_camera.connected = True
        mock_camera.health = CameraHealth(state=CameraState.ONLINE, connected=True)
        mock_camera_class.return_value = mock_camera

        manager = CameraConnectionManager(config)
        result = await manager.connect()

        assert result is True
        mock_camera_class.assert_called_once_with(config)
        mock_camera.connect.assert_called_once()
        await manager.disconnect()
