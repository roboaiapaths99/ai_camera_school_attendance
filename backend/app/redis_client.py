"""
Redis cache client for transient storage and bounded buffers.
Supports TTL-based expiration for frame metadata and metrics.
"""
import json
from typing import Any, Optional
from redis.asyncio import Redis, from_url

from app.config import Settings
from app.logging import get_logger

logger = get_logger(__name__)


class RedisClient:
    """Async Redis client wrapper."""
    
    def __init__(self, settings: Settings):
        self.settings = settings
        self.redis: Optional[Redis] = None
    
    async def initialize(self) -> None:
        """Initialize Redis connection."""
        logger.info(f"Connecting to Redis at {self.settings.redis.host}:{self.settings.redis.port}")
        
        try:
            self.redis = await from_url(
                self.settings.redis.url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            await self.redis.ping()
            logger.info("Redis connection established")
        except Exception as e:
            logger.error("Failed to connect to Redis")
            raise
    
    async def close(self) -> None:
        """Close Redis connection."""
        if self.redis:
            logger.info("Closing Redis connection")
            await self.redis.close()
            self.redis = None
            logger.info("Redis connection closed")
    
    async def get(self, key: str) -> Optional[str]:
        """Get a value from Redis."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        return await self.redis.get(key)
    
    async def get_json(self, key: str) -> Optional[dict]:
        """Get and parse a JSON value from Redis."""
        value = await self.get(key)
        if value:
            return json.loads(value)
        return None
    
    async def set(
        self,
        key: str,
        value: str,
        ttl: Optional[int] = None,
    ) -> bool:
        """Set a value in Redis with optional TTL."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        ttl = self.settings.redis.ttl if ttl is None else ttl
        await self.redis.setex(key, ttl, value)
        return True
    
    async def set_json(
        self,
        key: str,
        value: dict,
        ttl: Optional[int] = None,
    ) -> bool:
        """Set a JSON value in Redis with optional TTL."""
        return await self.set(key, json.dumps(value), ttl)
    
    async def delete(self, key: str) -> bool:
        """Delete a key from Redis."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        result = await self.redis.delete(key)
        return bool(result)
    
    async def exists(self, key: str) -> bool:
        """Check if a key exists in Redis."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        result = await self.redis.exists(key)
        return bool(result)
    
    async def incr(self, key: str, increment: int = 1) -> int:
        """Increment a counter in Redis."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        return await self.redis.incrby(key, increment)
    
    async def get_ttl(self, key: str) -> int:
        """Get the TTL of a key in seconds. Returns -1 if no TTL, -2 if not exists."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        return await self.redis.ttl(key)
    
    async def lpush(self, key: str, value: str) -> int:
        """Push a value to a Redis list."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        return await self.redis.lpush(key, value)
    
    async def lrange(self, key: str, start: int = 0, end: int = -1) -> list[str]:
        """Get a range from a Redis list."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        return await self.redis.lrange(key, start, end)
    
    async def llen(self, key: str) -> int:
        """Get the length of a Redis list."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        return await self.redis.llen(key)
    
    async def ltrim(self, key: str, start: int, end: int) -> bool:
        """Trim a Redis list to keep only items in range."""
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        
        await self.redis.ltrim(key, start, end)
        return True

    async def zadd(self, key: str, mapping: dict[str, float | int]) -> int:
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        return await self.redis.zadd(key, mapping)

    async def expire(self, key: str, seconds: int) -> bool:
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        return bool(await self.redis.expire(key, seconds))

    async def zremrangebyrank(self, key: str, start: int, end: int) -> int:
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        return await self.redis.zremrangebyrank(key, start, end)

    async def zrange(self, key: str, start: int, end: int, withscores: bool = False):
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        return await self.redis.zrange(key, start, end, withscores=withscores)

    async def zcard(self, key: str) -> int:
        if not self.redis:
            raise RuntimeError("Redis not initialized")
        return await self.redis.zcard(key)
    
    async def health_check(self) -> bool:
        """Check Redis health by running PING."""
        try:
            if not self.redis:
                return False
            
            return await self.redis.ping()
        except Exception as e:
            logger.error(f"Redis health check failed: {e}")
            return False


# Global Redis instance
_redis_client: Optional[RedisClient] = None


def get_redis() -> RedisClient:
    """Get the global Redis client instance."""
    global _redis_client
    if _redis_client is None:
        raise RuntimeError("Redis client not initialized")
    return _redis_client


def initialize_redis(settings: Settings) -> RedisClient:
    """Initialize and return the global Redis client instance."""
    global _redis_client
    _redis_client = RedisClient(settings)
    return _redis_client
