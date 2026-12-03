import pytest
from fastapi import HTTPException

from app.api.v1.camera_setup import _validate_camera_source
from app.models.schemas import CameraTypeSchema


@pytest.mark.parametrize(
    ("camera_type", "stream_url"),
    [
        (CameraTypeSchema.WEBCAM, "0"),
        (CameraTypeSchema.RTSP, "rtsp://camera.local/live"),
        (CameraTypeSchema.ONVIF, "rtsps://camera.local/live"),
        (CameraTypeSchema.NVR, "rtsp://recorder.local/channel/1"),
        (CameraTypeSchema.DVR, "rtsp://recorder.local/channel/2"),
        (CameraTypeSchema.HTTP_MJPEG, "http://camera.local/live.mjpg"),
        (CameraTypeSchema.HTTP_MJPEG, "https://camera.local/live.mjpg"),
    ],
)
def test_camera_source_validation_accepts_supported_streams(camera_type, stream_url):
    _validate_camera_source(camera_type, stream_url)


@pytest.mark.parametrize(
    ("camera_type", "stream_url"),
    [
        (CameraTypeSchema.WEBCAM, "-1"),
        (CameraTypeSchema.RTSP, "http://camera.local/video"),
        (CameraTypeSchema.ONVIF, "http://camera.local/onvif/device_service"),
        (CameraTypeSchema.NVR, "rtsp:///missing-host"),
        (CameraTypeSchema.RTSP, "rtsp://[invalid-ipv6"),
        (CameraTypeSchema.RTSP, "rtsp://camera.local:99999/live"),
        (CameraTypeSchema.HTTP_MJPEG, "rtsp://camera.local/live"),
    ],
)
def test_camera_source_validation_rejects_non_stream_or_wrong_protocol(camera_type, stream_url):
    with pytest.raises(HTTPException) as error:
        _validate_camera_source(camera_type, stream_url)

    assert error.value.status_code == 422
