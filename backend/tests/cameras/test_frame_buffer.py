"""
Unit tests for bounded frame buffer.
"""
import pytest
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from app.cameras.base_camera import FrameData
from app.cameras.frame_buffer import FrameBuffer


@pytest.mark.asyncio
async def test_frame_buffer_initialization():
    """Test frame buffer initialization."""
    buffer = FrameBuffer(camera_id=1, max_frames=10, ttl_seconds=5)
    
    assert buffer.camera_id == 1
    assert buffer.max_frames == 10
    assert buffer.ttl_seconds == 5


@pytest.mark.asyncio
async def test_frame_buffer_add_frame():
    """Test adding a frame to the buffer."""
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        # Mock Redis client
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        buffer = FrameBuffer(camera_id=1)
        
        # Create test frame
        frame = FrameData(
            frame_id=1,
            timestamp=datetime.utcnow(),
            data=b"frame_data",
            width=1920,
            height=1080,
            encoding="jpeg",
        )
        
        # Add frame
        result = await buffer.add_frame(frame)
        
        assert result is True
        mock_redis.zadd.assert_called_once()
        mock_redis.expire.assert_called_once()


@pytest.mark.asyncio
async def test_frame_buffer_get_latest_frame():
    """Test getting the latest frame from buffer."""
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        # Mock zrange to return a frame
        timestamp = datetime.utcnow()
        frame_metadata = {
            "frame_id": 1,
            "timestamp": timestamp.isoformat(),
            "width": 1920,
            "height": 1080,
            "encoding": "jpeg",
            "processing_latency_ms": 33.3,
        }
        
        import json
        mock_redis.zrange.return_value = [
            (json.dumps(frame_metadata), 1)
        ]
        
        buffer = FrameBuffer(camera_id=1)
        frame = await buffer.get_latest_frame()
        
        assert frame is not None
        assert frame.frame_id == 1
        assert frame.width == 1920
        assert frame.height == 1080


@pytest.mark.asyncio
async def test_frame_buffer_get_latest_frame_empty():
    """Test getting latest frame from empty buffer."""
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        # Mock zrange to return empty
        mock_redis.zrange.return_value = []
        
        buffer = FrameBuffer(camera_id=1)
        frame = await buffer.get_latest_frame()
        
        assert frame is None


@pytest.mark.asyncio
async def test_frame_buffer_get_frames():
    """Test getting multiple frames from buffer."""
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        # Mock zrange to return frames
        import json
        frames_data = []
        for i in range(3):
            timestamp = datetime.utcnow()
            frame_metadata = {
                "frame_id": i,
                "timestamp": timestamp.isoformat(),
                "width": 1920,
                "height": 1080,
                "encoding": "jpeg",
            }
            frames_data.append((json.dumps(frame_metadata), i))
        
        mock_redis.zrange.return_value = frames_data
        
        buffer = FrameBuffer(camera_id=1)
        frames = await buffer.get_frames(limit=10)
        
        assert len(frames) == 3
        assert frames[0].frame_id == 0
        assert frames[2].frame_id == 2


@pytest.mark.asyncio
async def test_frame_buffer_get_buffer_size():
    """Test getting buffer size."""
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        # Mock zcard to return size
        mock_redis.zcard.return_value = 5
        
        buffer = FrameBuffer(camera_id=1)
        size = await buffer.get_buffer_size()
        
        assert size == 5


@pytest.mark.asyncio
async def test_frame_buffer_clear():
    """Test clearing buffer."""
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        buffer = FrameBuffer(camera_id=1)
        result = await buffer.clear()
        
        assert result is True
        assert mock_redis.delete.call_count == 2  # Delete metadata and buffer


@pytest.mark.asyncio
async def test_frame_buffer_stale_frame_dropping():
    """
    Test that bounded buffer implements latest-frame policy.
    When buffer is full, oldest frames should be dropped automatically.
    """
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        # Buffer size 3, add 5 frames
        buffer = FrameBuffer(camera_id=1, max_frames=3)
        
        for i in range(5):
            frame = FrameData(
                frame_id=i,
                timestamp=datetime.utcnow(),
                data=b"frame_data",
                width=1920,
                height=1080,
            )
            await buffer.add_frame(frame)
        
        # Verify zremrangebyrank was called to trim buffer
        # (removes all but the newest 3 frames)
        mock_redis.zremrangebyrank.assert_called()
        
        # The call should remove frames to keep only max_frames
        call_args = mock_redis.zremrangebyrank.call_args
        assert call_args[0][0] == buffer._metadata_key
        assert call_args[0][1] == 0
        assert call_args[0][2] == -4  # Remove all but newest 3


@pytest.mark.asyncio
async def test_frame_buffer_ttl_expiration():
    """
    Test that frames expire automatically after TTL.
    """
    with patch('app.cameras.frame_buffer.get_redis') as mock_get_redis:
        mock_redis = AsyncMock()
        mock_get_redis.return_value = mock_redis
        
        buffer = FrameBuffer(camera_id=1, ttl_seconds=10)
        
        frame = FrameData(
            frame_id=1,
            timestamp=datetime.utcnow(),
            data=b"frame_data",
        )
        
        await buffer.add_frame(frame)
        
        # Verify expire was called with correct TTL
        mock_redis.expire.assert_called_once()
        call_args = mock_redis.expire.call_args
        assert call_args[0][1] == 10  # TTL should be 10 seconds
