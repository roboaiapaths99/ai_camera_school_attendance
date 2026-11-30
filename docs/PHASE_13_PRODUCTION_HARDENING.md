# Phase 13: Production Hardening, Real-Time Camera, and Latency Fix

## Audit summary

The audit found that the prior implementation JPEG-encoded every RTSP frame, repeatedly submitted the same cached frame from the manager, awaited Redis writes on the manager path, refreshed watchdog freshness from stale frames, used synchronous inference in the event loop, and rendered hard-coded frontend telemetry. The Redis frame class stored metadata only but was not a valid raw-frame transport and was removed from the manager’s real-time path.

## Final real-time architecture

`Camera -> RTSP decoder -> local one-slot decoded-frame buffer -> AI processor -> detection -> tracking -> recognition -> attendance -> database`

The browser preview is a separate diagnostic read of the latest captured frame. It never consumes the AI queue. PostgreSQL, Redis, API requests, recognition, and attendance do not run inside the RTSP capture thread.

## Implemented hardening

- RTSP frames remain decoded NumPy arrays in local memory.
- JPEG encoding occurs only in the preview/debug response boundary.
- Realtime queue default is one slot and producers never wait.
- Manager deduplicates cached frame IDs.
- Redis is no longer called by the camera manager’s frame path.
- AI inference, decode, and debug encoding run outside the asyncio event loop.
- Frame timestamps include capture/decode/processing stages and frame age at AI start.
- Frame age status is exposed as healthy, degraded, warning, or critical.
- Camera watchdog freshness is based on new frame IDs and can transition to reconnecting.
- Reconnect rebuilds the camera, latest-frame pipeline, and watchdog state.
- Backend selection supports OpenCV, FFmpeg, and GStreamer API preferences with OpenCV fallback.
- Credentials are redacted from config logs and health diagnostics.
- Camera setup, lifecycle, and detection runtime routes require authentication.
- Frontend demo camera/attendance telemetry was removed. Missing backend data displays `UNKNOWN`.
- Docker images include the frontend assets.
- CPU Compose deployment and NVIDIA CUDA override are available.
- Persistent database/Redis volumes, restart policies, health checks, offline outbox sync, secret files, and backup tooling remain enabled.

## Diagnostics

Real stream measurement is available through:

```text
python scripts/real_rtsp_diagnostic.py --url rtsp://user:password@camera/stream --duration 30 --backend opencv
```

The script reports stream connection, resolution, codec, source/capture FPS, frame age, latency percentiles, dropped frames, reconnects, errors, backend, and queue depth. It does not fabricate AI metrics; AI FPS is explicitly `NOT_RUN` unless a detection worker is separately connected.

The API camera diagnostics endpoint also reports camera and pipeline metrics, including frame-age status, queue depth, dropped frames, reconnect count, and separate `ai_status`.

## Performance evidence

The synthetic Phase 12 benchmark and latest-frame regression prove bounded virtual queue depth and non-continuous latency growth under slow inference. This is synthetic evidence only.

**REAL STREAM LATENCY:**

- p50: `NOT VERIFIED — REQUIRES REAL CAMERA`
- p95: `NOT VERIFIED — REQUIRES REAL CAMERA`
- p99: `NOT VERIFIED — REQUIRES REAL CAMERA`
- maximum: `NOT VERIFIED — REQUIRES REAL CAMERA`

**LATENCY UNDER AI OVERLOAD:**

- synthetic initial/final frame age: bounded by the benchmark model
- real initial/final frame age: `NOT VERIFIED — REQUIRES REAL CAMERA`
- continuous real latency growth: `NOT VERIFIED — REQUIRES REAL CAMERA`

The project must not be called production-ready for a school deployment until the diagnostic has been run against representative cameras/NVRs and the measured acceptance thresholds have been reviewed.

## Failure scenarios

- RTSP disconnect/reconnect: watchdog and manager recovery paths are implemented; physical reconnect behavior is `NOT VERIFIED — REQUIRES REAL CAMERA`.
- Database slowdown/unavailability: local video path does not await database work; durable attendance/outbox recovery requires integration testing against the deployed PostgreSQL service.
- Redis unavailable: manager frame capture no longer uses Redis; Redis-backed metadata consumers may report degradation.
- Internet unavailable: local attendance remains independent; sync items remain in the durable outbox until connectivity returns.
- Decoder failure and malformed streams: RTSP health/error paths record failures and reconnect; vendor-specific behavior requires real camera testing.

## Deployment

CPU:

```text
docker compose up -d --build
```

NVIDIA:

```text
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

Secrets:

```text
docker compose -f docker-compose.yml -f docker-compose.secrets.yml up -d --build
```

The default Compose credentials are development convenience values and must be replaced. Keep `secrets/` outside version control and set `FACE_EMBEDDING_KEY`, `AUTH_SECRET`, and database credentials through mounted secret files in deployment.

## Test status

The full backend suite passes after hardening. Existing deprecation warnings remain for legacy Pydantic validators and `datetime.utcnow()` usage; they do not invalidate the realtime acceptance tests.
