"""Camera discovery and guided setup workflow endpoints."""
from __future__ import annotations

import asyncio
from typing import Optional
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

import httpx

from app.cameras.onvif_media import media_profiles

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
import cv2
import numpy as np
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.cameras.discovery import CameraCompatibilityService, CredentialStore, NetworkCameraDiscovery
from app.database import get_database
from app.models.schemas import CameraCreate, CameraResponse, CameraTypeSchema
from app.services.camera_service import CameraService
from app.api.v1.camera_lifecycle import get_camera_manager
from app.auth import require_administrator

router = APIRouter(prefix="/camera-setup", tags=["camera-setup"], dependencies=[Depends(require_administrator)])
discovery = NetworkCameraDiscovery()
compatibility = CameraCompatibilityService()
credentials = CredentialStore()


class ConnectionTestRequest(BaseModel):
    """Connection details supplied for a single setup attempt."""

    address: str = Field(..., min_length=1)
    username: Optional[str] = None
    password: Optional[SecretStr] = None


class StreamTestRequest(BaseModel):
    stream_url: str = Field(..., min_length=1, max_length=512)
    username: Optional[str] = None
    password: Optional[SecretStr] = None


class CameraSourceRequest(StreamTestRequest):
    camera_type: CameraTypeSchema = CameraTypeSchema.RTSP


class SaveCameraRequest(CameraSourceRequest):
    name: str = Field(..., min_length=1, max_length=255)
    location: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=1024)
    expected_fps: float = Field(25.0, gt=0, le=240)


async def get_db_session() -> AsyncSession:
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


def _secret_value(password: Optional[SecretStr]) -> Optional[str]:
    return password.get_secret_value() if password else None


def _webcam_index(source: str) -> int:
    try:
        index = int(source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Webcam source must be a camera index such as 0") from exc
    if index < 0:
        raise HTTPException(status_code=422, detail="Webcam index must be zero or greater")
    return index


def _validate_camera_source(camera_type: CameraTypeSchema, stream_url: str) -> None:
    if camera_type == CameraTypeSchema.WEBCAM:
        _webcam_index(stream_url)
        return

    if camera_type == CameraTypeSchema.HTTP_MJPEG:
        expected = "HTTP or HTTPS"
    else:
        expected = "RTSP or RTSPS"
    try:
        parsed = urlsplit(stream_url.strip())
        host = parsed.hostname
        parsed.port
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"This camera source requires a valid {expected} stream URL",
        ) from exc
    if camera_type == CameraTypeSchema.HTTP_MJPEG:
        supported = parsed.scheme in {"http", "https"} and bool(host)
    else:
        supported = parsed.scheme in {"rtsp", "rtsps"} and bool(host)
    if not supported:
        raise HTTPException(
            status_code=422,
            detail=f"This camera source requires a valid {expected} stream URL",
        )


@router.get("/discover", dependencies=[Depends(require_administrator)])
async def discover_devices(
    subnet: Optional[str] = Query(None, description="CIDR range, limited to 1024 addresses"),
    timeout_seconds: float = Query(2.0, gt=0.1, le=10.0),
):
    """DISCOVER: find ONVIF devices and generic IP hosts with camera ports."""
    try:
        devices = await discovery.discover(subnet=subnet, timeout_seconds=timeout_seconds)
        return {"workflow_step": "discover", "devices": [device.to_dict() for device in devices]}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class OnvifMediaRequest(BaseModel):
    device_url: str = Field(..., max_length=512)
    username: Optional[str] = Field(None, max_length=255)
    password: Optional[SecretStr] = None
    profile_token: Optional[str] = Field(None, min_length=1, max_length=512)


@router.post("/onvif-media", dependencies=[Depends(require_administrator)])
async def inspect_onvif_media(request: OnvifMediaRequest):
    try:
        return await asyncio.wait_for(media_profiles(
            request.device_url.strip(), request.username, _secret_value(request.password), request.profile_token,
        ), timeout=10)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
        raise HTTPException(status_code=504, detail="The ONVIF camera did not respond in time.") from exc
    except (httpx.HTTPError, ParseError) as exc:
        raise HTTPException(status_code=502, detail="The ONVIF service did not return a valid response. Check the address and credentials.") from exc


@router.post("/test-connection", dependencies=[Depends(require_administrator)])
async def test_connection(request: ConnectionTestRequest):
    """TEST CONNECTION: verify that a device exposes a reachable service."""
    raw = request.address.strip()
    parsed = urlsplit(raw if "://" in raw else f"rtsp://{raw}")
    host = parsed.hostname or raw.split("/")[0].split(":")[0]
    port = parsed.port or 554
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 5.0)
        writer.close()
        await writer.wait_closed()
        credential_ref = credentials.put(request.username, request.password)
        return {"workflow_step": "test_connection", "reachable": True, "credential_reference": credential_ref}
    except (OSError, asyncio.TimeoutError):
        return {"workflow_step": "test_connection", "reachable": False}


@router.post("/test-stream", dependencies=[Depends(require_administrator)])
async def test_stream(request: CameraSourceRequest):
    """TEST STREAM: open the candidate stream and read one frame."""
    try:
        _validate_camera_source(request.camera_type, request.stream_url)
        if request.camera_type == CameraTypeSchema.WEBCAM:
            result = await compatibility.test_stream(_webcam_index(request.stream_url))
        else:
            result = await compatibility.test_stream(
                request.stream_url, request.username, _secret_value(request.password)
            )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Timed out waiting for a camera frame") from exc
    return {"workflow_step": "test_stream", **result}


@router.post("/compatibility", dependencies=[Depends(require_administrator)])
async def compatibility_test(request: StreamTestRequest):
    """Run the camera-agnostic codec, resolution, FPS, and transport test."""
    _validate_camera_source(CameraTypeSchema.RTSP, request.stream_url)
    try:
        result = await compatibility.test_stream(
            request.stream_url, request.username, _secret_value(request.password)
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Timed out waiting for a camera frame") from exc
    return {"workflow_step": "compatibility", **result}


@router.post("/health", dependencies=[Depends(require_administrator)])
async def health_test(request: StreamTestRequest):
    """Run a live health check against the configured stream."""
    _validate_camera_source(CameraTypeSchema.RTSP, request.stream_url)
    try:
        result = await compatibility.test_health(
            request.stream_url, request.username, _secret_value(request.password)
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Timed out waiting for a camera frame") from exc
    return {"workflow_step": "health", **result}


@router.post("/save", response_model=CameraResponse, status_code=201, dependencies=[Depends(require_administrator)])
async def save_camera(request: SaveCameraRequest, db: AsyncSession = Depends(get_db_session)):
    """SAVE CAMERA: persist a tested stream configuration."""
    _validate_camera_source(request.camera_type, request.stream_url)

    # Secrets are accepted as write-only values and never returned by this endpoint.
    camera_data = CameraCreate(
        name=request.name,
        description=request.description,
        camera_type=request.camera_type,
        stream_url=request.stream_url,
        location=request.location,
        username=request.username,
        password=_secret_value(request.password),
        is_active=True,
    )
    return await CameraService(db).create_camera(camera_data)


@router.get("/{camera_id}/preview")
async def preview_camera(camera_id: int):
    """SHOW PREVIEW: return the newest JPEG from an active low-latency stream."""
    manager = await get_camera_manager(camera_id)
    if not manager:
        raise HTTPException(status_code=404, detail="Camera is not connected")
    frame = await manager.get_latest_frame()
    if frame is None or frame.data is None:
        return Response(status_code=204)
    if isinstance(frame.data, np.ndarray) and frame.data.size == 0:
        return Response(status_code=204)
    if isinstance(frame.data, bytes) and not frame.data:
        return Response(status_code=204)
    if isinstance(frame.data, np.ndarray):
        encoded, buffer = cv2.imencode(".jpg", frame.data)
        if not encoded:
            raise HTTPException(status_code=500, detail="Unable to encode preview")
        content = buffer.tobytes()
    else:
        content = frame.data
    return Response(content=content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
