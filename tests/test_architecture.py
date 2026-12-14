"""Guards the layering rules: api -> services -> database -> queries (YAML), no SQL in Python, no async code."""

import ast
import re
from pathlib import Path

import pytest

from app.database import QueryLoader

APP = Path(__file__).resolve().parents[1] / "app"

# package -> packages it must never import
FORBIDDEN_IMPORTS = {
    "app.api": {"app.database", "psycopg", "psycopg_pool"},
    "app.services": {"app.api", "psycopg", "psycopg_pool"},
    "app.database": {"app.api", "app.services", "app.schemas"},
    "app.schemas": {"app.api", "app.services", "app.database"},
    "app.core": {"app.api", "app.services", "app.database"},
}

SQL_TEXT = re.compile(
    r"\bselect\b[\s\S]+\bfrom\b|\binsert\s+into\b|\bupdate\s+[\w.]+\s+set\b|\bdelete\s+from\b"
    r"|\bcreate\s+(table|index|function|or\s+replace)\b|\balter\s+table\b|\bdrop\s+(table|index|function)\b"
    r"|\btruncate\s+\w",
    re.IGNORECASE,
)

QUERY_METHODS = {"fetch_one", "fetch_all", "fetch_value", "execute", "_execute_on"}


def _modules() -> list[tuple[str, Path, ast.Module]]:
    found = []
    for path in sorted(APP.rglob("*.py")):
        parts = path.relative_to(APP.parent).with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        found.append((name, path, ast.parse(path.read_text(encoding="utf-8"))))
    return found


def _imports(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


@pytest.mark.parametrize(("module", "path", "tree"), _modules(), ids=lambda v: v if isinstance(v, str) else "")
def test_layer_imports(module: str, path: Path, tree: ast.Module) -> None:
    for package, forbidden in FORBIDDEN_IMPORTS.items():
        if module == package or module.startswith(package + "."):
            bad = {i for i in _imports(tree) for f in forbidden if i == f or i.startswith(f + ".")}
            assert not bad, f"{path.name} ({package}) must not import {sorted(bad)}"


def test_no_sql_in_python() -> None:
    offenders = []
    for _, path, tree in _modules():
        docstrings = {
            id(node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
        }
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
                and SQL_TEXT.search(node.value)
            ):
                offenders.append(f"{path.relative_to(APP.parent)}:{node.lineno}")
    assert not offenders, f"SQL belongs in app/queries/*.yaml, found in {offenders}"


def test_no_static_or_class_methods() -> None:
    """Behaviour lives on instances or in plain module functions, never on the class itself."""
    offenders = []
    for _, path, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for deco in node.decorator_list:
                    target = deco.func if isinstance(deco, ast.Call) else deco
                    name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
                    if name in {"staticmethod", "classmethod"}:
                        offenders.append(f"{path.relative_to(APP.parent)}:{node.lineno} {node.name}")
            elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"staticmethod", "classmethod"}:
                offenders.append(f"{path.relative_to(APP.parent)}:{node.lineno}")
    assert not offenders, f"static / class methods are not allowed: {offenders}"


def test_no_module_level_functions() -> None:
    """OOP only: behaviour lives in classes and uses self; modules hold classes, constants and instances."""
    offenders = [
        f"{path.relative_to(APP.parent)}:{node.lineno} {node.name}"
        for _, path, tree in _modules()
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    assert not offenders, f"move these functions into a class: {offenders}"


# FastAPI requires the startup / shutdown hook to be async; nothing else may be.
ALLOWED_ASYNC = {("app/main.py", "lifespan")}


def test_no_async_code() -> None:
    """Endpoints, services and repositories are plain `def`. The database driver is sync, so an
    `async def` endpoint would block the event loop for every other request while it waits."""
    offenders = [
        f"{path.relative_to(APP.parent).as_posix()}:{node.lineno} {node.name}"
        for _, path, tree in _modules()
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef)
        and (path.relative_to(APP.parent).as_posix(), node.name) not in ALLOWED_ASYNC
    ]
    assert not offenders, f"use plain def instead of async def: {offenders}"


def test_queries_package_holds_only_yaml() -> None:
    files = {p.name for p in (APP / "queries").iterdir() if p.is_file()}
    assert files - {"__init__.py"}, "no query files found"
    assert all(f == "__init__.py" or f.endswith((".yaml", ".yml")) for f in files), files


def test_every_query_used_exists_and_every_query_is_used() -> None:
    used: dict[str, str] = {}
    for _, path, tree in _modules():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in QUERY_METHODS
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                used[node.args[0].value] = f"{path.name}:{node.lineno}"
    defined = set(QueryLoader().load().names())
    missing = {name: where for name, where in used.items() if name not in defined}
    assert not missing, f"queries used but not defined in YAML: {missing}"
    unused = defined - set(used)
    assert not unused, f"queries defined in YAML but never used: {sorted(unused)}"
