"""
Camera lifecycle API endpoints.
Manages camera connection state and health monitoring.
"""
import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, Query, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Dict, Optional

from app.database import get_database
from app.cameras.browser_camera import BrowserCameraManager
from app.cameras.camera_manager import CameraConnectionManager
from app.cameras.base_camera import CameraConfig, CameraType
from app.cameras.discovery import CameraCompatibilityService
from app.models.models import Camera, CameraStatus
from app.models.schemas import CameraResponse
from app.services.camera_service import CameraService
from app.core.exceptions import NotFoundError, DatabaseError, ValidationError
from app.logging import get_logger
from app.config import get_settings
from app.auth import require_authenticated, require_administrator, require_teacher

router = APIRouter(prefix="/cameras", tags=["camera-lifecycle"], dependencies=[Depends(require_authenticated)])
logger = get_logger(__name__)

# Global camera managers (in-memory mapping)
# In production, this would be managed by a proper service/factory
_camera_managers: Dict[int, CameraConnectionManager] = {}
_camera_locks: Dict[int, asyncio.Lock] = {}


def _get_camera_lock(camera_id: int) -> asyncio.Lock:
    return _camera_locks.setdefault(camera_id, asyncio.Lock())


async def get_camera_manager(camera_id: int) -> Optional[CameraConnectionManager]:
    """Get camera manager for a specific camera."""
    return _camera_managers.get(camera_id)


async def stop_all_cameras():
    managers = tuple(_camera_managers.values())
    _camera_managers.clear()
    await asyncio.gather(*(manager.disconnect() for manager in managers), return_exceptions=True)


async def get_db_session() -> AsyncSession:
    """Get database session."""
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


@router.post("/{camera_id}/connect", dependencies=[Depends(require_administrator)])
async def connect_camera(
    camera_id: int,
    db: AsyncSession = Depends(get_db_session)
):
    """
    Establish camera connection and start frame capture.
    """
    try:
        # Get camera from database
        from sqlalchemy import select
        result = await db.execute(select(Camera).where(Camera.id == camera_id))
        camera = result.scalars().first()
        
        if not camera:
            raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")
        
        # Create camera config
        # ONVIF/NVR/DVR entries store the source family; OpenCV consumes their RTSP stream.
        if camera.camera_type == "webcam":
            camera_type = CameraType.WEBCAM
        elif camera.camera_type == "http_mjpeg":
            camera_type = CameraType.HTTP_MJPEG
        else:
            camera_type = CameraType.RTSP
        stream_url = camera.stream_url
        if camera_type != CameraType.WEBCAM:
            stream_url = CameraCompatibilityService.with_credentials(stream_url, camera.username, camera.password)
        config = CameraConfig(
            camera_id=camera.id,
            name=camera.name,
            camera_type=camera_type,
            stream_url=stream_url,
            username=camera.username,
            password=camera.password,
            location=camera.location,
            video_backend=get_settings().video_backend,
        )
        
        async with _get_camera_lock(camera_id):
            # Check if already connected
            if camera_id in _camera_managers:
                manager = _camera_managers[camera_id]
                health = await manager.get_health()
                return {
                    "status": "already_connected",
                    "camera_id": camera_id,
                    "state": health.state.value,
                    "connected": health.connected,
                }
            
            # Create and connect manager (webcams stream from the user's browser)
            manager = BrowserCameraManager(config) if camera_type == CameraType.WEBCAM else CameraConnectionManager(config)
            success = await manager.connect()
            
            if success:
                _camera_managers[camera_id] = manager
                camera.status = CameraStatus.ACTIVE.value
                camera.last_error = None
                camera.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await db.commit()
                health = await manager.get_health()
                
                return {
                    "status": "connected",
                    "camera_id": camera_id,
                    "state": health.state.value,
                    "connected": health.connected,
                }
            else:
                if camera_type == CameraType.WEBCAM:
                    detail = (
                        f"Webcam index {config.stream_url} is unavailable on the backend computer. "
                        "Check the webcam index, Windows camera access, and whether another app is using the camera."
                    )
                else:
                    detail = (
                        "The network camera is unavailable. "
                        "Check the RTSP URL, camera credentials, and network connection."
                    )
                raise HTTPException(
                    status_code=503,
                    detail=detail,
                )
    
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error connecting camera %s: %s", camera_id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/{camera_id}/browser-frame", dependencies=[Depends(require_teacher)])
async def upload_browser_frame(
    camera_id: int,
    frame: UploadFile = File(...),
    width: Optional[int] = Form(None),
    height: Optional[int] = Form(None),
    db: AsyncSession = Depends(get_db_session),
):
    """Receive a webcam frame captured in the user's browser."""
    data = await frame.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Frame must be 2 MB or smaller")
    if not data:
        raise HTTPException(status_code=400, detail="Empty frame")

    try:
        async with _get_camera_lock(camera_id):
            manager = _camera_managers.get(camera_id)
            if manager is None or not isinstance(manager, BrowserCameraManager):
                camera = await db.get(Camera, camera_id)
                if not camera:
                    raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")
                config = CameraConfig(
                    camera_id=camera.id,
                    name=camera.name,
                    camera_type=CameraType.WEBCAM,
                    stream_url=camera.stream_url,
                    location=camera.location,
                    video_backend="browser",
                )
                manager = BrowserCameraManager(config)
                await manager.connect()
                _camera_managers[camera_id] = manager
                camera.status = CameraStatus.ACTIVE.value
                camera.last_error = None
                camera.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await db.commit()

            pushed = manager.push_frame(data, width=width, height=height)
            return {"accepted": True, "frame_id": pushed.frame_id}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Error receiving browser frame for camera %s: %s", camera_id, exc)
        raise HTTPException(status_code=503, detail="Unable to process browser camera frame") from exc


@router.post("/{camera_id}/disconnect", dependencies=[Depends(require_administrator)])
async def disconnect_camera(camera_id: int, db: AsyncSession = Depends(get_db_session)):
    """
    Disconnect from camera and stop frame capture.
    """
    try:
        async with _get_camera_lock(camera_id):
            manager = _camera_managers.pop(camera_id, None)
            
            if not manager:
                raise HTTPException(
                    status_code=404,
                    detail=f"No active connection for camera {camera_id}"
                )
            
            await manager.disconnect()
            try:
                await CameraService(db).update_camera_status(camera_id, CameraStatus.INACTIVE, None)
            except NotFoundError:
                pass
            
            return {
                "status": "disconnected",
                "camera_id": camera_id,
            }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error disconnecting camera {camera_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{camera_id}/health")
async def get_camera_health(camera_id: int):
    """
    Get camera health status including connection state, FPS, latency and pipeline diagnostics.
    """
    try:
        manager = _camera_managers.get(camera_id)
        
        if not manager:
            return {
                "camera_id": camera_id,
                "connected": False,
                "state": "offline",
                "error": "No active connection",
            }
        
        health = await manager.get_health()
        diagnostics = await manager.get_diagnostics()
        
        payload = {
            "camera_id": camera_id,
            "active_connection": True,
            **health.to_dict(),
            **diagnostics,
        }
        return payload
    
    except Exception as e:
        logger.error(f"Error getting camera health for {camera_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{camera_id}/diagnostics")
async def get_camera_diagnostics(camera_id: int):
    """Report realtime stream diagnostics for the current camera."""
    manager = _camera_managers.get(camera_id)
    if not manager:
        return {
            "camera_id": camera_id,
            "connected": False,
            "state": "offline",
            "diagnostics": {"watchdog_ok": False},
        }
    return {
        "camera_id": camera_id,
        "diagnostics": await manager.get_diagnostics(),
    }


@router.get("/{camera_id}/latest-frame")
async def get_latest_frame_metadata(camera_id: int):
    """
    Get metadata of the latest frame captured from camera.
    Frame data is available in bounded buffer.
    """
    try:
        manager = _camera_managers.get(camera_id)
        
        if not manager:
            raise HTTPException(
                status_code=404,
                detail=f"No active connection for camera {camera_id}"
            )
        
        frame_metadata = await manager.get_latest_frame_metadata()
        
        if not frame_metadata:
            return {
                "camera_id": camera_id,
                "frame": None,
                "message": "No frames captured yet",
            }
        
        return {
            "camera_id": camera_id,
            "frame": frame_metadata,
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting latest frame for camera {camera_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/connected")
async def list_connected_cameras():
    """
    List all currently connected cameras with their health status.
    """
    try:
        connected = []
        
        for camera_id, manager in list(_camera_managers.items()):
            health = await manager.get_health()
            connected.append({
                "camera_id": camera_id,
                "name": manager.config.name,
                "type": manager.config.camera_type.value,
                "state": health.state.value,
                "connected": health.connected,
                "capture_fps": health.capture_fps,
                "frames_captured": health.frames_captured,
                "frames_dropped": health.frames_dropped,
                "reconnect_count": health.reconnect_count,
            })
        
        return {
            "total": len(connected),
            "cameras": connected,
        }
    
    except Exception as e:
        logger.error(f"Error listing connected cameras: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal server error")
