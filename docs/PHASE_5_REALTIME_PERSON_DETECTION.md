# Phase 5: Real-Time Person Detection

Phase 5 adds person detection as an independent consumer of the camera gateway. It does not control capture, reconnect logic, or buffering.

## Architecture

`CameraConnectionManager.consume_latest_frame()` supplies the newest JPEG frame. `RealTimeDetectionWorker` decodes and submits that frame to a `PersonDetectionModel`. If inference is slower than capture, the camera pipeline has already discarded stale frames, so the worker never processes an unbounded backlog.

`PersonDetectionModel` is the framework boundary. `UltralyticsPersonModel` is the current YOLO adapter, isolated in `app/detection_engine.py`; another ONNX, TensorRT, OpenVINO, or custom adapter can replace it without changing the worker or camera gateway.

## Runtime API

- `POST /api/v1/detection-runtime/{camera_id}/start`
- `POST /api/v1/detection-runtime/{camera_id}/stop`
- `GET /api/v1/detection-runtime/{camera_id}/metrics`
- `GET /api/v1/detection-runtime/{camera_id}/latest`

Start parameters include model path, confidence threshold, device, batch size, and debug overlays. People are selected using the standard COCO person class in the YOLO adapter. Multiple detections per frame are supported.

## Processing behavior

- CUDA is selected automatically when PyTorch reports an available GPU.
- CPU is the fallback.
- Capture remains independent and non-blocking.
- Confidence thresholds are configurable.
- Bounding boxes can be rendered to a debug JPEG.
- Inference time, inference FPS, GPU/CPU processing time, dropped frames, and end-to-end latency are recorded.

## Benchmark

Run an offline benchmark with:

```text
python scripts/benchmark_detection.py --source sample.mp4 --model yolo11n.pt
```

The report includes source FPS, inference FPS, average and p95 inference time, dropped frames, and end-to-end latency.

Face recognition and attendance logic are intentionally excluded.
