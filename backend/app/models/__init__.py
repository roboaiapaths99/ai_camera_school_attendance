"""
Models and schemas
"""
from app.models.models import Camera, Detection, CameraStatus, CameraType
from app.models.schemas import (
    CameraCreate,
    CameraUpdate,
    CameraResponse,
    DetectionCreate,
    DetectionResponse,
)

__all__ = [
    "Camera",
    "Detection",
    "CameraStatus",
    "CameraType",
    "CameraCreate",
    "CameraUpdate",
    "CameraResponse",
    "DetectionCreate",
    "DetectionResponse",
]
