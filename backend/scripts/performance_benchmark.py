"""Run Phase 12 edge load scenarios and write a performance report.

Examples:
  python scripts/performance_benchmark.py --duration 10 --cameras 1 2 4 8 16
  python scripts/performance_benchmark.py --duration 30 --json performance-report.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.performance import SyntheticEdgeBenchmark, run_matrix


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark latest-frame edge performance")
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument("--cameras", type=int, nargs="+", default=[1, 2, 4, 8, 16])
    parser.add_argument("--scenario", default=None, choices=list("ABCDEFGHIJKLM"))
    parser.add_argument("--json", dest="json_path", default="performance-report.json")
    args = parser.parse_args()
    benchmark = SyntheticEdgeBenchmark(args.duration)
    results = [benchmark.run(camera_count, args.scenario or "A") for camera_count in args.cameras] if args.scenario else run_matrix(args.duration)
    report = {"phase": 12, "duration_seconds": args.duration, "results": [result.to_dict() for result in results], "all_passed": all(result.passed for result in results)}
    Path(args.json_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    if not report["all_passed"]:
        raise SystemExit("Latency invariant failed")


if __name__ == "__main__":
    main()
