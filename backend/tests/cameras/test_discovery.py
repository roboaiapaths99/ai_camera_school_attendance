"""Tests for standards-first discovery and camera setup primitives."""
from unittest.mock import AsyncMock

import pytest

from app.cameras.discovery import (
    CameraCapabilities,
    CredentialStore,
    DiscoveredDevice,
    OnvifDiscoveryProvider,
)


def test_capabilities_are_vendor_neutral_and_serializable():
    capabilities = CameraCapabilities(
        resolution="1920x1080",
        fps=25,
        codec="H264",
        stream_urls=["rtsp://camera/live"],
        onvif_support=True,
        rtsp_support=True,
        available_profiles=["main", "sub"],
        main_stream="rtsp://camera/live",
        substream="rtsp://camera/sub",
    )
    device = DiscoveredDevice("device-1", "192.168.1.10", capabilities=capabilities)

    payload = device.to_dict()
    assert payload["capabilities"]["available_profiles"] == ["main", "sub"]
    assert payload["capabilities"]["rtsp_support"] is True
    assert "password" not in str(payload).lower()


def test_credential_store_returns_reference_without_exposing_secret():
    store = CredentialStore()
    reference = store.put("operator", __import__("pydantic").SecretStr("secret"))

    assert reference and reference.startswith("camera-credential:")
    assert "secret" not in reference
    assert store.get(reference) == ("operator", "secret")


def test_onvif_value_parser_handles_namespaced_xml():
    values = OnvifDiscoveryProvider._extract_values(
        '<d:XAddrs>http://192.168.1.20/onvif/device_service</d:XAddrs>', "XAddrs"
    )
    assert values == ["http://192.168.1.20/onvif/device_service"]


@pytest.mark.asyncio
async def test_onvif_discovery_can_be_injected_and_deduplicated():
    provider = AsyncMock()
    provider.discover.return_value = [DiscoveredDevice("one", "192.168.1.20")]
    from app.cameras.discovery import NetworkCameraDiscovery

    devices = await NetworkCameraDiscovery([provider]).discover()

    assert [device.address for device in devices] == ["192.168.1.20"]
    provider.discover.assert_awaited_once()
