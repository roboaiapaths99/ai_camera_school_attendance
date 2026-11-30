"""Measure an actual RTSP stream without claiming synthetic results are real.

Usage:
  python scripts/real_rtsp_diagnostic.py --url rtsp://... --duration 30
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.cameras.base_camera import CameraConfig, CameraType
from app.cameras.rtsp_camera import RTSPCamera


async def run(url: str, duration: float, backend: str) -> dict:
    camera = RTSPCamera(CameraConfig(1, "diagnostic", CameraType.RTSP, url, video_backend=backend))
    if not await camera.connect():
        return {"stream_connected": False, "error": camera.health.last_error, "stream_status": "offline"}
    started = time.monotonic()
    frames = 0
    ages = []
    try:
        while time.monotonic() - started < duration:
            frame = await camera.capture_frame()
            if frame and frame.frame_id != frames:
                frames += 1
                ages.append(max(0.0, (datetime.utcnow() - (frame.local_capture_timestamp or frame.timestamp)).total_seconds() * 1000))
            await asyncio.sleep(0.01)
    finally:
        await camera.disconnect()
    health = camera.health
    return {
        "stream_connected": True,
        "stream_status": health.state.value,
        "resolution": health.resolution,
        "codec": health.codec or "UNKNOWN",
        "source_fps": health.source_fps,
        "capture_fps": health.capture_fps,
        "ai_fps": "NOT_RUN",
        "frame_age_ms": ages[-1] if ages else "UNKNOWN",
        "average_latency_ms": statistics.fmean(ages) if ages else "UNKNOWN",
        "p50_latency_ms": percentile(ages, 50),
        "p95_latency_ms": percentile(ages, 95),
        "p99_latency_ms": percentile(ages, 99),
        "max_latency_ms": max(ages) if ages else "UNKNOWN",
        "dropped_frames": health.frames_dropped,
        "reconnect_count": health.reconnect_count,
        "errors": health.stream_errors,
        "backend": backend,
        "queue_depth": 0,
        "note": "AI metrics require running the configured detection worker.",
    }


def percentile(values: list[float], percent: int):
    if not values:
        return "UNKNOWN"
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round((percent / 100) * (len(ordered) - 1)))]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--backend", choices=("opencv", "ffmpeg", "gstreamer"), default="opencv")
    args = parser.parse_args()
    result = await run(args.url, args.duration, args.backend)
    for key, value in result.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    asyncio.run(main())
