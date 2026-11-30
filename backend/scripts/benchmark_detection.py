"""Benchmark a detector against an offline video or image directory.

Example:
    python scripts/benchmark_detection.py --source sample.mp4 --model yolo11n.pt
"""
from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path

import cv2

from app.cameras.base_camera import FrameData
from app.detection_engine import DetectionMetrics, load_detection_model


async def benchmark(source: str, model_path: str, confidence: float, device: str | None) -> dict:
    model = load_detection_model(model_path, device)
    capture = cv2.VideoCapture(source)
    metrics = DetectionMetrics()
    frame_id = 0
    try:
        while True:
            ok, image = capture.read()
            if not ok:
                break
            encoded, buffer = cv2.imencode(".jpg", image)
            if not encoded:
                continue
            frame = FrameData(frame_id, __import__("datetime").datetime.utcnow(), buffer.tobytes(), image.shape[1], image.shape[0], "jpeg")
            metrics.frames_received += 1
            started = time.perf_counter()
            model.infer([image], confidence)
            metrics.record(frame, (time.perf_counter() - started) * 1000, model.device)
            frame_id += 1
    finally:
        capture.release()
    return metrics.to_dict()


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark real-time person detection")
    parser.add_argument("--source", required=True, help="Video file, camera URL, or image source")
    parser.add_argument("--model", default="yolo11n.pt")
    parser.add_argument("--confidence", type=float, default=0.5)
    parser.add_argument("--device", default=None, help="cpu or cuda:0; auto-selects when omitted")
    args = parser.parse_args()
    results = asyncio.run(benchmark(args.source, args.model, args.confidence, args.device))
    for key, value in results.items():
        print(f"{key}: {value:.2f}" if isinstance(value, float) else f"{key}: {value}")


if __name__ == "__main__":
    main()
