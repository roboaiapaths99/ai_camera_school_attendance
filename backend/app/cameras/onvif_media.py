"""Retrieve RTSP media streams from the ONVIF Media service."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree as ET

import httpx

SOAP = "http://www.w3.org/2003/05/soap-envelope"
DEVICE = "http://www.onvif.org/ver10/device/wsdl"
MEDIA = "http://www.onvif.org/ver10/media/wsdl"
SCHEMA = "http://www.onvif.org/ver10/schema"
SECURITY = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
UTILITY = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
PASSWORD_DIGEST = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
BASE64_BINARY = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"
MAX_RESPONSE = 1024 * 1024


def child(parent, namespace, name, text=None, **attributes):
    element = ET.SubElement(parent, f"{{{namespace}}}{name}", attributes)
    element.text = text
    return element


def _envelope(namespace, action, username, password):
    root = ET.Element(f"{{{SOAP}}}Envelope")
    if username:
        header = child(root, SOAP, "Header")
        token = child(child(header, SECURITY, "Security"), SECURITY, "UsernameToken")
        nonce = secrets.token_bytes(16)
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        digest = hashlib.sha1(nonce + created.encode() + password.encode()).digest()
        child(token, SECURITY, "Username", username)
        child(token, SECURITY, "Password", base64.b64encode(digest).decode(), Type=PASSWORD_DIGEST)
        child(token, SECURITY, "Nonce", base64.b64encode(nonce).decode(), EncodingType=BASE64_BINARY)
        child(token, UTILITY, "Created", created)
    return root, child(child(root, SOAP, "Body"), namespace, action)


def _service_url(url):
    parsed = urlsplit(url)
    parsed.port
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Enter an HTTP or HTTPS ONVIF device-service URL without embedded credentials.")
    return parsed


async def _call(client, url, namespace, action, username, password, configure=None):
    root, request = _envelope(namespace, action, username, password)
    if configure:
        configure(request)
    async with client.stream(
        "POST", url, content=ET.tostring(root, encoding="utf-8", xml_declaration=True),
        headers={"Content-Type": f'application/soap+xml; charset=utf-8; action="{namespace}/{action}"'},
    ) as response:
        response.raise_for_status()
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > MAX_RESPONSE:
                raise ValueError("The ONVIF service returned an oversized response.")
    text = content.decode("utf-8-sig")
    if "<!DOCTYPE" in text.upper():
        raise ValueError("The ONVIF service returned unsupported XML.")
    message = ET.fromstring(text)
    body = message.find(f"{{{SOAP}}}Body")
    if body is None or body.find(f"{{{SOAP}}}Fault") is not None:
        raise ValueError("The ONVIF service rejected the request. Check the service URL and camera credentials.")
    return body


async def media_profiles(device_url, username=None, password=None, profile_token=None):
    device = _service_url(device_url)
    auth = httpx.DigestAuth(username, password or "") if username else None
    async with httpx.AsyncClient(auth=auth, trust_env=False, follow_redirects=False, timeout=4.0) as client:
        caps = await _call(client, device_url, DEVICE, "GetCapabilities", username, password or "",
                           lambda node: child(node, DEVICE, "Category", "Media"))
        address = caps.findtext(f".//{{{SCHEMA}}}Media/{{{SCHEMA}}}XAddr")
        if not address:
            raise ValueError("The device did not advertise an ONVIF Media service.")
        media = _service_url(address)
        if media.hostname != device.hostname or media.scheme != device.scheme:
            raise ValueError("The ONVIF Media service must use the configured camera host and scheme.")
        if profile_token is None:
            result = await _call(client, address, MEDIA, "GetProfiles", username, password or "")
            return {"profiles": [
                {"token": profile.attrib["token"], "name": profile.findtext(f"{{{SCHEMA}}}Name") or profile.attrib["token"]}
                for profile in result.findall(f".//{{{MEDIA}}}Profiles") if profile.attrib.get("token")
            ][:128]}

        def stream_setup(node):
            setup = child(node, MEDIA, "StreamSetup")
            child(setup, SCHEMA, "Stream", "RTP-Unicast")
            child(child(setup, SCHEMA, "Transport"), SCHEMA, "Protocol", "RTSP")
            child(node, MEDIA, "ProfileToken", profile_token)

        result = await _call(client, address, MEDIA, "GetStreamUri", username, password or "", stream_setup)
        stream = urlsplit(result.findtext(f".//{{{SCHEMA}}}Uri") or "")
        if stream.scheme not in {"rtsp", "rtsps"} or stream.hostname != device.hostname:
            raise ValueError("The ONVIF device did not return an RTSP stream on the configured camera host.")
        return {"stream_url": urlunsplit(stream._replace(netloc=stream.netloc.rsplit("@", 1)[-1]))}
