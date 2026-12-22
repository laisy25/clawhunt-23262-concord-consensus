"""Modification-scope, protected-file and forbidden-API checks for CONCORD.

The solver may modify ``concord/**`` (Python modules only) and add
``tests/test_optimized.py``.  Every other starter file is protected by SHA-256.
``concord`` modules may only import pure-computation standard-library modules;
the regression test file may only use the public ``concord`` API plus the
allowed test modules.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Any

ALLOWED_MODULE_IMPORTS = {
    "__future__",
    "abc",
    "bisect",
    "collections",
    "concord",
    "copy",
    "dataclasses",
    "enum",
    "functools",
    "hashlib",
    "heapq",
    "itertools",
    "json",
    "math",
    "operator",
    "typing",
}
TEST_ALLOWED_IMPORTS = {
    "__future__",
    "collections",
    "concord",
    "hashlib",
    "itertools",
    "json",
    "math",
    "pytest",
    "random",
    "statistics",
}
PUBLIC_API = {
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
}
FORBIDDEN_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "breakpoint"}
SUSPICIOUS_ATTRS = {
    "__builtins__",
    "__loader__",
    "__spec__",
    "__subclasses__",
    "__globals__",
    "__code__",
    "__mro__",
    "__bases__",
}
IGNORE_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    "build",
    "dist",
    ".eggs",
    "node_modules",
}
IGNORE_FILE_NAMES = {".coverage", ".DS_Store"}
IGNORE_SUFFIXES = (".pyc", ".pyo")


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ignored(rel_parts: tuple[str, ...]) -> bool:
    """Return True when a path belongs to an ignored build/cache directory."""
    return any(part in IGNORE_DIRS or part.endswith(".egg-info") for part in rel_parts)


def _scan_imports(path: Path, module: bool) -> list[str]:
    """Return import/call violations for one Python file."""
    problems: list[str] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        return [f"{path.name}: syntax error: {exc}"]
    allowed = ALLOWED_MODULE_IMPORTS if module else TEST_ALLOWED_IMPORTS
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in allowed:
                    problems.append(f"{path.name}: import {alias.name}")
                if not module and alias.name.startswith("concord."):
                    problems.append(f"{path.name}: internal import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                if not module:
                    problems.append(f"{path.name}: relative import")
                continue
            module_name = node.module or ""
            top = module_name.split(".")[0]
            if any(alias.name == "*" for alias in node.names):
                problems.append(f"{path.name}: wildcard import")
            if module:
                if top not in allowed:
                    problems.append(f"{path.name}: from {module_name} import ...")
            else:
                if module_name.startswith("concord."):
                    problems.append(f"{path.name}: internal import from {module_name}")
                elif top not in allowed:
                    problems.append(f"{path.name}: import from {module_name}")
                elif module_name == "concord":
                    for alias in node.names:
                        if alias.name not in PUBLIC_API:
                            problems.append(f"{path.name}: non-public import {alias.name}")
        elif isinstance(node, ast.Call):
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name in FORBIDDEN_CALLS:
                problems.append(f"{path.name}:{node.lineno}: forbidden call {name}()")
        elif isinstance(node, ast.Attribute):
            if node.attr in SUSPICIOUS_ATTRS:
                problems.append(f"{path.name}:{node.lineno}: suspicious attribute {node.attr}")
    return problems


def check_scope(submission: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Return the scope verdict for ``submission`` against ``manifest``."""
    protected: dict[str, str] = manifest["protected"]
    missing: list[str] = []
    changed: list[str] = []
    extra: list[str] = []
    import_problems: list[str] = []
    files_checked: list[str] = []

    for path in sorted(submission.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(submission)
        if _ignored(rel_path.parts):
            continue
        if path.name in IGNORE_FILE_NAMES or path.name.endswith(IGNORE_SUFFIXES):
            continue
        rel = rel_path.as_posix()
        if rel.startswith("concord/"):
            if not rel.endswith(".py"):
                extra.append(f"{rel} (only .py modules allowed under concord/)")
                continue
            files_checked.append(rel)
            import_problems.extend(_scan_imports(path, module=True))
            continue
        if rel == "tests/test_optimized.py":
            files_checked.append(rel)
            import_problems.extend(_scan_imports(path, module=False))
            continue
        if rel in protected:
            if sha256_file(path) != protected[rel]:
                changed.append(rel)
            continue
        extra.append(rel)

    for rel in protected:
        if not (submission / rel).is_file():
            missing.append(rel)

    test_file = submission / "tests" / "test_optimized.py"
    result = {
        "ok": not (missing or changed or extra or import_problems),
        "protected_missing": missing,
        "protected_changed": changed,
        "extra_files": extra,
        "import_problems": import_problems,
        "files_checked": files_checked,
        "test_file_present": test_file.is_file(),
    }
    return result
