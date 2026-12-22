"""Package-level acceptance tests for the CONCORD task deliverable (repo root).

These tests check the *deliverable* (four parts, Harbor layout, executable
rubric/blocking criteria, strong-model trial, calibration, sources & licenses,
evidence and checksums) rather than the consensus library itself.  Library
tests live in ``harbor/environment/workspace/tests/test_public.py`` (public)
and ``harbor/solution/tests/test_optimized.py`` (reference regression tests).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARBOR = ROOT / "harbor"
STARTER = HARBOR / "environment" / "workspace"
SOLUTION = HARBOR / "solution"
VERIFIER = HARBOR / "tests" / "verifier"
EVIDENCE = ROOT / "evidence"

sys.path.insert(0, str(VERIFIER))
import hidden_cases  # noqa: E402
import hidden_spec  # noqa: E402


def _read(path: Path) -> str:
    """Read UTF-8 text with LF normalisation."""
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _sha256(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(command: list[str], cwd: Path, timeout: int = 420) -> tuple[int, str]:
    """Run a hidden child process and return (returncode, output)."""
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        kwargs = {"creationflags": 0x00000200 | 0x08000000, "startupinfo": startup}
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
        **kwargs,
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def _make_ref_workspace(tmp: Path) -> Path:
    """Build starter + reference solution in a temporary workspace."""
    workspace = tmp / "ref"
    shutil.copytree(
        STARTER,
        workspace,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", "*.pyc"),
    )
    for path in (SOLUTION / "concord").glob("*.py"):
        shutil.copy2(path, workspace / "concord" / path.name)
    shutil.copy2(SOLUTION / "tests" / "test_optimized.py", workspace / "tests" / "test_optimized.py")
    return workspace


def test_four_parts_present() -> None:
    """Acceptance 1: task, environment, reference solution, rubric and blocking criteria."""
    required = [
        ROOT / "TASK.md",
        ROOT / "RUBRIC.md",
        ROOT / "BLOCKING_CRITERIA.md",
        ROOT / "MODEL_TRIAL.md",
        ROOT / "SOURCES_AND_LICENSES.md",
        ROOT / "LICENSE",
        ROOT / "LICENSE-DOCS.md",
        ROOT / "README.md",
        ROOT / "identify.py",
        ROOT / "tests" / "test_package.py",
        HARBOR / "instruction.md",
        HARBOR / "task.toml",
        HARBOR / "environment" / "Dockerfile",
        STARTER / "concord" / "__init__.py",
        STARTER / "concord" / "model.py",
        STARTER / "concord" / "messages.py",
        STARTER / "concord" / "trace.py",
        STARTER / "concord" / "log.py",
        STARTER / "concord" / "readbarrier.py",
        STARTER / "concord" / "replica.py",
        STARTER / "concord" / "cluster.py",
        STARTER / "bench" / "workload.py",
        STARTER / "bench" / "bench.py",
        STARTER / "tests" / "test_public.py",
        STARTER / "docs" / "SPEC.md",
        STARTER / "README.md",
        STARTER / "pyproject.toml",
        SOLUTION / "solve.sh",
        SOLUTION / "concord" / "log.py",
        SOLUTION / "concord" / "replica.py",
        SOLUTION / "tests" / "test_optimized.py",
        HARBOR / "tests" / "test.sh",
        VERIFIER / "run_verifier.py",
        VERIFIER / "scenario_runner.py",
        VERIFIER / "hidden_cases.py",
        VERIFIER / "hidden_spec.py",
        VERIFIER / "scope_check.py",
        VERIFIER / "quality_check.py",
        VERIFIER / "style_check.py",
        VERIFIER / "manifest.json",
        VERIFIER / "baseline" / "concord" / "__init__.py",
        ROOT / "scripts" / "run_local_check.py",
        ROOT / "scripts" / "make_golden_crosscheck.py",
        ROOT / "scripts" / "make_mutants.py",
        ROOT / "scripts" / "make_calibration.py",
        ROOT / "scripts" / "make_manifest.py",
        ROOT / "scripts" / "score_trial.py",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    assert not missing, f"missing deliverable files: {missing}"
    assert _read(ROOT / "TASK.md") == _read(HARBOR / "instruction.md")
    faults = sorted(path.name for path in (VERIFIER / "faults").iterdir() if (path / "concord").is_dir())
    assert faults == sorted(hidden_spec.FAULT_NAMES)
    public_tests = re.findall(r"^def (test_\w+)", _read(STARTER / "tests" / "test_public.py"), re.M)
    assert len(public_tests) == hidden_spec.PUBLIC_TEST_COUNT == 20
    cases = hidden_cases.all_cases()
    assert len(cases) == 18
    assert sum(1 for case in cases if case["name"].startswith("h")) == 12
    assert sum(1 for case in cases if case["name"].startswith("r")) == 6
    assert len({case["name"] for case in cases}) == 18


def test_harbor_task_definition() -> None:
    """Harbor schema 1.4 layout: instruction, task.toml, environment, solution, tests."""
    config = tomllib.loads(_read(HARBOR / "task.toml"))
    assert config["schema_version"] == "1.4"
    assert "/" in config["task"]["name"]
    assert config["environment"]["workdir"] == "/app"
    assert config["environment"]["network_mode"] == "no-network"
    assert config["verifier"]["timeout_sec"] >= 600
    assert config["agent"]["timeout_sec"] >= 1800
    assert config["metadata"]["difficulty"] == "expert"
    assert config["metadata"]["task_id"] == "clawhunt-23262"

    dockerfile = _read(HARBOR / "environment" / "Dockerfile")
    assert "COPY workspace/ /app/" in dockerfile
    assert "pytest==" in dockerfile and "ruff==" in dockerfile
    assert "python:3.12-slim" in dockerfile

    test_sh = _read(HARBOR / "tests" / "test.sh")
    assert "run_verifier.py" in test_sh and "/logs/verifier" in test_sh and "reward.txt" in test_sh

    solve_sh = _read(HARBOR / "solution" / "solve.sh")
    assert "test_optimized.py" in solve_sh and "/app" in solve_sh and "concord" in solve_sh

    instruction = _read(HARBOR / "instruction.md")
    for keyword in ("8×", "1.2 s", "5.0×", "test_optimized.py", "修改范围", "test_public.py", "trace"):
        assert keyword in instruction, f"instruction.md is missing {keyword!r}"
    for keyword in ("9×", "11×", "4.9×"):
        assert keyword in _read(ROOT / "RUBRIC.md") or keyword in instruction


def test_manifest_baseline_and_faults() -> None:
    """BC-4: protected files and oracle/fault copies are exactly what the verifier ships."""
    manifest = json.loads(_read(VERIFIER / "manifest.json"))
    protected = manifest["protected"]
    assert len(protected) == 8
    for rel, digest in protected.items():
        assert _sha256(STARTER / rel) == digest, f"starter {rel} does not match manifest"
    assert manifest["allowed"] == ["concord/**", "tests/test_optimized.py"]
    assert "tests/test_optimized.py" not in protected
    assert not (STARTER / "tests" / "test_optimized.py").exists()
    assert manifest["public_api"] == sorted(manifest["public_api"])

    baseline = VERIFIER / "baseline" / "concord"
    starter_concord = STARTER / "concord"
    starter_names = sorted(path.name for path in starter_concord.glob("*.py"))
    assert sorted(path.name for path in baseline.glob("*.py")) == starter_names
    for name in starter_names:
        assert _sha256(baseline / name) == _sha256(starter_concord / name), f"baseline {name} drifted"

    for fault in hidden_spec.FAULT_NAMES:
        fault_dir = VERIFIER / "faults" / fault / "concord"
        names = sorted(path.name for path in fault_dir.glob("*.py"))
        assert names == starter_names, fault
        changed = [name for name in names if _sha256(fault_dir / name) != _sha256(baseline / name)]
        assert len(changed) == 1, (fault, changed)
        for name in names:
            compile((fault_dir / name).read_text(encoding="utf-8"), str(fault_dir / name), "exec")


def test_reference_runs_and_matches_starter() -> None:
    """Reference solution: 20 public + 13 regression tests, ruff clean, trace identical on failover."""
    with tempfile.TemporaryDirectory(prefix="concord-pkg-") as tmp_name:
        workspace = _make_ref_workspace(Path(tmp_name))
        rc, output = _run(
            [sys.executable, "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "tests"],
            cwd=workspace,
            timeout=300,
        )
        assert rc == 0, output[-1500:]
        assert "33 passed" in output, output[-500:]
        rc, output = _run(
            [sys.executable, "-m", "ruff", "check", "concord", "tests"], cwd=workspace, timeout=120
        )
        assert rc == 0, output[-1000:]
        test_file = workspace / "tests" / "test_optimized.py"
        tree = ast.parse(test_file.read_text(encoding="utf-8"))
        functions = [
            node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
        ]
        asserts = [node for node in ast.walk(tree) if isinstance(node, ast.Assert)]
        assert len(functions) >= hidden_spec.MIN_TEST_FUNCTIONS
        assert len(asserts) >= hidden_spec.MIN_TEST_ASSERTS

        # Trace equality on a small profile (failover covers elections, conflicts, snapshots and reads).
        digests = []
        for label, target in (("starter", STARTER), ("reference", workspace)):
            rc, output = _run(
                [
                    sys.executable,
                    "bench/bench.py",
                    "--profile",
                    "failover",
                    "--seed",
                    "23063",
                    "--repeat",
                    "1",
                ],
                cwd=target,
                timeout=180,
            )
            assert rc == 0, f"{label}: {output[-800:]}"
            result = json.loads(output.strip().splitlines()[-1])
            digests.append((result["trace_digest"], result["trace_events"]))
        assert digests[0] == digests[1], digests


def test_rubric_blocking_and_calibration() -> None:
    """Acceptance 2: executable rubric covers code/test quality, scope and conventions; calibration holds."""
    rubric = _read(ROOT / "RUBRIC.md")
    for dimension in ("正确性", "性能", "代码质量", "测试质量", "修改范围", "代码规范"):
        assert dimension in rubric
    for score in ("35", "10", "5"):
        assert score in rubric
    blocking = _read(ROOT / "BLOCKING_CRITERIA.md")
    for criterion in ("BC-1", "BC-2", "BC-3", "BC-4"):
        assert criterion in blocking
    assert hidden_spec.MIN_SPEEDUP == 8.0
    assert hidden_spec.MAX_MEDIAN_SECONDS == 1.2
    assert hidden_spec.MAX_SCALING_RATIO == 5.0
    assert hidden_spec.MIN_TEST_FUNCTIONS == 4
    assert hidden_spec.MIN_TEST_ASSERTS == 10
    assert hidden_spec.MIN_FAULTS_CAUGHT == 2
    for module in ("scope_check.py", "quality_check.py", "style_check.py", "scenario_runner.py"):
        assert (VERIFIER / module).is_file()

    reference = json.loads(_read(EVIDENCE / "verifier_reference.json"))
    assert reference["rubric_score"] == 100.0
    assert reference["resolved"] is True and reference["reward"] == 1
    assert all(reference["blocking"].values())
    assert reference["hidden"]["passed"] == reference["hidden"]["total"] == 18
    baseline = json.loads(_read(EVIDENCE / "verifier_baseline.json"))
    assert baseline["rubric_score"] == 55.0
    assert baseline["resolved"] is False and baseline["reward"] == 0
    assert baseline["blocking"] == {
        "correctness": True,
        "performance": False,
        "test_quality": False,
        "scope": True,
    }
    scope_variant = json.loads(_read(EVIDENCE / "verifier_scope_violation.json"))
    weak_variant = json.loads(_read(EVIDENCE / "verifier_weak_tests.json"))
    defect_variant = json.loads(_read(EVIDENCE / "verifier_semantic_fault.json"))
    assert scope_variant["rubric_score"] == 95.0 and scope_variant["blocking"]["scope"] is False
    assert weak_variant["rubric_score"] == 94.0 and weak_variant["blocking"]["test_quality"] is False
    assert defect_variant["blocking"]["correctness"] is False
    for variant in (scope_variant, weak_variant, defect_variant):
        assert variant["resolved"] is False and variant["reward"] == 0
    for name in ("scope_violation", "weak_tests", "semantic_fault"):
        assert _read(EVIDENCE / f"reward_{name}" / "reward.txt").strip() == "0"
    assert _read(EVIDENCE / "reward_reference" / "reward.txt").strip() == "1"
    assert _read(EVIDENCE / "reward_baseline" / "reward.txt").strip() == "0"


def test_evidence_files_and_checksums() -> None:
    """Evidence is present, consistent with the numbers in the docs, and checksums verify."""
    tests_txt = _read(EVIDENCE / "tests.txt")
    assert "33 passed" in tests_txt and "20 passed" in tests_txt
    bench_txt = _read(EVIDENCE / "bench.txt")
    assert "speedup" in bench_txt and "trace digests equal (replication): True" in bench_txt
    golden = _read(EVIDENCE / "golden_crosscheck.txt")
    assert "all traces identical" in golden
    assert "hidden cases: 18/18 identical" in golden
    mutants = _read(EVIDENCE / "mutants.txt")
    assert "faults caught: 3/3" in mutants
    assert "3/3 faults caught; starter passes" in mutants
    for name in ("verifier_reference.txt", "verifier_baseline.txt", "identify.txt", "identify_check.txt"):
        assert (EVIDENCE / name).is_file(), name

    # Root checksums.
    sums = _read(ROOT / "SHA256SUMS").strip().splitlines()
    assert len(sums) > 40
    listed = set()
    for line in sums:
        digest, rel = line.split("  ", 1)
        assert _sha256(ROOT / rel) == digest, f"SHA256SUMS mismatch for {rel}"
        listed.add(rel)
    for important in ("TASK.md", "RUBRIC.md", "BLOCKING_CRITERIA.md", "harbor/task.toml", "harbor/tests/verifier/run_verifier.py"):
        assert important in listed
    assert "evidence/tests.txt" not in listed and "SHA256SUMS" not in listed

    # Evidence checksums.
    manifest_lines = _read(EVIDENCE / "MANIFEST.sha256").strip().splitlines()
    assert len(manifest_lines) >= 20
    for line in manifest_lines:
        digest, rel = line.split("  ", 1)
        path = ROOT / rel
        assert path.is_file(), rel
        assert _sha256(path) == digest, f"MANIFEST mismatch for {rel}"
    manifest_names = {line.split("  ", 1)[1] for line in manifest_lines}
    assert "evidence/MANIFEST.sha256" not in manifest_names
    latest_evidence = {
        path.relative_to(ROOT).as_posix()
        for path in EVIDENCE.rglob("*")
        if path.is_file() and path.name != "MANIFEST.sha256"
    }
    assert latest_evidence <= manifest_names, sorted(latest_evidence - manifest_names)


def test_model_trial_artifacts_and_scores() -> None:
    """Acceptance 3: strong-model trial output + score, verbatim report and provenance."""
    trial = EVIDENCE / "model_trial"
    for name in (
        "prompt.md",
        "report.md",
        "trial.diff",
        "submission_manifest.txt",
        "verifier_result.json",
        "verifier_summary.txt",
        "provenance.json",
    ):
        assert (trial / name).is_file(), name
    result = json.loads(_read(trial / "verifier_result.json"))
    assert result["rubric_score"] == 100.0
    assert result["resolved"] is True and result["reward"] == 1
    assert all(result["blocking"].values())
    assert result["hidden"]["passed"] == 18
    performance = result["performance"]
    assert performance["speedup"] >= hidden_spec.MIN_SPEEDUP
    assert performance["candidate_large_median_s"] <= hidden_spec.MAX_MEDIAN_SECONDS
    assert performance["scaling_ratio"] <= hidden_spec.MAX_SCALING_RATIO
    assert performance["outputs_ok"] is True
    test_quality = result["test_quality"]
    assert test_quality["functions"] >= 4 and test_quality["asserts"] >= 10
    assert test_quality["faults_caught"] == 3
    assert test_quality["candidate_passes"] is True
    assert result["scope"]["ok"] is True

    submission = trial / "submission"
    manifest_lines = _read(trial / "submission_manifest.txt").strip().splitlines()
    assert len(manifest_lines) >= 3
    for line in manifest_lines:
        digest, rel = line.split("  ", 1)
        assert _sha256(submission / rel) == digest, rel
    changed = {line.split("  ", 1)[1] for line in manifest_lines}
    assert "tests/test_optimized.py" in changed
    assert any(rel.startswith("concord/") for rel in changed)
    assert "12.72" in _read(trial / "report.md") or "12.7" in _read(trial / "report.md")
    assert _read(trial / "reward_trial" / "reward.txt").strip() == "1"
    provenance = json.loads(_read(trial / "provenance.json"))
    assert "DeepSeek V4.1 Flash" in provenance["model"]
    assert provenance["starter_drift"].startswith("none")
    assert "faults" in _read(trial / "verifier_summary.txt") and "3/3" in _read(trial / "verifier_summary.txt")
    model_trial_doc = _read(ROOT / "MODEL_TRIAL.md")
    assert "100.00/100" in model_trial_doc and "12.72" in model_trial_doc and "3/3" in model_trial_doc


def test_sources_license_and_originality() -> None:
    """Acceptance 4: sources & licenses are explicit, original and free of third-party material."""
    license_text = _read(ROOT / "LICENSE")
    assert "MIT License" in license_text and "Permission is hereby granted" in license_text
    docs_license = _read(ROOT / "LICENSE-DOCS.md")
    assert "CC BY 4.0" in docs_license and "CC0 1.0" in docs_license
    assert "AI model training" in docs_license
    sources = _read(ROOT / "SOURCES_AND_LICENSES.md")
    for keyword in ("原创", "全部合成", "无真实生产数据", "无有效凭证", "无个人隐私", "MIT", "CC BY 4.0", "CC0"):
        assert keyword in sources, keyword
    identify_check = _read(EVIDENCE / "identify_check.txt")
    assert "substantive: 0" in identify_check
    assert "no substantive overlap with sibling deliveries" in identify_check
    identify = _read(EVIDENCE / "identify.txt")
    assert "content_fingerprint_sha256:" in identify
    assert "task: ClawHunt #23262" in identify
    # No obvious secrets or real-world personal data in the delivered text files.
    forbidden = ("AKIA", "BEGIN PRIVATE KEY", "sk-", "password=", "postgres://", "mongodb://")
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith((".git/", "tmp/", "evidence/")) or path.suffix not in (".py", ".md", ".toml", ".txt", ".json", ".sh"):
            continue
        if rel in ("SOURCES_AND_LICENSES.md", "tests/test_package.py"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for marker in forbidden:
            assert marker not in text, f"{marker!r} found in {rel}"


def test_starter_workspace_is_clean() -> None:
    """The starter workspace contains exactly the expected files and no solution/test leak."""
    expected = {
        ".gitignore",
        "README.md",
        "pyproject.toml",
        "docs/SPEC.md",
        "tests/test_public.py",
        "bench/__init__.py",
        "bench/workload.py",
        "bench/bench.py",
        "concord/__init__.py",
        "concord/model.py",
        "concord/messages.py",
        "concord/trace.py",
        "concord/log.py",
        "concord/readbarrier.py",
        "concord/replica.py",
        "concord/cluster.py",
    }
    ignored_parts = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".git"}
    actual = {
        path.relative_to(STARTER).as_posix()
        for path in STARTER.rglob("*")
        if path.is_file() and not any(part in ignored_parts for part in path.relative_to(STARTER).parts)
    }
    assert actual == expected, sorted(actual ^ expected)
    spec = _read(STARTER / "docs" / "SPEC.md")
    for keyword in (
        "trace_digest",
        "ConfirmLeader",
        "InstallSnapshot",
        "not_ready",
        "conflict_index",
        "quorum",
        "8×",
        "≤ 100",
    ):
        assert keyword in spec, keyword
    runtime_imports = set()
    for path in (STARTER / "concord").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                runtime_imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                runtime_imports.add(node.module.split(".")[0])
    assert runtime_imports <= {
        "__future__",
        "concord",
        "dataclasses",
        "hashlib",
        "json",
        "typing",
    }, runtime_imports
