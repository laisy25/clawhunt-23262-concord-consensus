"""Style-convention checks for the CONCORD implementation and regression tests."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

MAX_LINE = 100
SNAKE = re.compile(r"^_?[a-z][a-z0-9_]*$")
DUNDER = re.compile(r"^__[a-z0-9_]+__$")
PASCAL = re.compile(r"^[A-Z][A-Za-z0-9]*$")
MODULE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def _targets(submission: Path) -> list[Path]:
    """Return the files subject to the style checks."""
    files: list[Path] = []
    root = submission / "concord"
    if root.is_dir():
        files.extend(path for path in sorted(root.rglob("*.py")) if "__pycache__" not in path.parts)
    test_file = submission / "tests" / "test_optimized.py"
    if test_file.is_file():
        files.append(test_file)
    return files


def _import_placement(tree: ast.Module) -> list[str]:
    """Return problems with import placement or wildcard imports."""
    problems: list[str] = []
    seen_code = False
    for statement in tree.body:
        is_docstring = (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        )
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            if seen_code:
                problems.append(f"line {statement.lineno}: import after code")
            for alias in statement.names:
                if alias.name == "*":
                    problems.append(f"line {statement.lineno}: wildcard import")
        elif not is_docstring:
            seen_code = True
    return problems


def _naming(tree: ast.Module, module_name: str) -> list[str]:
    """Return naming-convention problems for a module."""
    problems: list[str] = []
    if module_name != "__init__" and not MODULE_NAME.match(module_name):
        problems.append(f"module name {module_name!r} is not snake_case")
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not (SNAKE.match(node.name) or DUNDER.match(node.name)):
                problems.append(f"function {node.name!r} is not snake_case")
        elif isinstance(node, ast.ClassDef):
            if not PASCAL.match(node.name):
                problems.append(f"class {node.name!r} is not PascalCase")
    return problems


def check_style(submission: Path) -> dict[str, Any]:
    """Return the convention score (0-5) and violations."""
    files = _targets(submission)
    violations: dict[str, list[str]] = {
        "line_format": [],
        "eof_newline": [],
        "module_docstring": [],
        "import_placement": [],
        "naming": [],
    }
    for path in files:
        rel = path.relative_to(submission).as_posix()
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        lines = text.split("\n")
        if raw.startswith(b"\xef\xbb\xbf"):
            violations["line_format"].append(f"{rel}: UTF-8 BOM present")
        if b"\r\n" in raw:
            violations["eof_newline"].append(f"{rel}: CRLF line endings")
        if not raw.endswith(b"\n"):
            violations["eof_newline"].append(f"{rel}: missing final newline")
        for number, line in enumerate(lines, start=1):
            if "\t" in line:
                violations["line_format"].append(f"{rel}:{number}: tab character")
            if line != line.rstrip(" "):
                violations["line_format"].append(f"{rel}:{number}: trailing whitespace")
            if len(line) > MAX_LINE:
                violations["line_format"].append(
                    f"{rel}:{number}: line length {len(line)} > {MAX_LINE}"
                )
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            violations["import_placement"].append(f"{rel}: syntax error: {exc}")
            continue
        if ast.get_docstring(tree) is None:
            violations["module_docstring"].append(f"{rel}: module docstring missing")
        for problem in _import_placement(tree):
            violations["import_placement"].append(f"{rel}: {problem}")
        for problem in _naming(tree, path.stem):
            violations["naming"].append(f"{rel}: {problem}")
    score = 5.0
    for category, problems in violations.items():
        if problems:
            score -= min(1.0, 0.5 * len(problems))
    score = max(0.0, score)
    return {
        "score": score,
        "max_score": 5.0,
        "ok": score >= 5.0,
        "files": [path.relative_to(submission).as_posix() for path in files],
        "violations": {key: value for key, value in violations.items() if value},
    }
