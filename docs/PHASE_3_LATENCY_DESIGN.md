# Phase 3: Real-Time Streaming and Latency Control

## Goal

This phase keeps the camera stream responsive even when AI inference is slower than capture. The system prioritizes freshness over backlog. When processing falls behind, stale frames are dropped and the newest frame is processed instead of allowing latency to accumulate.

## Design Principles

### 1. Separate capture from processing

The pipeline separates the concerns into discrete stages:

- frame capture
- decode / frame preparation
- bounded buffering
- AI consumption

This prevents long-running AI work from blocking camera capture. Capture runs independently and keeps the latest frame available for the consumer.

### 2. Latest-frame policy

The system keeps a bounded in-memory queue. The queue never grows without limit. When full, the oldest queued frame is dropped before the newest frame is appended. The consumer always receives the newest available frame, not an old backlog.

This matches the requirement:

- camera produces 25 FPS
- AI processes 8 FPS
- system still operates near real time
- stale frames are discarded instead of accumulating seconds of lag

### 3. Never allow unbounded backlog

The queue is capped by `max_buffer_size` and `frame_drop_policy="latest"`.

Implementation decision:

- if queue is full, drop oldest frame(s)
- keep newest frame available
- maintain bounded memory use
- preserve responsiveness over historical completeness

### 4. Prefer dropping frames over latency growth

This is the key tradeoff. The system is intentionally designed to drop older frames when the AI path is slower than the stream rate.

This yields:

- stable latency
- bounded memory
- predictable processing schedule
- minimal delay from capture to decision

### 5. Per-frame timestamping and latency measurement

Each `FrameData` record includes timestamps and latency fields:

- `capture_latency_ms`
- `decode_latency_ms`
- `queue_latency_ms`
- `processing_latency_ms`
- `end_to_end_latency_ms`

These are tracked at the frame level and summarized in a rolling sample window so the system can expose current health and performance without blocking the stream.

## Latency Definitions

### Capture latency
Time from camera exposure or stream handoff to local capture/read completion.

### Decode latency
Time required to decode or unpack a compressed frame into an image buffer.

### Queue latency
Time spent waiting in the bounded queue before AI consumption.

### Processing latency
Time needed by the AI consumer to handle the latest frame.

### End-to-end latency
Total time from the frame being captured to the AI processing result being available.

## Real-Time Buffer Model

The `RealtimeStreamPipeline` queue behaves like this:

1. Receive a new frame
2. Check whether queue has reached its maximum allowed length
3. If full, remove the oldest queued frame
4. Append the new frame
5. Keep only the newest frame available for consumption
6. Consume the last frame for inference, dropping any older queued work

This keeps the queue from drifting behind the stream.

## Low-Latency RTSP Behavior

The RTSP capture path is configured to minimize delay by:

- using background capture rather than blocking AI work
- limiting queue size to a small bounded window
- avoiding blocking operations in the capture loop
- reusing the newest frame instead of building a backlog
- keeping reconnection and timeout thresholds configurable

Low-latency RTSP decisions:

- keep frame read loop lightweight
- avoid CPU-intensive logging inside the capture thread
- avoid database writes in the capture path
- never block operations on I/O that affects capture speed

## Non-Blocking Design

### Database writes

Database writes are not part of the critical capture loop. The capture path only stores frame metadata locally and sends the newest frame to the bounded pipeline. Any persistence is kept separate from real-time processing.

### Logging

The video pipeline should never block on logging. Logs are kept lightweight and metadata-only, and use non-blocking design patterns. High-volume frame data is never included in log streams.

### AI consumption

AI processing consumes the latest frame only. If it is slower than the frame source, backlog is discarded. No stale queue accumulation is allowed.

## Recovery and Watchdog Behavior

The system provides graceful recovery for:

- RTSP disconnect
- camera timeout
- corrupted or incomplete frames
- decoder errors
- network interruption

The watchdog tracks whether the stream is still producing fresh frames. If the stream stops producing new timestamps within the configured timeout window, the stream is considered unhealthy and reconnect handling is triggered.

## Metrics Exposed

The pipeline exposes diagnostics for:

- FPS
- dropped frames
- reconnect count
- latency (capture/decode/queue/processing/end-to-end)
- processing time
- buffer depth
- watchdog health

This can be surfaced through the diagnostic endpoint and used for alerting.

## Diagnostic Endpoint Behavior

The live camera health endpoint reports:

- stream state
- connection status
- latest frame age
- buffer depth
- dropped frames
- latency stats
- watchdog status
- reconnect and error counters

This gives operators a near-real-time view of stream health without blocking the capture loop.

## Why this avoids lag

If the camera is at 25 FPS and the AI consumer runs at 8 FPS, the newest frame is always selected. Old frames are discarded, so the processing delay stays near real time instead of accumulating into seconds of backlog.

The effective behavior is:

- capture continues at source rate
- queue remains bounded
- newest frame is always preferred
- stale work is skipped
- latency remains stable

## Files involved

- [backend/app/cameras/base_camera.py](../backend/app/cameras/base_camera.py)
- [backend/app/cameras/stream_pipeline.py](../backend/app/cameras/stream_pipeline.py)
- [backend/app/cameras/camera_manager.py](../backend/app/cameras/camera_manager.py)
- [backend/app/api/v1/camera_lifecycle.py](../backend/app/api/v1/camera_lifecycle.py)
- [backend/tests/cameras/test_stream_pipeline.py](../backend/tests/cameras/test_stream_pipeline.py)

## Summary

Phase 3 keeps the system near real time by making stale-frame dropping intentional and observable. The design prioritizes freshness, bounded memory, and fast recovery over historical completeness.
