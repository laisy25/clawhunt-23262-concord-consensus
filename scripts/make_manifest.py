#!/usr/bin/env python
"""Rebuild ``verifier/manifest.json``, the oracle baseline copy and the faults.

Usage (from the repository root)::

    python scripts/make_manifest.py

The protected starter files are hashed; the unmodified starter ``concord/``
package is copied to ``harbor/tests/verifier/baseline/concord`` (the oracle) and
three single-fault copies are generated under ``harbor/tests/verifier/faults``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "harbor" / "environment" / "workspace"
VERIFIER = ROOT / "harbor" / "tests" / "verifier"

PROTECTED = [
    "docs/SPEC.md",
    "tests/test_public.py",
    "bench/__init__.py",
    "bench/workload.py",
    "bench/bench.py",
    "README.md",
    "pyproject.toml",
    ".gitignore",
]

PUBLIC_API = [
    "Cluster",
    "ClusterConfig",
    "CommandError",
    "ConfigError",
    "Entry",
    "LogError",
    "NOP_COMMAND",
    "NodeNotFoundError",
    "PROTOCOL_VERSION",
    "PartitionError",
    "Replica",
    "ReplicatedLog",
    "Trace",
    "apply_command",
    "stable_hash",
    "state_digest",
    "validate_command",
    "__version__",
]


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_concord(source: Path, target: Path) -> None:
    """Replace ``target/concord`` with a clean copy of ``source``."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def replace_once(path: Path, old: str, new: str) -> None:
    """Replace ``old`` with ``new`` exactly once, raising when absent."""
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{path}: expected 1 occurrence of patch anchor, found {count}")
    path.write_bytes(text.replace(old, new).encode("utf-8"))


def apply_faults() -> None:
    """Generate the three single-fault starter copies used by test-quality checks."""
    faults = VERIFIER / "faults"
    if faults.exists():
        shutil.rmtree(faults)
    specs = {
        "fault_quorum_too_small": (
            "replica.py",
            "        majority = self._quorum()\n        newest = self.commit_index\n",
            "        majority = 2  # injected fault: commit with leader + one peer\n        newest = self.commit_index\n",
        ),
        "fault_vote_ignores_log": (
            "replica.py",
            "        if candidate_last_term != my_last_term:\n"
            "            return candidate_last_term > my_last_term\n"
            "        return candidate_last_index >= my_last_index\n",
            "        return True  # injected fault: ignore the log up-to-date check\n",
        ),
        "fault_read_quorum_too_small": (
            "readbarrier.py",
            '            if len(pending["confirmations"]) >= quorum:\n',
            '            if len(pending["confirmations"]) >= 2:  # injected fault: one peer is enough\n',
        ),
    }
    for name, (filename, old, new) in specs.items():
        target = faults / name / "concord"
        copy_concord(STARTER / "concord", target)
        replace_once(target / filename, old, new)
        # The fault copy must parse and differ from the baseline in one file.
        for path in target.glob("*.py"):
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        changed = [
            path.name
            for path in target.glob("*.py")
            if sha256_file(path) != sha256_file(STARTER / "concord" / path.name)
        ]
        assert changed == [filename], (name, changed)
        print(f"fault {name}: patched {filename}")


def main() -> int:
    """Write manifest, baseline copy and fault copies."""
    protected: dict[str, str] = {}
    for rel in PROTECTED:
        path = STARTER / rel
        if not path.is_file():
            raise SystemExit(f"protected starter file missing: {rel}")
        protected[rel] = sha256_file(path)
    manifest = {
        "task": "clawhunt-23262-concord-consensus-optimization",
        "protected": protected,
        "allowed": ["concord/**", "tests/test_optimized.py"],
        "public_api": sorted(PUBLIC_API),
        "notes": (
            "Protected starter files are SHA-256 locked. The solver may modify "
            "concord/**/*.py and add tests/test_optimized.py only."
        ),
    }
    VERIFIER.mkdir(parents=True, exist_ok=True)
    (VERIFIER / "manifest.json").write_text(
        json.dumps(manifest, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    copy_concord(STARTER / "concord", VERIFIER / "baseline" / "concord")
    apply_faults()
    print(f"manifest: {len(protected)} protected files, baseline and faults refreshed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
