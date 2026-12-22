#!/usr/bin/env python
"""Hidden verifier for the CONCORD consensus-library optimisation task.

Usage::

    python run_verifier.py --submission /app --out /logs/verifier/rubric.json \
        --reward-dir /logs/verifier

It checks, in order:

1. scope            protected files, allowed paths, forbidden imports/calls
2. correctness      public tests + hidden hand-written scenarios + hidden
                    random scenarios + performance/scaling output integrity
3. performance      hidden replication workload (speedup, absolute time,
                    scaling ratio) with the unmodified starter as oracle
4. quality/style    AST-based code-quality and convention checks
5. test quality     tests/test_optimized.py exists, passes, has enough tests
                    and assertions, and catches injected semantic faults

The script always writes a result JSON and (optionally) a numeric reward to
``reward.txt``; it exits 0 when verification completed, regardless of verdict.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

VERIFIER_DIR = Path(__file__).resolve().parent
if str(VERIFIER_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFIER_DIR))

import hidden_cases  # noqa: E402
import hidden_spec  # noqa: E402
import quality_check  # noqa: E402
import scope_check  # noqa: E402
import style_check  # noqa: E402

RUNNER = VERIFIER_DIR / "scenario_runner.py"
BASELINE_DIR = VERIFIER_DIR / "baseline"
FAULTS_DIR = VERIFIER_DIR / "faults"
DEFAULT_MANIFEST = VERIFIER_DIR / "manifest.json"


# ---------------------------------------------------------------------------
# process helpers
# ---------------------------------------------------------------------------


def _hidden_kwargs() -> dict[str, Any]:
    """Return Windows kwargs that keep child console windows hidden."""
    if os.name != "nt":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    return {"creationflags": 0x00000200 | 0x08000000, "startupinfo": startup}


def _env() -> dict[str, str]:
    """Return a clean UTF-8 environment for child processes."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("PYTHONPATH", None)
    return env


def run_process(
    command: list[str], cwd: Path | None = None, timeout: int = 600
) -> dict[str, Any]:
    """Run a child process hidden, capturing its output and wall time."""
    start = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_env(),
            **_hidden_kwargs(),
        )
        return {
            "returncode": completed.returncode,
            "output": (completed.stdout or "") + (completed.stderr or ""),
            "wall": time.perf_counter() - start,
            "timeout": False,
        }
    except subprocess.TimeoutExpired as exc:
        output = ""
        if exc.stdout:
            output += exc.stdout if isinstance(exc.stdout, str) else exc.stdout.decode("utf-8", "replace")
        if exc.stderr:
            output += exc.stderr if isinstance(exc.stderr, str) else exc.stderr.decode("utf-8", "replace")
        return {
            "returncode": -1,
            "output": output,
            "wall": time.perf_counter() - start,
            "timeout": True,
        }


def canonical(value: Any) -> str:
    """Return the canonical JSON text used for comparisons."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def diff_keys(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    """Return top-level keys that differ between two summary dicts."""
    keys = sorted(set(left) | set(right))
    return [key for key in keys if canonical(left.get(key)) != canonical(right.get(key))]


# ---------------------------------------------------------------------------
# scope, public tests, hidden cases
# ---------------------------------------------------------------------------


def check_public_tests(submission: Path) -> dict[str, Any]:
    """Run the protected public test file inside the submission workspace."""
    result = run_process(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            "tests/test_public.py",
        ],
        cwd=submission,
        timeout=420,
    )
    output = result["output"]
    passed = 0
    for line in output.splitlines():
        for token in line.replace("=", " ").split():
            if token.isdigit() and ("passed" in line):
                passed = max(passed, int(token))
                break
    ok = result["returncode"] == 0 and " failed" not in output
    return {
        "ok": ok,
        "returncode": result["returncode"],
        "passed": passed,
        "seconds": round(result["wall"], 3),
        "tail": output.strip().splitlines()[-8:],
    }


def run_runner(
    package_parent: Path,
    mode: str,
    out_path: Path,
    timeout: int = 600,
    seed: int = 0,
    size: int = 0,
) -> dict[str, Any]:
    """Run ``scenario_runner.py`` in a subprocess and load its JSON result."""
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
    result = run_process(command, cwd=Path(tempfile.gettempdir()), timeout=timeout)
    payload: dict[str, Any] = {"error": None, "wall": result["wall"], "returncode": result["returncode"]}
    if result["timeout"]:
        payload["error"] = f"timeout after {timeout}s"
    elif result["returncode"] != 0:
        payload["error"] = f"runner exit {result['returncode']}: {result['output'][-600:]}"
    elif out_path.is_file():
        try:
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception as exc:  # pragma: no cover - defensive
            payload["error"] = f"bad runner output: {exc}"
        else:
            payload.update(loaded)
    else:
        payload["error"] = "runner produced no output file"
    return payload


def compare_hidden_cases(
    oracle: dict[str, Any], candidate: dict[str, Any], case_names: list[str]
) -> dict[str, Any]:
    """Compare candidate hidden-case results with the oracle."""
    oracle_results = oracle.get("results") or {}
    candidate_results = candidate.get("results") or {}
    failures: list[dict[str, Any]] = []
    passed = 0
    coverage: dict[str, Any] = {
        "cases": len(case_names),
        "installs": 0,
        "snapshots": 0,
        "reads_ok": 0,
        "reads_not_leader": 0,
        "reads_not_ready": 0,
        "reads_timeout": 0,
        "partitions": 0,
        "heals": 0,
        "verified_nodes": 0,
    }
    for name in case_names:
        expected = oracle_results.get(name)
        got = candidate_results.get(name)
        if expected is None or expected.get("error"):
            failures.append({"case": name, "reason": "oracle failed", "detail": str(expected and expected.get("error"))[:300]})
            continue
        if got is None:
            failures.append({"case": name, "reason": "case missing"})
            continue
        if got.get("error"):
            failures.append({"case": name, "reason": "runner error", "detail": str(got["error"])[:300]})
            continue
        problems: list[str] = []
        if canonical(expected["summary"]) != canonical(got["summary"]):
            keys = diff_keys(expected["summary"], got["summary"])
            problems.append(f"summary differs: {keys}")
            for key in keys[:3]:
                left = expected["summary"].get(key)
                right = got["summary"].get(key)
                if key in ("trace_digest", "ticks", "trace_events", "messages_sent", "messages_dropped"):
                    problems.append(f"{key}: oracle={left} candidate={right}")
        checks = got.get("checks") or {}
        if not checks.get("ok"):
            failed = [k for k, v in (checks.get("problems") or {}).items() if v]
            problems.append(f"independent checks failed: {failed}")
        if problems:
            failures.append({"case": name, "reason": "; ".join(problems)[:600]})
            continue
        passed += 1
        stats = checks.get("coverage") or {}
        for key in (
            "installs",
            "snapshots",
            "reads_ok",
            "reads_not_leader",
            "reads_not_ready",
            "reads_timeout",
            "partitions",
            "heals",
        ):
            coverage[key] = coverage.get(key, 0) + int(stats.get(key, 0))
    return {
        "ok": not failures and passed == len(case_names),
        "passed": passed,
        "total": len(case_names),
        "failures": failures,
        "coverage": coverage,
    }


# ---------------------------------------------------------------------------
# performance
# ---------------------------------------------------------------------------


def timed_runs(
    package_parent: Path, seed: int, size: int, runs: int, tmp: Path, label: str
) -> dict[str, Any]:
    """Run the timing scenario ``runs`` times in fresh subprocesses."""
    samples: list[dict[str, Any]] = []
    for index in range(runs):
        out_path = tmp / f"{label}-{size}-{index}.json"
        payload = run_runner(
            package_parent, "timing", out_path, timeout=300, seed=seed, size=size
        )
        samples.append(payload)
    valid = [item for item in samples if item.get("error") is None and item.get("elapsed")]
    if not valid:
        return {
            "ok": False,
            "error": samples[0].get("error") if samples else "no samples",
            "samples": [{"error": item.get("error"), "wall": round(item.get("wall", 0), 3)} for item in samples],
            "elapsed": None,
            "summary": None,
        }
    elapsed = [float(item["elapsed"]) for item in valid]
    return {
        "ok": True,
        "error": None,
        "elapsed": statistics.median(elapsed),
        "elapsed_samples": [round(value, 4) for value in elapsed],
        "wall_samples": [round(float(item["wall"]), 4) for item in samples],
        "summary": valid[0]["summary"],
        "samples": len(valid),
    }


def check_performance(
    submission: Path, baseline: Path, tmp: Path, run_perf: bool = True
) -> dict[str, Any]:
    """Measure speedup/absolute time/scaling and compare workload outputs."""
    if not run_perf:
        return {"ok": True, "skipped": True, "blocking": False, "score": 0.0, "reason": "skipped"}
    seed = hidden_spec.TIMING_SEED
    size = hidden_spec.TIMING_SIZE
    small = hidden_spec.SCALING_SMALL
    baseline_large = timed_runs(baseline, seed, size, hidden_spec.TIMING_RUNS, tmp, "oracle-large")
    baseline_small = timed_runs(baseline, hidden_spec.SCALING_SEED, small, 1, tmp, "oracle-small")
    candidate_large = timed_runs(
        submission, seed, size, hidden_spec.CANDIDATE_RUNS, tmp, "candidate-large"
    )
    candidate_small = timed_runs(
        submission,
        hidden_spec.SCALING_SEED,
        small,
        hidden_spec.CANDIDATE_RUNS,
        tmp,
        "candidate-small",
    )
    errors = []
    for label, item in (
        ("oracle-large", baseline_large),
        ("oracle-small", baseline_small),
        ("candidate-large", candidate_large),
        ("candidate-small", candidate_small),
    ):
        if not item.get("ok"):
            errors.append(f"{label}: {item.get('error')}")
    result: dict[str, Any] = {
        "ok": False,
        "errors": errors,
        "seed": seed,
        "size": size,
        "small_size": small,
        "oracle_large_median_s": round(baseline_large["elapsed"], 4) if baseline_large.get("elapsed") else None,
        "oracle_large_samples_s": baseline_large.get("elapsed_samples"),
        "candidate_large_median_s": round(candidate_large["elapsed"], 4) if candidate_large.get("elapsed") else None,
        "candidate_large_samples_s": candidate_large.get("elapsed_samples"),
        "candidate_small_median_s": round(candidate_small["elapsed"], 4) if candidate_small.get("elapsed") else None,
        "candidate_small_samples_s": candidate_small.get("elapsed_samples"),
    }
    if errors:
        result["score"] = 0.0
        result["blocking"] = False
        return result
    speedup = baseline_large["elapsed"] / candidate_large["elapsed"]
    scaling = candidate_large["elapsed"] / candidate_small["elapsed"]
    outputs_ok = (
        canonical(baseline_large["summary"]) == canonical(candidate_large["summary"])
        and canonical(baseline_small["summary"]) == canonical(candidate_small["summary"])
    )
    output_detail = []
    if not outputs_ok:
        if canonical(baseline_large["summary"]) != canonical(candidate_large["summary"]):
            output_detail.append(
                f"large summary differs: {diff_keys(baseline_large['summary'], candidate_large['summary'])}"
            )
        if canonical(baseline_small["summary"]) != canonical(candidate_small["summary"]):
            output_detail.append(
                f"small summary differs: {diff_keys(baseline_small['summary'], candidate_small['summary'])}"
            )
    blocking = (
        speedup >= hidden_spec.MIN_SPEEDUP
        and candidate_large["elapsed"] <= hidden_spec.MAX_MEDIAN_SECONDS
        and scaling <= hidden_spec.MAX_SCALING_RATIO
        and outputs_ok
    )
    score = 0.0
    tiers: list[str] = []
    if blocking:
        score = float(hidden_spec.PERF_BASE)
        tiers.append(f"base(22): >= {hidden_spec.MIN_SPEEDUP:g}x, <= {hidden_spec.MAX_MEDIAN_SECONDS:g}s, <= {hidden_spec.MAX_SCALING_RATIO:g}x")
        if speedup >= hidden_spec.SPEEDUP_TIER_10:
            score += hidden_spec.PERF_TIER_10
            tiers.append(f"speedup>={hidden_spec.SPEEDUP_TIER_10:g}x (+{hidden_spec.PERF_TIER_10})")
        if speedup >= hidden_spec.SPEEDUP_TIER_12:
            score += hidden_spec.PERF_TIER_12
            tiers.append(f"speedup>={hidden_spec.SPEEDUP_TIER_12:g}x (+{hidden_spec.PERF_TIER_12})")
        if scaling <= hidden_spec.SCALING_TIER:
            score += hidden_spec.PERF_SCALING
            tiers.append(f"scaling<= {hidden_spec.SCALING_TIER:g}x (+{hidden_spec.PERF_SCALING})")
    result.update(
        {
            "ok": True,
            "speedup": round(speedup, 3),
            "scaling_ratio": round(scaling, 3),
            "outputs_ok": outputs_ok,
            "output_detail": output_detail,
            "blocking": blocking,
            "score": round(score, 2),
            "tiers": tiers,
        }
    )
    return result


# ---------------------------------------------------------------------------
# test quality
# ---------------------------------------------------------------------------


def count_tests(path: Path) -> dict[str, int]:
    """Count ``test_*`` functions and ``assert`` statements in a test module."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return {"functions": 0, "asserts": 0}
    functions = 0
    asserts = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            functions += 1
        if isinstance(node, ast.Assert):
            asserts += 1
    return {"functions": functions, "asserts": asserts}


def run_pytest_file(workspace: Path, timeout: int = 240) -> dict[str, Any]:
    """Run only ``tests/test_optimized.py`` inside a workspace."""
    result = run_process(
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
        timeout=timeout,
    )
    output = result["output"]
    return {
        "ok": result["returncode"] == 0,
        "returncode": result["returncode"],
        "timeout": result["timeout"],
        "seconds": round(result["wall"], 3),
        "tail": output.strip().splitlines()[-6:],
    }


def check_test_quality(
    submission: Path, tmp: Path, run_faults: bool = True
) -> dict[str, Any]:
    """Run the candidate regression tests and the injected-fault copies."""
    test_file = submission / "tests" / "test_optimized.py"
    result: dict[str, Any] = {
        "ok": False,
        "file_present": test_file.is_file(),
        "functions": 0,
        "asserts": 0,
        "candidate_passes": False,
        "faults": {},
        "faults_caught": 0,
        "score": 0.0,
        "blocking": False,
    }
    if not test_file.is_file():
        return result
    counts = count_tests(test_file)
    result.update(counts)
    candidate_run = run_pytest_file(submission)
    result["candidate_passes"] = candidate_run["ok"]
    result["candidate_tail"] = candidate_run["tail"]
    caught = 0
    if run_faults:
        for name in hidden_spec.FAULT_NAMES:
            fault_dir = FAULTS_DIR / name
            if not (fault_dir / "concord").is_dir():
                result["faults"][name] = {"caught": False, "reason": "fault copy missing"}
                continue
            workspace = tmp / f"fault-{name}"
            if workspace.exists():
                shutil.rmtree(workspace)
            shutil.copytree(
                submission,
                workspace,
                ignore=shutil.ignore_patterns(
                    "__pycache__", ".pytest_cache", ".ruff_cache", ".git", "*.pyc"
                ),
            )
            shutil.rmtree(workspace / "concord")
            shutil.copytree(fault_dir / "concord", workspace / "concord")
            run = run_pytest_file(workspace, timeout=240)
            caught_here = not run["ok"]
            result["faults"][name] = {
                "caught": caught_here,
                "seconds": run["seconds"],
                "tail": run["tail"][-2:],
            }
            if caught_here:
                caught += 1
            shutil.rmtree(workspace, ignore_errors=True)
    result["faults_caught"] = caught
    enough_tests = counts["functions"] >= hidden_spec.MIN_TEST_FUNCTIONS
    enough_asserts = counts["asserts"] >= hidden_spec.MIN_TEST_ASSERTS
    caught_ok = caught >= hidden_spec.MIN_FAULTS_CAUGHT if run_faults else True
    score = 0.0
    if result["candidate_passes"]:
        score += 4.0
    if enough_tests and enough_asserts:
        score += 2.0
    if run_faults:
        if caught >= 2:
            score += 4.0
        elif caught == 1:
            score += 2.0
    else:
        score += 4.0
    result["score"] = round(score, 2)
    result["blocking"] = bool(
        result["candidate_passes"] and enough_tests and enough_asserts and caught_ok
    )
    result["ok"] = result["blocking"]
    return result


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    """Run the whole verification and write rubric.json + reward.txt."""
    parser = argparse.ArgumentParser(description="CONCORD hidden verifier")
    parser.add_argument("--submission", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--reward-dir", default="")
    parser.add_argument("--baseline", default=str(BASELINE_DIR))
    parser.add_argument("--no-perf", action="store_true", help="skip hidden timing (dev only)")
    parser.add_argument("--no-faults", action="store_true", help="skip fault copies (dev only)")
    args = parser.parse_args()

    submission = Path(args.submission).resolve()
    baseline = Path(args.baseline).resolve()
    out_path = Path(args.out) if args.out else None
    reward_dir = Path(args.reward_dir) if args.reward_dir else None
    manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
    started = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="concord-verifier-") as tmp_name:
        tmp = Path(tmp_name)
        # 1. scope
        if not submission.is_dir():
            raise SystemExit(f"submission not found: {submission}")
        scope = scope_check.check_scope(submission, manifest)
        # 2. public tests
        public = check_public_tests(submission)
        # 3. hidden correctness (oracle vs candidate)
        case_names = [case["name"] for case in hidden_cases.all_cases()]
        oracle = run_runner(baseline, "cases", tmp / "oracle-cases.json", timeout=900)
        candidate_cases = run_runner(submission, "cases", tmp / "candidate-cases.json", timeout=900)
        hidden = compare_hidden_cases(oracle, candidate_cases, case_names)
        hidden["oracle_error"] = oracle.get("error")
        hidden["candidate_error"] = candidate_cases.get("error")
        # 4. performance
        perf = check_performance(submission, baseline, tmp, run_perf=not args.no_perf)
        # 5. code quality / style / test quality
        quality = quality_check.check_quality(submission)
        style = style_check.check_style(submission)
        tests = check_test_quality(submission, tmp, run_faults=not args.no_faults)

    outputs_ok = bool(perf.get("outputs_ok", False)) if not perf.get("skipped") else True
    correctness_ok = bool(public["ok"] and hidden["ok"] and outputs_ok)
    bc1 = correctness_ok
    bc2 = bool(perf.get("blocking", False))
    bc3 = bool(tests.get("blocking", False))
    bc4 = bool(scope["ok"])

    correctness_score = float(hidden_spec.POINTS["correctness"]) if correctness_ok else 0.0
    performance_score = float(perf.get("score", 0.0))
    code_quality_score = float(quality["score"])
    test_quality_score = float(tests["score"])
    scope_score = float(hidden_spec.POINTS["scope"]) if scope["ok"] else 0.0
    conventions_score = float(style["score"])
    total = (
        correctness_score
        + performance_score
        + code_quality_score
        + test_quality_score
        + scope_score
        + conventions_score
    )
    total = round(min(100.0, total), 2)
    blocking = {"correctness": bc1, "performance": bc2, "test_quality": bc3, "scope": bc4}
    resolved = all(blocking.values())
    reward = 1 if resolved else 0

    rubric = {
        "task": "clawhunt-23262-concord-consensus-optimization",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "submission": str(submission),
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "blocking": blocking,
        "resolved": resolved,
        "reward": reward,
        "rubric_score": total,
        "scores": {
            "correctness": {"score": correctness_score, "max": hidden_spec.POINTS["correctness"]},
            "performance": {"score": performance_score, "max": hidden_spec.POINTS["performance"]},
            "code_quality": {"score": code_quality_score, "max": hidden_spec.POINTS["code_quality"]},
            "test_quality": {"score": test_quality_score, "max": hidden_spec.POINTS["test_quality"]},
            "scope": {"score": scope_score, "max": hidden_spec.POINTS["scope"]},
            "conventions": {"score": conventions_score, "max": hidden_spec.POINTS["conventions"]},
        },
        "scope": scope,
        "public_tests": public,
        "hidden": hidden,
        "performance": perf,
        "quality": quality,
        "style": style,
        "test_quality": tests,
    }
    text = json.dumps(rubric, indent=1, ensure_ascii=False, sort_keys=True)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    if reward_dir is not None:
        reward_dir.mkdir(parents=True, exist_ok=True)
        (reward_dir / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
        if out_path is None:
            (reward_dir / "rubric.json").write_text(text + "\n", encoding="utf-8")

    def status(value: bool) -> str:
        return "PASS" if value else "FAIL"

    print(f"scope: {status(bc4)} (protected={len(manifest['protected'])}, extra={len(scope['extra_files'])}, imports={len(scope['import_problems'])})")
    print(f"public tests: {status(public['ok'])} ({public['passed']} passed, {public['seconds']}s)")
    print(f"hidden cases: {status(hidden['ok'])} ({hidden['passed']}/{hidden['total']}, installs={hidden['coverage']['installs']}, snapshots={hidden['coverage']['snapshots']})")
    if perf.get("skipped"):
        print("performance: SKIP")
    else:
        print(
            "performance: {status} (speedup={speedup}x median={median}s scaling={scaling}x outputs_ok={outputs})".format(
                status=status(bc2),
                speedup=perf.get("speedup"),
                median=perf.get("candidate_large_median_s"),
                scaling=perf.get("scaling_ratio"),
                outputs=perf.get("outputs_ok"),
            )
        )
    print(f"code quality: {code_quality_score:.1f}/10 | conventions: {conventions_score:.1f}/5")
    print(
        f"test quality: {status(bc3)} ({tests['functions']} tests, {tests['asserts']} asserts, "
        f"faults {tests['faults_caught']}/{len(hidden_spec.FAULT_NAMES)})"
    )
    print(f"TOTAL: {total:.2f}/100 | resolved={resolved} | reward={reward}")
    for failure in hidden.get("failures", [])[:6]:
        print(f"  hidden fail: {failure.get('case')}: {failure.get('reason')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
