"""
Pydantic schemas for API requests and responses.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_serializer
from enum import Enum
from urllib.parse import urlsplit, urlunsplit


class CameraTypeSchema(str, Enum):
    """Camera types."""
    RTSP = "rtsp"
    HTTP_MJPEG = "http_mjpeg"
    WEBCAM = "webcam"
    ONVIF = "onvif"
    NVR = "nvr"
    DVR = "dvr"


class CameraStatusSchema(str, Enum):
    """Camera status."""
    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"


def public_stream_url(value: str) -> str:
    """Remove URL user info, query and fragment from serialized camera settings."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ""
    return urlunsplit(parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[-1], query="", fragment=""))


class CameraBase(BaseModel):
    """Base camera schema."""
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1024)
    camera_type: CameraTypeSchema
    stream_url: str = Field(..., max_length=512)
    location: Optional[str] = Field(None, max_length=255)
    username: Optional[str] = Field(None, max_length=255)
    password: Optional[str] = Field(None, max_length=255, exclude=True)
    is_active: bool = True


class CameraCreate(CameraBase):
    """Create camera schema."""
    pass


class CameraUpdate(BaseModel):
    """Update camera schema."""
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=1024)
    stream_url: Optional[str] = Field(None, max_length=512)
    location: Optional[str] = Field(None, max_length=255)
    is_active: Optional[bool] = None


class CameraResponse(CameraBase):
    """Camera response schema."""
    id: int
    status: CameraStatusSchema
    last_frame_timestamp: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    
    @field_serializer("stream_url")
    def serialize_stream_url(self, value: str) -> str:
        return public_stream_url(value)

    class Config:
        from_attributes = True


class CameraListResponse(BaseModel):
    """List cameras response."""
    total: int
    items: list[CameraResponse]


class DetectionBase(BaseModel):
    """Base detection schema."""
    camera_id: int
    frame_number: int
    timestamp: datetime
    num_people: int
    detection_model: Optional[str] = None
    detection_version: Optional[str] = None
    average_confidence: Optional[float] = None
    min_confidence: Optional[float] = None
    max_confidence: Optional[float] = None
    processing_latency_ms: Optional[float] = None
    capture_to_detection_latency_ms: Optional[float] = None


class DetectionCreate(DetectionBase):
    """Create detection schema."""
    pass


class DetectionResponse(DetectionBase):
    """Detection response schema."""
    id: int
    created_at: datetime
    
    class Config:
        from_attributes = True


class DetectionListResponse(BaseModel):
    """List detections response."""
    total: int
    items: list[DetectionResponse]


# Health check schemas
class ServiceHealth(BaseModel):
    """Individual service health status."""
    status: str = Field(..., description="healthy or unhealthy")
    details: Optional[str] = Field(None, description="Additional details")


class HealthResponse(BaseModel):
    """Health check response."""
    status: str = Field(..., description="overall status: healthy or unhealthy")
    timestamp: datetime
    database: ServiceHealth
    redis: ServiceHealth
    uptime_seconds: float


# Metrics schemas
class CameraMetricsResponse(BaseModel):
    """Camera metrics response."""
    camera_id: int
    camera_name: str
    total_detections: int
    avg_people_per_frame: float
    avg_processing_latency_ms: float
    last_detection_timestamp: Optional[datetime]


class SystemMetricsResponse(BaseModel):
    """System-wide metrics response."""
    timestamp: datetime
    total_cameras: int
    active_cameras: int
    total_detections: int
    avg_processing_latency_ms: float
    cameras: list[CameraMetricsResponse]
