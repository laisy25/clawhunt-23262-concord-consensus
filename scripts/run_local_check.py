#!/usr/bin/env python
"""Rebuild the CONCORD evidence bundle with one command.

Usage (from the repository root)::

    python scripts/run_local_check.py                       # ref tests/bench/verifier
    python scripts/run_local_check.py --with-baseline       # + starter verifier
    python scripts/run_local_check.py --with-baseline --with-calibration

Writes ``evidence/tests.txt``, ``evidence/bench.txt`` and delegates the golden
crosscheck, mutant check, verifier runs, calibration variants, identify and
checksums to the sibling scripts.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

VERIFIER = common.VERIFIER_DIR / "run_verifier.py"


def write_text(path: Path, text: str) -> None:
    """Write UTF-8 LF text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))


def pytest(workspace: Path, target: str) -> dict:
    """Run pytest for one target inside a workspace."""
    return common.run_command(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            target,
        ],
        cwd=workspace,
        timeout=420,
    )


def bench(workspace: Path, args: list[str]) -> tuple[str, dict]:
    """Run bench/bench.py and return (command line, parsed JSON)."""
    result = common.run_command(
        [sys.executable, "bench/bench.py", *args], cwd=workspace, timeout=300
    )
    line = result["output"].strip().splitlines()[-1] if result["output"].strip() else "{}"
    return "python bench/bench.py " + " ".join(args), json.loads(line)


def build_tests_evidence(ref: Path, base: Path) -> None:
    """Write evidence/tests.txt: reference tests, ruff, starter public tests."""
    lines = ["CONCORD evidence: tests and lint", ""]
    lines.append("== reference solution: pytest (tests/test_public.py + tests/test_optimized.py) ==")
    result = pytest(ref, "tests")
    lines.append(result["output"].strip())
    lines.append(f"exit={result['returncode']}")
    lines.append("")
    lines.append("== reference solution: ruff check concord tests ==")
    ruff = common.run_command(
        [sys.executable, "-m", "ruff", "check", "concord", "tests"], cwd=ref, timeout=120
    )
    lines.append(ruff["output"].strip())
    lines.append(f"exit={ruff['returncode']}")
    lines.append("")
    lines.append("== unmodified starter: pytest (tests/test_public.py) ==")
    base_result = pytest(base, "tests/test_public.py")
    lines.append(base_result["output"].strip())
    lines.append(f"exit={base_result['returncode']}")
    write_text(common.EVIDENCE / "tests.txt", "\n".join(lines) + "\n")
    assert "passed" in result["output"] and result["returncode"] == 0, "reference tests failed"
    assert "passed" in base_result["output"] and base_result["returncode"] == 0, "starter tests failed"
    print("tests.txt: reference", result["output"].strip().splitlines()[-1], "| starter", base_result["output"].strip().splitlines()[-1])


def build_bench_evidence(ref: Path, base: Path) -> None:
    """Write evidence/bench.txt: reference vs starter across the public profiles."""
    lines = ["CONCORD evidence: benchmark (Windows, Python 3.14, single machine)", ""]
    plans = [
        ("replication", ["--profile", "replication", "--seed", "23062", "--size", "2400"]),
        ("scaling-600", ["--profile", "scaling", "--seed", "23064", "--size", "600"]),
        ("scaling-2400", ["--profile", "scaling", "--seed", "23064", "--size", "2400"]),
        ("failover", ["--profile", "failover", "--seed", "23063"]),
        ("mixed", ["--profile", "mixed", "--seed", "23065"]),
    ]
    records: dict[str, dict[str, dict]] = {"reference": {}, "starter": {}}
    for label, args in plans:
        command, ref_result = bench(ref, args + ["--repeat", "3"])
        _, base_result = bench(base, args + ["--repeat", "1"])
        records["reference"][label] = ref_result
        records["starter"][label] = base_result
        lines.append(f"== {label} ==")
        lines.append(f"$ {command} --repeat 3   # reference")
        lines.append(json.dumps(ref_result, sort_keys=True))
        lines.append(f"$ {command} --repeat 1   # unmodified starter")
        lines.append(json.dumps(base_result, sort_keys=True))
        lines.append("")
    rep_base = records["starter"]["replication"]["median_s"]
    rep_ref = records["reference"]["replication"]["median_s"]
    sc_small = records["reference"]["scaling-600"]["median_s"]
    sc_large = records["reference"]["scaling-2400"]["median_s"]
    lines.append("== summary ==")
    lines.append(f"replication 2400: starter {rep_base:.4f}s -> reference {rep_ref:.4f}s => speedup {rep_base / rep_ref:.2f}x")
    lines.append(f"scaling 600 -> 2400 (reference): {sc_small:.4f}s -> {sc_large:.4f}s => ratio {sc_large / sc_small:.2f}x")
    lines.append(f"trace digests equal (replication): {records['reference']['replication']['trace_digest'] == records['starter']['replication']['trace_digest']}")
    write_text(common.EVIDENCE / "bench.txt", "\n".join(lines) + "\n")
    print(f"bench.txt: replication starter {rep_base:.3f}s -> reference {rep_ref:.3f}s ({rep_base / rep_ref:.1f}x), scaling {sc_large / sc_small:.2f}x")


def run_verifier_solver(workspace: Path, label: str, out_name: str) -> dict:
    """Run the hidden verifier on ``workspace`` and save JSON + text evidence."""
    out = common.EVIDENCE / out_name
    reward_dir = common.EVIDENCE / f"reward_{label}"
    if reward_dir.exists():
        shutil.rmtree(reward_dir)
    result = common.run_command(
        [
            sys.executable,
            str(VERIFIER),
            "--submission",
            str(workspace),
            "--out",
            str(out),
            "--reward-dir",
            str(reward_dir),
        ],
        cwd=common.ROOT,
        timeout=900,
    )
    rubric = json.loads(out.read_text(encoding="utf-8"))
    lines = [
        f"verifier on {label}: score={rubric['rubric_score']} resolved={rubric['resolved']} reward={rubric['reward']}",
        f"blocking={rubric['blocking']}",
        f"scores={ {key: value['score'] for key, value in rubric['scores'].items()} }",
        "",
        result["output"].strip(),
    ]
    write_text(common.EVIDENCE / f"{out_name.replace('.json', '.txt')}", "\n".join(lines) + "\n")
    print(f"{label}: score={rubric['rubric_score']} resolved={rubric['resolved']} reward={rubric['reward']}")
    return rubric


def build_identify_and_checksums() -> None:
    """Run identify.py and write SHA256SUMS + evidence/MANIFEST.sha256."""
    identify = common.run_command([sys.executable, "identify.py"], cwd=common.ROOT, timeout=180)
    write_text(common.EVIDENCE / "identify.txt", identify["output"])
    check = common.run_command([sys.executable, "identify.py", "--check"], cwd=common.ROOT, timeout=600)
    write_text(common.EVIDENCE / "identify_check.txt", check["output"])
    print(check["output"].strip().splitlines()[-1])

    ignore_parts = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
    root_files: list[str] = []
    for path in sorted(common.ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(common.ROOT)
        if any(part in ignore_parts for part in rel.parts):
            continue
        posix = rel.as_posix()
        if posix.startswith("evidence/") or posix == "SHA256SUMS" or posix.startswith("tmp/"):
            continue
        root_files.append(posix)
    lines = [f"{common.sha256_file(common.ROOT / rel)}  {rel}" for rel in root_files]
    write_text(common.ROOT / "SHA256SUMS", "\n".join(lines) + "\n")

    evidence_files: list[str] = []
    for path in sorted(common.EVIDENCE.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(common.EVIDENCE).as_posix()
        if rel == "MANIFEST.sha256":
            continue
        evidence_files.append(rel)
    manifest_lines = [
        f"{common.sha256_file(common.EVIDENCE / rel)}  evidence/{rel}" for rel in evidence_files
    ]
    write_text(common.EVIDENCE / "MANIFEST.sha256", "\n".join(manifest_lines) + "\n")
    print(f"checksums: {len(root_files)} root files, {len(evidence_files)} evidence files")


def main() -> int:
    """Run the selected evidence rebuild steps."""
    parser = argparse.ArgumentParser(description="Rebuild CONCORD evidence")
    parser.add_argument("--with-baseline", action="store_true", help="also score the unmodified starter")
    parser.add_argument("--with-calibration", action="store_true", help="also score the 3 calibration variants")
    parser.add_argument("--skip-verifier", action="store_true", help="skip verifier runs (dev only)")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="concord-local-") as tmp_name:
        tmp = Path(tmp_name)
        ref = common.make_ref_workspace(tmp / "ref")
        base = common.make_base_workspace(tmp / "base")
        build_tests_evidence(ref, base)
        build_bench_evidence(ref, base)
        for script in ("make_golden_crosscheck.py", "make_mutants.py"):
            result = common.run_command([sys.executable, str(common.ROOT / "scripts" / script)], cwd=common.ROOT, timeout=900)
            print(f"{script}: exit={result['returncode']} {result['output'].strip().splitlines()[-1] if result['output'].strip() else ''}")
        if not args.skip_verifier:
            rubric = run_verifier_solver(ref, "reference", "verifier_reference.json")
            if args.with_baseline:
                run_verifier_solver(base, "baseline", "verifier_baseline.json")
            if args.with_calibration:
                result = common.run_command(
                    [sys.executable, str(common.ROOT / "scripts" / "make_calibration.py")],
                    cwd=common.ROOT,
                    timeout=1800,
                )
                print(result["output"].strip().splitlines()[-1] if result["output"].strip() else "calibration: no output")
        build_identify_and_checksums()
    print("local check complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
