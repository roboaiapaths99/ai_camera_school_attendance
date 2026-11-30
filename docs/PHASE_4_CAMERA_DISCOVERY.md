# Phase 4: Camera and NVR Discovery

Phase 4 is camera-agnostic and standards-first. No vendor name, URL template, codec, or API is embedded in the core camera architecture.

## Setup workflow

`DISCOVER -> SELECT DEVICE -> CONFIGURE CREDENTIALS -> TEST CONNECTION -> TEST STREAM -> SHOW PREVIEW -> SAVE CAMERA`

The workflow is available under `/api/v1/camera-setup`:

- `GET /discover`: ONVIF WS-Discovery plus optional bounded CIDR probing
- `POST /test-connection`: checks the standard RTSP service port
- `POST /test-stream`: opens a candidate stream and reads a frame
- `POST /compatibility`: returns resolution, FPS, codec/transport, and compatibility status
- `POST /health`: performs a live stream health check with latency
- `POST /save`: persists a tested stream configuration
- `GET /{camera_id}/preview`: returns the newest JPEG from an active stream

## Discovery architecture

`DiscoveryProvider` is the extension boundary. `OnvifDiscoveryProvider` implements the standard WS-Discovery probe for Network Video Transmitters. Additional standards or vendor integrations can be added as providers or adapters without changing `CameraProtocol`, `CameraConfig`, or the realtime pipeline.

Discovery returns `DiscoveredDevice` and `CameraCapabilities` metadata. Devices are classified generically as IP cameras or NVRs when their discovery response provides enough evidence. Generic subnet probing only checks common camera service ports and never assumes a brand.

## Capability model

`CameraCapabilities` contains:

- resolution
- FPS
- codec
- stream URLs
- ONVIF support
- RTSP support
- available profiles
- main stream
- substream

ONVIF profile and stream URL enrichment is intentionally provider-owned. A future ONVIF metadata adapter can authenticate and query device, media, and profile services without leaking SOAP or vendor details into the core camera code.

## Credentials

API passwords use Pydantic `SecretStr`, are never included in discovery payloads or response models, and are held behind `CredentialStore` references during setup. The current store is process-local to provide a secure API boundary for this phase; production deployment must replace it with an external secret manager or encrypted-at-rest credential provider before multi-process deployment. Existing legacy camera persistence still has plaintext credential columns and should be migrated to secret references before production use.

Face recognition is not part of Phase 4.
