#!/usr/bin/env python
"""Compare the reference solution with the unmodified starter (golden crosscheck).

Writes ``evidence/golden_crosscheck.txt``: every hidden correctness scenario and
the timing/scaling workloads must produce identical ``summary()`` dicts (trace
digest, final states, reads, clients, counters) on both implementations.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

sys.path.insert(0, str(common.VERIFIER_DIR))
import hidden_spec  # noqa: E402
from hidden_cases import all_cases  # noqa: E402


def main() -> int:
    """Run the crosscheck and write the evidence file."""
    work = Path(tempfile.mkdtemp(prefix="concord-golden-"))
    ref = common.make_ref_workspace(work / "ref")
    lines: list[str] = []
    lines.append("CONCORD golden crosscheck: unmodified starter (oracle) vs reference solution")
    lines.append(f"reference workspace: {ref}")
    lines.append("")
    with tempfile.TemporaryDirectory(prefix="concord-golden-out-") as tmp_name:
        tmp = Path(tmp_name)
        oracle = common.run_runner(common.BASELINE, "cases", tmp / "oracle.json")
        reference = common.run_runner(ref, "cases", tmp / "reference.json")
        cases = all_cases()
        identical = 0
        for case in cases:
            name = case["name"]
            left = oracle["results"][name]
            right = reference["results"][name]
            same = (
                left["error"] is None
                and right["error"] is None
                and common.canonical(left["summary"]) == common.canonical(right["summary"])
                and left["checks"]["ok"]
                and right["checks"]["ok"]
            )
            identical += 1 if same else 0
            summary = right["summary"] or {}
            coverage = right["checks"]["coverage"] if right["checks"] else {}
            lines.append(
                f"{name:36s} {'IDENTICAL' if same else 'MISMATCH':9s} "
                f"trace={summary.get('trace_digest', '?')[:16]}… events={summary.get('trace_events')} "
                f"installs={coverage.get('installs')} snapshots={coverage.get('snapshots')} "
                f"reads_ok={coverage.get('reads_ok')} timeouts={coverage.get('reads_timeout')}"
            )
        lines.append("")
        lines.append(f"hidden cases: {identical}/{len(cases)} identical summaries and independent checks")
        workload_ok = 0
        for label, seed, size in (
            ("timing", hidden_spec.TIMING_SEED, hidden_spec.TIMING_SIZE),
            ("scaling-small", hidden_spec.SCALING_SEED, hidden_spec.SCALING_SMALL),
        ):
            left = common.run_runner(common.BASELINE, "timing", tmp / f"oracle-{label}.json", seed=seed, size=size)
            right = common.run_runner(ref, "timing", tmp / f"ref-{label}.json", seed=seed, size=size)
            same = common.canonical(left["summary"]) == common.canonical(right["summary"])
            workload_ok += 1 if same else 0
            lines.append(
                f"workload {label:13s} seed={seed} size={size:5d} "
                f"{'IDENTICAL' if same else 'MISMATCH'} "
                f"trace={right['summary']['trace_digest'][:16]}… "
                f"oracle={left['elapsed']:.3f}s reference={right['elapsed']:.3f}s"
            )
        lines.append(f"workload outputs: {workload_ok}/2 identical summaries")
        ok = identical == len(cases) and workload_ok == 2
        lines.append("")
        lines.append("RESULT: " + ("all traces identical" if ok else "MISMATCH FOUND"))
    target = common.EVIDENCE / "golden_crosscheck.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
