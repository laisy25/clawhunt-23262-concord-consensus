"""AST-based code-quality checks for the CONCORD implementation package."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from scope_check import PUBLIC_API

MAX_FUNCTION_LINES = 80
MAX_MODULE_LINES = 800
MAX_NESTING = 4
DEBUG_CALLS = {"print", "breakpoint", "pprint"}
DEBUG_WORDS = ("TODO", "FIXME", "XXX", "HACK")
MUTABLE_LITERALS = (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
CONTROL_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.Match)


def _module_files(submission: Path) -> list[Path]:
    """Return all Python modules under ``submission/concord``."""
    root = submission / "concord"
    if not root.is_dir():
        return []
    files: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        files.append(path)
    return files


def _function_depth(node: ast.AST) -> int:
    """Return the maximum control-flow nesting depth inside a function node."""

    def walk(current: ast.AST, depth: int) -> int:
        best = depth
        for child in ast.iter_child_nodes(current):
            if isinstance(child, CONTROL_NODES):
                best = max(best, walk(child, depth + 1))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            else:
                best = max(best, walk(child, depth))
        return best

    maximum = 0
    for statement in getattr(node, "body", []):
        maximum = max(maximum, walk(statement, 0))
    return maximum


def _annotated(args: ast.arguments) -> bool:
    """Return True when every non-self parameter and the return value is annotated."""
    positional = list(args.posonlyargs) + list(args.args)
    for index, arg in enumerate(positional):
        if index == 0 and arg.arg in ("self", "cls"):
            continue
        if arg.annotation is None:
            return False
    for arg in args.kwonlyargs:
        if arg.annotation is None:
            return False
    return args.vararg is None or args.vararg.annotation is not None


def _public_methods(node: ast.ClassDef) -> list[ast.FunctionDef]:
    """Return the public methods of a class (dunders except ``__init__`` excluded)."""
    methods: list[ast.FunctionDef] = []
    for child in node.body:
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        name = child.name
        if name == "__init__" or not name.startswith("_"):
            methods.append(child)
    return methods


def _check_file(path: Path, rel: str) -> dict[str, Any]:
    """Run all code-quality checks on one module."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    result: dict[str, Any] = {
        "file": rel,
        "module_lines": len(lines),
        "function_length_violations": [],
        "nesting_violations": [],
        "hygiene": [],
        "api_doc_violations": [],
        "swallow_violations": [],
        "max_function_lines": 0,
        "max_nesting": 0,
    }
    if len(lines) > MAX_MODULE_LINES:
        result["hygiene"].append(f"module has {len(lines)} lines (> {MAX_MODULE_LINES})")
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        result["hygiene"].append(f"syntax error: {exc}")
        return result
    if ast.get_docstring(tree) is None:
        result["api_doc_violations"].append("module docstring missing")
    for word in DEBUG_WORDS:
        if word in text:
            result["hygiene"].append(f"debug marker {word} present")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name in DEBUG_CALLS:
                result["hygiene"].append(f"line {node.lineno}: debug call {name}()")
            if name in ("eval", "exec"):
                result["hygiene"].append(f"line {node.lineno}: forbidden call {name}()")
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                result["hygiene"].append(f"line {node.lineno}: bare except")
            body = node.body
            if body and all(
                isinstance(statement, ast.Pass)
                or (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
                for statement in body
            ):
                result["swallow_violations"].append(f"line {node.lineno}: swallowed exception")
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id != "__all__":
                    if isinstance(statement.value, MUTABLE_LITERALS) or (
                        isinstance(statement.value, ast.Call)
                        and not isinstance(statement.value.func, (ast.Name, ast.Attribute))
                    ):
                        result["hygiene"].append(
                            f"line {statement.lineno}: mutable global {target.id}"
                        )
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            if statement.target.id != "__all__" and isinstance(statement.value, MUTABLE_LITERALS):
                result["hygiene"].append(
                    f"line {statement.lineno}: mutable global {statement.target.id}"
                )
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in PUBLIC_API:
            if ast.get_docstring(node) is None:
                result["api_doc_violations"].append(f"{node.name}: class docstring missing")

    def check_function(node: ast.FunctionDef, label: str, public: bool) -> None:
        length = (node.end_lineno or node.lineno) - node.lineno + 1
        result["max_function_lines"] = max(result["max_function_lines"], length)
        if length > MAX_FUNCTION_LINES:
            result["function_length_violations"].append(f"{label}: {length} lines")
        depth = _function_depth(node)
        result["max_nesting"] = max(result["max_nesting"], depth)
        if depth > MAX_NESTING:
            result["nesting_violations"].append(f"{label}: depth {depth}")
        if not public:
            return
        if ast.get_docstring(node) is None:
            result["api_doc_violations"].append(f"{label}: docstring missing")
        if not _annotated(node.args) or node.returns is None:
            result["api_doc_violations"].append(f"{label}: type annotations missing")

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            check_function(node, node.name, node.name in PUBLIC_API)
        elif isinstance(node, ast.ClassDef):
            is_public = node.name in PUBLIC_API
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    public_method = is_public and (
                        child.name == "__init__" or not child.name.startswith("_")
                    )
                    check_function(child, f"{node.name}.{child.name}", public_method)
    return result


def check_quality(submission: Path) -> dict[str, Any]:
    """Return the code-quality score (0-10) and per-file diagnostics."""
    files = _module_files(submission)
    per_file = [_check_file(path, path.relative_to(submission).as_posix()) for path in files]
    function_violations = [
        f"{item['file']}: {problem}" for item in per_file for problem in item["function_length_violations"]
    ]
    module_violations = [
        f"{item['file']}: {item['module_lines']} lines"
        for item in per_file
        if item["module_lines"] > MAX_MODULE_LINES
    ]
    nesting_violations = [
        f"{item['file']}: {problem}" for item in per_file for problem in item["nesting_violations"]
    ]
    hygiene = [f"{item['file']}: {problem}" for item in per_file for problem in item["hygiene"]]
    api_docs = [
        f"{item['file']}: {problem}" for item in per_file for problem in item["api_doc_violations"]
    ]
    swallows = [
        f"{item['file']}: {problem}"
        for item in per_file
        for problem in item["swallow_violations"]
    ]
    score = 10.0
    score -= min(4.0, 2.0 * len(function_violations))
    score -= min(4.0, 2.0 * len(module_violations))
    score -= min(4.0, 2.0 * len(nesting_violations))
    score -= min(5.0, 1.0 * len(hygiene))
    if api_docs:
        score -= 2.0
    if swallows:
        score -= 2.0
    score = max(0.0, score)
    return {
        "score": score,
        "max_score": 10.0,
        "ok": score >= 10.0,
        "files": [item["file"] for item in per_file],
        "function_length_violations": function_violations,
        "module_length_violations": module_violations,
        "nesting_violations": nesting_violations,
        "hygiene_violations": hygiene,
        "api_doc_violations": api_docs,
        "swallow_violations": swallows,
        "max_function_lines": max((item["max_function_lines"] for item in per_file), default=0),
        "max_module_lines": max((item["module_lines"] for item in per_file), default=0),
        "max_nesting": max((item["max_nesting"] for item in per_file), default=0),
    }
