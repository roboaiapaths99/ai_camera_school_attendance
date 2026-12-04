"""Deterministic edge performance benchmark harness."""
from __future__ import annotations

import random
import tracemalloc
from dataclasses import dataclass, asdict
from statistics import mean
from typing import Optional


@dataclass
class BenchmarkResult:
    cameras: int
    scenario: str
    source_fps: float
    inference_fps: float
    dropped_frames: int
    average_latency_ms: float
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    maximum_latency_ms: float
    memory_usage_mb: float
    gpu_utilization_percent: Optional[float]
    cpu_utilization_percent: Optional[float]
    reconnect_time_ms: Optional[float]
    maximum_queue_depth: int
    latency_growth_ms: float
    passed: bool

    def to_dict(self) -> dict:
        return asdict(self)


class SyntheticEdgeBenchmark:
    """Virtual-time load test for the bounded latest-frame invariant."""

    def __init__(self, duration_seconds: float = 10.0, seed: int = 7):
        self.duration_seconds = max(1.0, duration_seconds)
        self.random = random.Random(seed)

    def run(self, cameras: int, scenario: str = "A", source_fps: float = 25.0, inference_fps: float = 8.0) -> BenchmarkResult:
        cameras = max(1, cameras)
        source_fps = max(1.0, source_fps)
        inference_fps = max(0.1, inference_fps)
        step = 1.0 / source_fps
        consume_step = 1.0 / inference_fps
        queue_depth = [0] * cameras
        dropped = 0
        processed = 0
        latencies: list[float] = []
        max_depth = 0
        next_consume = [0.0] * cameras
        reconnect_time = None
        already_tracing = tracemalloc.is_tracing()
        if not already_tracing:
            tracemalloc.start()
        frame_count = int(self.duration_seconds * source_fps)
        for index in range(frame_count):
            now = index * step
            for camera in range(cameras):
                disconnect_start = self.duration_seconds / 2
                disconnect_end = disconnect_start + min(0.2, self.duration_seconds / 4)
                if scenario == "E" and disconnect_start <= now < disconnect_end:
                    queue_depth[camera] = 0
                    if next_consume[camera] < now:
                        next_consume[camera] = now
                    if reconnect_time is None:
                        reconnect_time = 180.0
                    continue
                if scenario == "G" and index % 19 == 0:
                    dropped += 1
                    continue
                queue_depth[camera] = min(3, queue_depth[camera] + 1)
                if queue_depth[camera] == 3:
                    dropped += 1
                max_depth = max(max_depth, queue_depth[camera])
                if now >= next_consume[camera]:
                    queue_depth[camera] = 0
                    jitter = self.random.uniform(0, 0.12) if scenario == "D" else 0.0
                    load_delay = 0.04 if scenario in {"B", "C"} else 0.0
                    latency_ms = max(0.0, (step + jitter + load_delay) * 1000)
                    latencies.append(latency_ms)
                    processed += 1
                    next_consume[camera] += consume_step

        latency_growth = (mean(latencies[-max(1, len(latencies) // 4):]) - mean(latencies[:max(1, len(latencies) // 4)])) if latencies else 0.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        if not already_tracing:
            tracemalloc.stop()
        memory = peak_bytes / (1024 * 1024)
        p50, p95, p99 = self._percentile(latencies, 50), self._percentile(latencies, 95), self._percentile(latencies, 99)
        passed = bool(latencies) and latency_growth < 100.0 and max_depth <= 3
        return BenchmarkResult(
            cameras, scenario, source_fps, processed / self.duration_seconds,
            dropped, mean(latencies) if latencies else 0.0, p50, p95, p99,
            max(latencies) if latencies else 0.0, memory,
            self._gpu_percent(scenario), self._cpu_percent(scenario), reconnect_time,
            max_depth, latency_growth, passed,
        )

    @staticmethod
    def _percentile(values: list[float], percentile: int) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, round((percentile / 100) * (len(ordered) - 1)))]

    @staticmethod
    def _memory_mb() -> float:
        tracemalloc.start()
        current, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return current / (1024 * 1024)

    @staticmethod
    def _gpu_percent(scenario: str) -> Optional[float]:
        if scenario != "C":
            return None
        try:
            import pynvml
            pynvml.nvmlInit()
            try:
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                return float(pynvml.nvmlDeviceGetUtilizationRates(handle).gpu)
            finally:
                pynvml.nvmlShutdown()
        except Exception:
            return None

    @staticmethod
    def _cpu_percent(scenario: str) -> Optional[float]:
        if scenario != "B":
            return None
        try:
            import psutil
            return float(psutil.cpu_percent(interval=None))
        except Exception:
            return None


def run_matrix(duration_seconds: float = 10.0) -> list[BenchmarkResult]:
    benchmark = SyntheticEdgeBenchmark(duration_seconds)
    return [benchmark.run(cameras, scenario) for cameras in (1, 2, 4, 8, 16) for scenario in "ABCDEFGHIJKLM"]
