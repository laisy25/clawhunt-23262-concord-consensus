"""Benchmark driver for CONCORD (protected; do not edit).

Usage (from the workspace root)::

    python bench/bench.py --profile replication --seed 23062 --repeat 3
    python bench/bench.py --profile failover --seed 23063
    python bench/bench.py --profile scaling --size 300 --seed 23064
    python bench/bench.py --profile mixed --seed 23065 --repeat 1

The script rebuilds the scenario for every repeat, measures wall-clock seconds
and prints one JSON object containing the deterministic outcome digest and the
timing statistics.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bench.workload import DEFAULT_SEED, PROFILES, build_scenario, run_scenario  # noqa: E402


def parse_args() -> argparse.Namespace:
    """Parse command-line options."""
    parser = argparse.ArgumentParser(description="CONCORD benchmark driver")
    parser.add_argument("--profile", required=True, choices=sorted(PROFILES))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--size", type=int, default=None, help="override the profile size")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--json", action="store_true", help="accepted for compatibility")
    return parser.parse_args()


def main() -> int:
    """Run the benchmark and print one JSON summary line."""
    args = parse_args()
    if args.repeat < 1:
        raise SystemExit("--repeat must be >= 1")
    scenario = build_scenario(args.profile, args.seed, args.size)
    times: list[float] = []
    summary: dict[str, object] = {}
    for _ in range(args.repeat):
        scenario = build_scenario(args.profile, args.seed, args.size)
        start = time.perf_counter()
        summary = run_scenario(scenario)
        times.append(time.perf_counter() - start)
    result = {
        "profile": args.profile,
        "seed": args.seed,
        "size": scenario["size"],
        "ticks": scenario["ticks"],
        "repeat": args.repeat,
        "times_s": [round(item, 4) for item in times],
        "median_s": round(statistics.median(times), 4),
        "best_s": round(min(times), 4),
        "trace_digest": summary.get("trace_digest"),
        "trace_events": summary.get("trace_events"),
        "messages_sent": summary.get("messages_sent"),
        "client_ok": sum(
            1
            for item in summary.get("client_results", [])
            if isinstance(item, dict) and item.get("ok")
        ),
    }
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
