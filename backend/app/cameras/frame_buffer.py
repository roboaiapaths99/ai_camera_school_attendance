"""
Bounded frame buffer using Redis.
Implements latest-frame policy: keeps only the N newest frames.
Stale frames are automatically dropped via TTL.
"""
import json
from datetime import datetime
from typing import Optional
from app.cameras.base_camera import FrameData
from app.redis_client import get_redis
from app.core.constants import REDIS_FRAME_BUFFER_PREFIX
from app.logging import get_logger

logger = get_logger(__name__)


class FrameBuffer:
    """
    Bounded frame buffer for a single camera.
    Stores frames with TTL-based expiration.
    Implements latest-frame policy: only newest frames are kept.
    """
    
    def __init__(self, camera_id: int, max_frames: int = 10, ttl_seconds: int = 5):
        self.camera_id = camera_id
        self.max_frames = max_frames
        self.ttl_seconds = ttl_seconds
        self._buffer_key = f"{REDIS_FRAME_BUFFER_PREFIX}camera:{camera_id}"
        self._metadata_key = f"{REDIS_FRAME_BUFFER_PREFIX}camera:{camera_id}:meta"
    
    async def add_frame(self, frame: FrameData) -> bool:
        """
        Add a frame to the buffer.
        Drops the oldest frame if buffer is full.
        Returns True on success.
        """
        try:
            redis = get_redis()
            
            # Create frame metadata
            metadata = {
                "frame_id": frame.frame_id,
                "timestamp": frame.timestamp.isoformat(),
                "width": frame.width,
                "height": frame.height,
                "encoding": frame.encoding,
                "processing_latency_ms": frame.processing_latency_ms,
            }
            
            # Use a sorted set to track frame order
            # Score = frame_id (monotonically increasing)
            await redis.zadd(
                self._metadata_key,
                {json.dumps(metadata): frame.frame_id}
            )
            
            # Set TTL on metadata
            await redis.expire(self._metadata_key, self.ttl_seconds)
            
            # Trim to max frames (keep only newest)
            await redis.zremrangebyrank(
                self._metadata_key,
                0,
                -self.max_frames - 1  # Remove all but the newest max_frames
            )
            
            logger.debug(
                f"Frame added to buffer: camera_id={self.camera_id}, frame_id={frame.frame_id}",
                extra={"extra_fields": {
                    "camera_id": self.camera_id,
                    "frame_id": frame.frame_id,
                }}
            )
            
            return True
        
        except Exception as e:
            logger.error(
                f"Error adding frame to buffer: {str(e)}",
                extra={"extra_fields": {"camera_id": self.camera_id}}
            )
            return False
    
    async def get_latest_frame(self) -> Optional[FrameData]:
        """
        Get the most recent frame in the buffer.
        Returns None if buffer is empty.
        """
        try:
            redis = get_redis()
            
            # Get the newest frame (highest score)
            frames = await redis.zrange(self._metadata_key, -1, -1, withscores=True)
            
            if not frames:
                return None
            
            metadata_json, frame_id = frames[0]
            metadata = json.loads(metadata_json)
            
            # Reconstruct FrameData (note: actual frame bytes would be stored separately)
            return FrameData(
                frame_id=int(metadata["frame_id"]),
                timestamp=datetime.fromisoformat(metadata["timestamp"]),
                data=b"",  # Frame data would be stored separately
                width=metadata.get("width"),
                height=metadata.get("height"),
                encoding=metadata.get("encoding", "raw"),
                processing_latency_ms=metadata.get("processing_latency_ms"),
            )
        
        except Exception as e:
            logger.error(
                f"Error getting latest frame: {str(e)}",
                extra={"extra_fields": {"camera_id": self.camera_id}}
            )
            return None
    
    async def get_frames(self, limit: int = 10) -> list[FrameData]:
        """
        Get up to N most recent frames.
        Returns frames in order (oldest to newest).
        """
        if limit <= 0:
            return []
        try:
            redis = get_redis()
            
            # Get the newest frames
            frames = await redis.zrange(self._metadata_key, -limit, -1, withscores=True)
            
            result = []
            for metadata_json, frame_id in frames:
                try:
                    metadata = json.loads(metadata_json)
                    frame_data = FrameData(
                        frame_id=int(metadata["frame_id"]),
                        timestamp=datetime.fromisoformat(metadata["timestamp"]),
                        data=b"",
                        width=metadata.get("width"),
                        height=metadata.get("height"),
                        encoding=metadata.get("encoding", "raw"),
                        processing_latency_ms=metadata.get("processing_latency_ms"),
                    )
                    result.append(frame_data)
                except Exception as e:
                    logger.warning(f"Error deserializing frame metadata: {str(e)}")
                    continue
            
            return result
        
        except Exception as e:
            logger.error(
                f"Error getting frames: {str(e)}",
                extra={"extra_fields": {"camera_id": self.camera_id}}
            )
            return []
    
    async def get_buffer_size(self) -> int:
        """Get number of frames currently in buffer."""
        try:
            redis = get_redis()
            return await redis.zcard(self._metadata_key)
        except Exception:
            return 0
    
    async def clear(self) -> bool:
        """Clear all frames from the buffer."""
        try:
            redis = get_redis()
            await redis.delete(self._metadata_key)
            await redis.delete(self._buffer_key)
            
            logger.info(
                f"Frame buffer cleared: camera_id={self.camera_id}",
                extra={"extra_fields": {"camera_id": self.camera_id}}
            )
            
            return True
        except Exception as e:
            logger.error(
                f"Error clearing buffer: {str(e)}",
                extra={"extra_fields": {"camera_id": self.camera_id}}
            )
            return False
