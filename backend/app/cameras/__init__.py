"""
Camera abstraction and gateway modules.
"""
from app.cameras.base_camera import (
    CameraProtocol,
    CameraType,
    CameraState,
    CameraConfig,
    FrameData,
    CameraHealth,
)
from app.cameras.rtsp_camera import RTSPCamera
from app.cameras.frame_buffer import FrameBuffer
from app.cameras.camera_manager import CameraConnectionManager
from app.cameras.stream_pipeline import RealtimeStreamPipeline, CameraWatchdog
from app.cameras.discovery import (
    CameraCapabilities,
    DiscoveredDevice,
    NetworkCameraDiscovery,
    OnvifDiscoveryProvider,
)

__all__ = [
    "CameraProtocol",
    "CameraType",
    "CameraState",
    "CameraConfig",
    "FrameData",
    "CameraHealth",
    "RTSPCamera",
    "FrameBuffer",
    "CameraConnectionManager",
    "RealtimeStreamPipeline",
    "CameraWatchdog",
    "CameraCapabilities",
    "DiscoveredDevice",
    "NetworkCameraDiscovery",
    "OnvifDiscoveryProvider",
]
