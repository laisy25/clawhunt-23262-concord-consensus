#!/usr/bin/env python
"""Run the three calibration variants against the hidden verifier.

Writes ``evidence/verifier_{scope_violation,weak_tests,semantic_fault}.json``
and matching ``.txt`` summaries + ``evidence/reward_<variant>/reward.txt``.
Expected: each variant is resolved=false / reward=0 with the intended blocking
criterion failing.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

VERIFIER = common.VERIFIER_DIR / "run_verifier.py"

WEAK_TESTS = '''"""Weak smoke tests used as a calibration variant."""

from concord import Cluster, ClusterConfig


def test_smoke_cluster_runs() -> None:
    """A cluster elects a leader."""
    cluster = Cluster(ClusterConfig(seed=1))
    cluster.run(30)
    assert cluster.leader() is not None


def test_smoke_propose() -> None:
    """A leader accepts a proposal."""
    cluster = Cluster(ClusterConfig(seed=2))
    cluster.run(40)
    leader = cluster.leader()
    assert leader is not None
    result = cluster.propose(leader, "SET a 1")
    assert result["ok"] is True


def test_smoke_read() -> None:
    """A leader answers a read."""
    cluster = Cluster(ClusterConfig(seed=3))
    cluster.run(40)
    leader = cluster.leader()
    assert leader is not None
    seq = cluster.request_read(leader, "a")
    cluster.run(10)
    assert cluster.read_result(seq) is not None
'''


def score_variant(name: str, workspace: Path) -> dict:
    """Run the verifier on one variant and save its evidence."""
    json_path = common.EVIDENCE / f"verifier_{name}.json"
    reward_dir = common.EVIDENCE / f"reward_{name}"
    if reward_dir.exists():
        shutil.rmtree(reward_dir)
    result = common.run_command(
        [
            sys.executable,
            str(VERIFIER),
            "--submission",
            str(workspace),
            "--out",
            str(json_path),
            "--reward-dir",
            str(reward_dir),
        ],
        cwd=common.ROOT,
        timeout=900,
    )
    rubric = json.loads(json_path.read_text(encoding="utf-8"))
    summary = (
        f"{name}: score={rubric['rubric_score']} resolved={rubric['resolved']} "
        f"reward={rubric['reward']} blocking={rubric['blocking']}\n"
        f"  scores={ {k: v['score'] for k, v in rubric['scores'].items()} }\n"
        + "\n".join("  " + line for line in result["output"].strip().splitlines()[-8:])
    )
    (common.EVIDENCE / f"verifier_{name}.txt").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    return rubric


def main() -> int:
    """Build the calibration variants and score them."""
    common.EVIDENCE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="concord-calibration-") as tmp_name:
        tmp = Path(tmp_name)

        # 1) reference solution + an out-of-scope edit -> BC-4 fails
        scope_ws = common.make_ref_workspace(tmp / "scope_violation")
        with (scope_ws / "README.md").open("a", encoding="utf-8") as handle:
            handle.write("\n<!-- out-of-scope edit for calibration -->\n")
        scope = score_variant("scope_violation", scope_ws)

        # 2) reference solution + weak smoke-only tests -> BC-3 fails
        weak_ws = common.make_ref_workspace(tmp / "weak_tests")
        (weak_ws / "tests" / "test_optimized.py").write_bytes(WEAK_TESTS.encode("utf-8"))
        weak = score_variant("weak_tests", weak_ws)

        # 3) starter + quorum-commit fault + reference tests -> BC-1/2/3 fail
        defect_ws = common.make_base_workspace(tmp / "semantic_fault")
        for path in (defect_ws / "concord").glob("*.py"):
            path.unlink()
        for path in (common.FAULTS / "fault_quorum_too_small" / "concord").glob("*.py"):
            (defect_ws / "concord" / path.name).write_bytes(path.read_bytes())
        shutil.copy2(
            common.SOLUTION / "tests" / "test_optimized.py",
            defect_ws / "tests" / "test_optimized.py",
        )
        defect = score_variant("semantic_fault", defect_ws)

    expectations = [
        ("scope_violation", scope, "scope"),
        ("weak_tests", weak, "test_quality"),
        ("semantic_fault", defect, "correctness"),
    ]
    ok = True
    for name, rubric, blocking_key in expectations:
        passed = rubric["resolved"] is False and rubric["reward"] == 0 and rubric["blocking"][blocking_key] is False
        ok = ok and passed
        print(f"calibration {name:16s} expected blocking[{blocking_key}]=False -> {'OK' if passed else 'UNEXPECTED'}")
    print("RESULT:", "all calibration variants behave as designed" if ok else "CALIBRATION MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
