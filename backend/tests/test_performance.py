"""Phase 12 real-time stress and latency invariant tests."""
from app.performance import SyntheticEdgeBenchmark


def test_slow_ai_drops_frames_without_continuous_latency_growth():
    result = SyntheticEdgeBenchmark(duration_seconds=8).run(1, "A", source_fps=30, inference_fps=5)

    assert result.dropped_frames > 0
    assert result.maximum_queue_depth <= 3
    assert result.p95_latency_ms < 250
    assert result.latency_growth_ms < 100
    assert result.passed


def test_camera_matrix_stays_bounded_under_high_camera_count():
    benchmark = SyntheticEdgeBenchmark(duration_seconds=3)
    results = [benchmark.run(cameras, "A", source_fps=25, inference_fps=8) for cameras in (1, 2, 4, 8, 16)]

    assert all(result.maximum_queue_depth <= 3 for result in results)
    assert all(result.latency_growth_ms < 100 for result in results)
    assert all(result.dropped_frames > 0 for result in results)


def test_fault_scenarios_still_produce_operational_metrics():
    benchmark = SyntheticEdgeBenchmark(duration_seconds=3)
    results = [benchmark.run(2, scenario) for scenario in "BCDEGJKLM"]

    assert all(result.average_latency_ms >= 0 for result in results)
    assert all(result.maximum_queue_depth <= 3 for result in results)
    assert next(result for result in results if result.scenario == "E").reconnect_time_ms is not None
