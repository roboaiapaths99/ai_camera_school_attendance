"""Standards-first camera and NVR discovery and setup services."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Protocol
from urllib.parse import quote, urlsplit, urlunsplit

import cv2
from pydantic import SecretStr

from app.cameras.rtsp_camera import open_webcam


@dataclass
class CameraCapabilities:
    """Protocol-neutral capabilities reported by a camera or NVR."""

    resolution: Optional[str] = None
    fps: Optional[float] = None
    codec: Optional[str] = None
    stream_urls: list[str] = field(default_factory=list)
    onvif_support: bool = False
    rtsp_support: bool = False
    available_profiles: list[str] = field(default_factory=list)
    main_stream: Optional[str] = None
    substream: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DiscoveredDevice:
    """A device found by a discovery provider."""

    device_id: str
    address: str
    device_type: str = "ip_camera"
    name: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    services: list[str] = field(default_factory=list)
    capabilities: CameraCapabilities = field(default_factory=CameraCapabilities)
    discovered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["discovered_at"] = self.discovered_at.isoformat()
        result["capabilities"] = self.capabilities.to_dict()
        return result


class DiscoveryProvider(Protocol):
    """Provider contract. Vendor adapters must implement this boundary."""

    async def discover(self, timeout_seconds: float) -> list[DiscoveredDevice]: ...


class OnvifDiscoveryProvider:
    """WS-Discovery provider using the ONVIF standard probe message."""

    probe = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        '<e:Header><w:MessageID>uuid:{message_id}</w:MessageID>'
        '<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
        '<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>'
        '</e:Header><e:Body><d:Probe><d:Type>dn:NetworkVideoTransmitter</d:Type>'
        '</d:Probe></e:Body></e:Envelope>'
    ).encode()

    async def discover(self, timeout_seconds: float = 2.0) -> list[DiscoveredDevice]:
        message = self.probe.replace(b"{message_id}", str(uuid.uuid4()).encode())
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._probe, message, timeout_seconds)

    def _probe(self, message: bytes, timeout_seconds: float) -> list[DiscoveredDevice]:
        found: dict[str, DiscoveredDevice] = {}
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
        sock.settimeout(timeout_seconds)
        try:
            sock.sendto(message, ("239.255.255.250", 3702))
            while True:
                try:
                    payload, address = sock.recvfrom(65535)
                except socket.timeout:
                    break
                text = payload.decode("utf-8", errors="ignore")
                xaddrs = self._extract_values(text, "XAddrs")
                found[address[0]] = DiscoveredDevice(
                    device_id=f"onvif:{address[0]}",
                    address=address[0],
                    device_type="nvr" if "NetworkVideoTransmitter" in text and len(xaddrs) > 1 else "ip_camera",
                    services=xaddrs,
                    capabilities=CameraCapabilities(onvif_support=True),
                    name=self._extract_values(text, "Name")[0] if self._extract_values(text, "Name") else None,
                )
        finally:
            sock.close()
        return list(found.values())

    @staticmethod
    def _extract_values(text: str, tag: str) -> list[str]:
        import re
        return re.findall(rf"<(?:\w+:)?{tag}[^>]*>(.*?)</(?:\w+:)?{tag}>", text, re.I | re.S)


class NetworkCameraDiscovery:
    """Combines ONVIF discovery with a bounded, standards-neutral TCP probe."""

    def __init__(self, providers: Optional[list[DiscoveryProvider]] = None):
        self.providers = providers or [OnvifDiscoveryProvider()]

    async def discover(self, subnet: Optional[str] = None, timeout_seconds: float = 2.0) -> list[DiscoveredDevice]:
        devices: dict[str, DiscoveredDevice] = {}
        for provider in self.providers:
            for device in await provider.discover(timeout_seconds):
                devices[device.address] = device
        if subnet:
            for address in await self._probe_subnet(subnet, timeout_seconds):
                devices.setdefault(address, DiscoveredDevice(device_id=f"network:{address}", address=address))
        return list(devices.values())

    async def _probe_subnet(self, subnet: str, timeout_seconds: float) -> list[str]:
        network = ipaddress.ip_network(subnet, strict=False)
        if network.num_addresses > 1024:
            raise ValueError("Discovery subnet may contain at most 1024 addresses")
        ports = (80, 443, 554, 8080)
        semaphore = asyncio.Semaphore(64)

        async def probe(address: str) -> Optional[str]:
            async with semaphore:
                for port in ports:
                    try:
                        reader, writer = await asyncio.wait_for(asyncio.open_connection(address, port), timeout_seconds)
                        writer.close()
                        await writer.wait_closed()
                        return address
                    except (OSError, asyncio.TimeoutError):
                        continue
                return None

        results = await asyncio.gather(*(probe(str(address)) for address in network.hosts()))
        return [address for address in results if address]


class CredentialStore:
    """Process-local secret boundary; replace with a vault-backed implementation in production."""

    def __init__(self, max_entries: int = 256):
        self._secrets: dict[str, tuple[str, SecretStr]] = {}
        self._max_entries = max_entries

    def put(self, username: Optional[str], password: Optional[SecretStr]) -> Optional[str]:
        if not username and not password:
            return None
        if len(self._secrets) >= self._max_entries:
            oldest_key = next(iter(self._secrets))
            self._secrets.pop(oldest_key, None)
        reference = f"camera-credential:{uuid.uuid4()}"
        self._secrets[reference] = (username or "", password or SecretStr(""))
        return reference

    def get(self, reference: str) -> tuple[str, str]:
        username, password = self._secrets[reference]
        return username, password.get_secret_value()


class CameraCompatibilityService:
    """Tests generic stream compatibility without knowing a camera vendor."""

    async def test_stream(self, stream_url: str | int, username: Optional[str] = None, password: Optional[str] = None, timeout_seconds: float = 5.0) -> dict[str, Any]:
        source = self.with_credentials(stream_url, username, password) if isinstance(stream_url, str) else stream_url
        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(loop.run_in_executor(None, self._inspect_stream, source), timeout_seconds)

    @staticmethod
    def with_credentials(stream_url: str, username: Optional[str], password: Optional[str]) -> str:
        if not username and not password:
            return stream_url
        parsed = urlsplit(stream_url)
        credentials = f"{quote(username or '', safe='')}:{quote(password or '', safe='')}"
        address = parsed.netloc.rsplit("@", 1)[-1]
        return urlunsplit((parsed.scheme, f"{credentials}@{address}", parsed.path, parsed.query, parsed.fragment))

    @staticmethod
    def _inspect_stream(source: str | int) -> dict[str, Any]:
        if isinstance(source, str) and source.strip().isdigit():
            source = int(source.strip())
        capture = open_webcam(source) if isinstance(source, int) else cv2.VideoCapture(source)
        try:
            if not capture.isOpened():
                return {"compatible": False, "error": "Unable to open stream"}
            ok, frame = capture.read()
            if not ok or frame is None:
                return {"compatible": False, "error": "Stream opened but produced no frame"}
            width, height = frame.shape[1], frame.shape[0]
            return {
                "compatible": True,
                "resolution": f"{width}x{height}",
                "fps": capture.get(cv2.CAP_PROP_FPS) or None,
                "codec": "unknown",
                "transport": urlsplit(source).scheme if isinstance(source, str) else "webcam",
            }
        finally:
            capture.release()

    async def test_health(self, stream_url: str, username: Optional[str] = None, password: Optional[str] = None, timeout_seconds: float = 5.0) -> dict[str, Any]:
        started = asyncio.get_running_loop().time()
        result = await self.test_stream(stream_url, username=username, password=password, timeout_seconds=timeout_seconds)
        result["checked_at"] = datetime.now(timezone.utc).isoformat()
        result["latency_ms"] = round((asyncio.get_running_loop().time() - started) * 1000, 2)
        result["healthy"] = bool(result.get("compatible"))
        return result
