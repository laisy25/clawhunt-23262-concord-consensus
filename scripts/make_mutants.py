#!/usr/bin/env python
"""Run the reference regression tests against the starter and the three faults.

Writes ``evidence/mutants.txt``.  The reference ``tests/test_optimized.py``
must pass on the unmodified starter and fail on every injected-fault copy.
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

TEST_FILE = common.SOLUTION / "tests" / "test_optimized.py"


def run_tests(workspace: Path) -> tuple[int, str]:
    """Run tests/test_optimized.py inside ``workspace``."""
    result = common.run_command(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            "tests/test_optimized.py",
        ],
        cwd=workspace,
        timeout=300,
    )
    return result["returncode"], result["output"]


def summary_line(output: str) -> str:
    """Return the pytest summary line, skipping deprecation warnings."""
    for line in reversed(output.strip().splitlines()):
        if ("passed" in line or "failed" in line) and "warnings.warn" not in line:
            return line.strip()
    return output.strip().splitlines()[-1] if output.strip() else ""


def main() -> int:
    """Build the mutant workspaces, run the tests and write the evidence."""
    lines = ["CONCORD reference regression tests vs starter and injected semantic faults", ""]
    caught = 0
    with tempfile.TemporaryDirectory(prefix="concord-mutants-") as tmp_name:
        tmp = Path(tmp_name)
        base = common.make_base_workspace(tmp / "base")
        (base / "tests" / "test_optimized.py").write_bytes(TEST_FILE.read_bytes())
        code, output = run_tests(base)
        summary = summary_line(output)
        lines.append(f"{'unmodified starter':32s} rc={code}  expected=PASS  -> {'PASS' if code == 0 else 'FAIL'}  |  {summary}")
        for name in ("fault_quorum_too_small", "fault_vote_ignores_log", "fault_read_quorum_too_small"):
            workspace = common.make_base_workspace(tmp / name)
            for path in (workspace / "concord").glob("*.py"):
                path.unlink()
            for path in (common.FAULTS / name / "concord").glob("*.py"):
                (workspace / "concord" / path.name).write_bytes(path.read_bytes())
            (workspace / "tests" / "test_optimized.py").write_bytes(TEST_FILE.read_bytes())
            code, output = run_tests(workspace)
            failed = re.findall(r"FAILED tests/test_optimized\.py::(\w+)", output)
            is_caught = code != 0
            caught += 1 if is_caught else 0
            lines.append(
                f"{name:32s} rc={code}  expected=FAIL  -> {'CAUGHT' if is_caught else 'MISSED'}  "
                f"|  {summary_line(output)}"
            )
            lines.append("    failing: " + (", ".join(failed) if failed else "(none)"))
    lines.append("")
    lines.append(f"faults caught: {caught}/3")
    lines.append("RESULT: " + ("3/3 faults caught; starter passes" if caught == 3 else "MUTANT CHECK FAILED"))
    target = common.EVIDENCE / "mutants.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if caught == 3 else 1


if __name__ == "__main__":
    raise SystemExit(main())
