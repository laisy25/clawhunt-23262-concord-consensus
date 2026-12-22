"""Shared helpers for the CONCORD local evidence scripts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "harbor" / "environment" / "workspace"
SOLUTION = ROOT / "harbor" / "solution"
VERIFIER_DIR = ROOT / "harbor" / "tests" / "verifier"
RUNNER = VERIFIER_DIR / "scenario_runner.py"
BASELINE = VERIFIER_DIR / "baseline"
FAULTS = VERIFIER_DIR / "faults"
EVIDENCE = ROOT / "evidence"


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value: Any) -> str:
    """Return canonical JSON text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def hidden_kwargs() -> dict[str, Any]:
    """Return Windows kwargs that keep child console windows hidden."""
    if os.name != "nt":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    return {"creationflags": 0x00000200 | 0x08000000, "startupinfo": startup}


def run_command(
    command: list[str], cwd: Path | None = None, timeout: int = 900
) -> dict[str, Any]:
    """Run a command hidden and return returncode/output."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
        **hidden_kwargs(),
    )
    return {
        "returncode": completed.returncode,
        "output": (completed.stdout or "") + (completed.stderr or ""),
    }


def make_ref_workspace(target: Path | None = None) -> Path:
    """Create a temporary workspace = starter + reference solution."""
    if target is None:
        target = Path(tempfile.mkdtemp(prefix="concord-ref-"))
    elif target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        STARTER,
        target,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", "*.pyc"),
    )
    shutil.copytree(SOLUTION / "concord", target / "concord", dirs_exist_ok=True)
    shutil.copy2(SOLUTION / "tests" / "test_optimized.py", target / "tests" / "test_optimized.py")
    return target


def make_base_workspace(target: Path | None = None) -> Path:
    """Create a temporary workspace = unmodified starter."""
    if target is None:
        target = Path(tempfile.mkdtemp(prefix="concord-base-"))
    elif target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        STARTER,
        target,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", "*.pyc"),
    )
    return target


def run_runner(package_parent: Path, mode: str, out_path: Path, seed: int = 0, size: int = 0) -> dict[str, Any]:
    """Run the hidden scenario runner and return its JSON payload."""
    command = [
        sys.executable,
        str(RUNNER),
        "--package-parent",
        str(package_parent),
        "--mode",
        mode,
        "--out",
        str(out_path),
    ]
    if mode == "timing":
        command += ["--seed", str(seed), "--size", str(size)]
    result = run_command(command, cwd=Path(tempfile.gettempdir()), timeout=900)
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    payload["returncode"] = result["returncode"]
    payload["output"] = result["output"]
    return payload
