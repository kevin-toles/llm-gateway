"""Every third-party package the service needs at import time is declared in pyproject.toml.

HWC bootstraps a missing venv with ``pip install -e .`` (mcp-gateway config/services.toml), so
anything ``src`` imports at module level, and the uvicorn server the spawn command runs, must be in
``[project].dependencies``. Imports inside functions or guarded by ``except ImportError`` are
optional feature paths and are not checked here.
"""

from __future__ import annotations

import ast
import importlib.metadata as md
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
# The spawn command runs .venv/bin/uvicorn, so the server is a runtime dependency too.
RUNTIME = {"uvicorn"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared() -> set[str]:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"].get("dependencies", [])
    return {_norm(re.split(r"[ <>=~!;\[@(]", d.strip(), maxsplit=1)[0]) for d in deps}


def _module_level_imports(body: list[ast.stmt], guarded: bool = False):
    for node in body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if not guarded:
                yield node
        elif isinstance(node, ast.Try):
            catches = any(
                h.type is not None and "ImportError" in ast.unparse(h.type) for h in node.handlers
            )
            yield from _module_level_imports(node.body, guarded or catches)
            for handler in node.handlers:
                yield from _module_level_imports(handler.body, guarded)
            yield from _module_level_imports(node.orelse + node.finalbody, guarded)
        elif isinstance(node, ast.If):
            if "TYPE_CHECKING" not in ast.unparse(node.test):
                yield from _module_level_imports(node.body + node.orelse, guarded)
        elif isinstance(node, (ast.ClassDef, ast.With)):
            yield from _module_level_imports(node.body, guarded)


def _import_time_packages() -> dict[str, str]:
    """Top-level third-party import name -> first file importing it at module level."""
    found: dict[str, str] = {}
    for path in sorted(SRC.rglob("*.py")):
        if path.name.startswith("test_"):
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:
            # src/providers/llamacpp.py has not parsed since 16bfba5 (literal "\n" in source);
            # tracked separately. Python cannot import it either, so it adds no import-time need.
            continue
        for node in _module_level_imports(tree.body):
            if isinstance(node, ast.ImportFrom):
                if node.level or not node.module:
                    continue
                names = [node.module]
            else:
                names = [alias.name for alias in node.names]
            for name in names:
                top = name.split(".")[0]
                if top in sys.stdlib_module_names or top in {"src", "__future__"}:
                    continue
                found.setdefault(top, str(path.relative_to(ROOT)))
    return found


def test_every_import_time_package_is_declared_in_pyproject():
    declared = _declared()
    dists = md.packages_distributions()
    missing = {}
    for top, where in _import_time_packages().items():
        owners = {_norm(d) for d in dists.get(top, [])}
        if not owners & declared:
            missing[top] = f"{where} (installed as {sorted(owners) or 'nothing'})"
    assert missing == {}


def test_the_server_the_spawn_command_runs_is_declared():
    assert _declared() >= RUNTIME
