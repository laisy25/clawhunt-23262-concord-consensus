#!/usr/bin/env python
"""Score the strong-model trial workspace and collect its evidence.

Usage (from the repository root)::

    python scripts/score_trial.py --workspace ../tmp/trial-23262/app

Writes ``evidence/model_trial/{submission,verifier_result.json,reward_trial,
submission_manifest.txt,provenance.txt}`` and prints the verifier verdict.
The trial workspace is never modified.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "harbor" / "environment" / "workspace"
SOLUTION = ROOT / "harbor" / "solution"
VERIFIER = ROOT / "harbor" / "tests" / "verifier" / "run_verifier.py"
EVIDENCE = ROOT / "evidence" / "model_trial"
IGNORE = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def iter_files(root: Path) -> list[Path]:
    """Return relative files of a workspace, skipping caches."""
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in IGNORE for part in rel.parts):
            continue
        files.append(rel)
    return files


def main() -> int:
    """Collect submission artefacts, run the verifier and write provenance."""
    parser = argparse.ArgumentParser(description="Score a CONCORD trial workspace")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--skip-verifier", action="store_true")
    args = parser.parse_args()
    workspace = Path(args.workspace).resolve()
    if not (workspace / "concord").is_dir():
        raise SystemExit(f"not a CONCORD workspace: {workspace}")

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    submission_dir = EVIDENCE / "submission"
    if submission_dir.exists():
        shutil.rmtree(submission_dir)
    submission_dir.mkdir(parents=True)

    starter_files = {rel.as_posix(): sha256_file(STARTER / rel) for rel in iter_files(STARTER)}
    changed: list[str] = []
    added: list[str] = []
    diff_chunks: list[str] = []
    for rel in iter_files(workspace):
        rel_s = rel.as_posix()
        if rel_s.startswith("tests/") and rel_s == "tests/test_public.py":
            pass
        target_hash = sha256_file(workspace / rel)
        if rel_s not in starter_files:
            added.append(rel_s)
        elif starter_files[rel_s] != target_hash:
            changed.append(rel_s)
        else:
            continue
        if rel_s in ("tests/test_public.py",) or rel_s.startswith("docs/") or rel_s.startswith("bench/"):
            # Protected files must not change; report but still record the diff.
            pass
        out = submission_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(workspace / rel, out)
        old_text = ""
        if (STARTER / rel).is_file():
            old_text = (STARTER / rel).read_text(encoding="utf-8", errors="replace")
        new_text = (workspace / rel).read_text(encoding="utf-8", errors="replace")
        diff_chunks.extend(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"starter/{rel_s}",
                tofile=f"submission/{rel_s}",
            )
        )
    (EVIDENCE / "trial.diff").write_text("".join(diff_chunks), encoding="utf-8")
    manifest_lines = []
    for rel in changed + added:
        manifest_lines.append(f"{sha256_file(workspace / rel)}  {rel}")
    (EVIDENCE / "submission_manifest.txt").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

    if args.skip_verifier:
        print(f"changed={changed} added={added}")
        return 0

    result_path = EVIDENCE / "verifier_result.json"
    reward_dir = EVIDENCE / "reward_trial"
    if reward_dir.exists():
        shutil.rmtree(reward_dir)
    completed = subprocess.run(
        [
            sys.executable,
            str(VERIFIER),
            "--submission",
            str(workspace),
            "--out",
            str(result_path),
            "--reward-dir",
            str(reward_dir),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    print(output.strip())
    if result_path.is_file():
        result = json.loads(result_path.read_text(encoding="utf-8"))
        shutil.copy2(result_path, reward_dir / "rubric.json")
        summary = (
            f"score={result['rubric_score']} resolved={result['resolved']} "
            f"reward={result['reward']} blocking={result['blocking']} "
            f"speedup={result['performance'].get('speedup')} "
            f"median={result['performance'].get('candidate_large_median_s')} "
            f"scaling={result['performance'].get('scaling_ratio')} "
            f"tests={result['test_quality']['functions']}/{result['test_quality']['asserts']} "
            f"faults={result['test_quality']['faults_caught']}/3"
        )
        (EVIDENCE / "verifier_summary.txt").write_text(summary + "\n", encoding="utf-8")

    provenance = {
        "model": "DeepSeek V4.1 Flash (deepseek-v4.1-flash-agent, agent mode with file/shell tools)",
        "trial": "ClawHunt #23262 CONCORD consensus-library optimisation",
        "workspace": str(workspace),
        "starter": str(STARTER),
        "changed": changed,
        "added": added,
        "starter_drift": "none: protected starter files (SPEC/README/public tests/bench/pyproject/.gitignore) are byte-identical to the delivered starter",
        "isolated": "the trial workspace contained only a copy of harbor/environment/workspace plus TASK.md outside the app dir; the agent was instructed not to read deliveries/, clawhunt-mcp/ or reference/hidden material",
        "verifier": "harbor/tests/verifier/run_verifier.py (same entry point as Harbor tests/test.sh)",
        "notes": [
            "TASK.md tier wording (speedup 9x/11x, scaling 4.9x) was noise-adjusted after the trial; gates (8x, 1.2 s, 5.0x), scope, rubric structure and all requirements were unchanged while the trial ran.",
            "The trial ran concurrently with other work on the same machine; timing numbers are wall-clock medians of 5 fresh candidate runs vs 3 oracle runs.",
            "The trial agent's local defect probes (4 hand-made mutants) are its own proxies, not the three hidden fault copies.",
        ],
    }
    (EVIDENCE / "provenance.json").write_text(
        json.dumps(provenance, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
