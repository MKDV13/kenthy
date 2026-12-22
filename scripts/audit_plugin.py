"""Deterministic static auditor for Kenthy lone-wolf plugins (Python & UI).

Validates every active plugin directory under ``engine/plugins/<slug>/`` and
``ui/src/plugins/<slug>/`` (ignoring directories starting with ``_`` or ``.``):

- Python manifest matches ``schemas/plugin.schema.json`` and ``id == slug``.
- Zero cross-plugin imports (Python and TypeScript/TSX).
- Zero ``print(...)`` calls in plugin production code.
- Zero bare ``except:`` or silent ``except Exception: pass`` / ``continue``.
- Zero forbidden TCP/HTTP server imports (``socket``, ``http.server``, ``flask``,
  ``fastapi``, ``uvicorn``, ``aiohttp``).
- No mutation of module-level mutable containers, unclosed plot figures, or
  non-atomic plotting file writers.
- Function/method length within ``--max-func-lines`` (default: 250).
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

DEFAULT_MAX_FUNC_LINES = 250
FORBIDDEN_NETWORK_MODULES = (
    "socket",
    "http.server",
    "flask",
    "fastapi",
    "uvicorn",
    "aiohttp",
)
HEAVY_LAZY_MODULES = (
    "numpy",
    "pandas",
    "scipy",
    "matplotlib",
    "xlrd",
)
_CORE_ATOMIC_WRITE_SOURCES = frozenset(
    {"engine.core", "engine.core.export_bundle", "engine.core.plotting"}
)
_CORE_ATOMIC_WRITE_FUNCS = frozenset({"atomic_write_bytes", "save_figure_bytes"})
_ALLOWED_UI_PLUGIN_ROOT_IMPORTS = frozenset(
    {"registry", "registry.ts", "registry.tsx", "registry.js"}
)

_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_FROM_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:type\s+)?[\s\S]*?\bfrom\s*["']([^"']+)["']"""
)
_SIDE_EFFECT_IMPORT_RE = re.compile(r"""^\s*import\s*["']([^"']+)["']""", re.MULTILINE)
_DYNAMIC_IMPORT_RE = re.compile(r"""\b(?:import|require)\s*\(\s*["']([^"']+)["']\s*\)""")
_MUTATING_METHODS = frozenset(
    {"add", "append", "clear", "extend", "insert", "pop", "remove", "reverse", "setdefault", "sort", "update"}
)
_MUTABLE_CONSTRUCTORS = frozenset({"bytearray", "defaultdict", "deque", "dict", "list", "set"})


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _list_active_dirs(parent: Path) -> list[Path]:
    if not parent.is_dir():
        return []
    return sorted(
        (
            entry
            for entry in parent.iterdir()
            if entry.is_dir() and not entry.name.startswith("_") and not entry.name.startswith(".")
        ),
        key=lambda p: p.name,
    )


def _load_manifest_validator(schema_path: Path) -> Draft202012Validator:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _is_forbidden_module_name(module_name: str) -> str | None:
    for forbidden in FORBIDDEN_NETWORK_MODULES:
        if module_name == forbidden or module_name.startswith(f"{forbidden}."):
            return forbidden
    return None


def _is_heavy_module_name(module_name: str) -> str | None:
    for heavy in HEAVY_LAZY_MODULES:
        if module_name == heavy or module_name.startswith(f"{heavy}."):
            return heavy
    return None


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _collect_import_aliases(
    tree: ast.Module,
) -> tuple[set[str], set[str], set[str], set[str], set[str], set[str], set[str], set[str]]:
    json_modules: set[str] = set()
    json_dumps_names: set[str] = set()
    importlib_modules: set[str] = set()
    import_module_names: set[str] = set()
    sys_modules: set[str] = set()
    os_modules: set[str] = set()
    os_write_names: set[str] = set()
    core_writer_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                if alias.name == "json":
                    json_modules.add(local)
                elif alias.name == "importlib":
                    importlib_modules.add(local)
                elif alias.name == "sys":
                    sys_modules.add(local)
                elif alias.name == "os":
                    os_modules.add(local)
                elif alias.name in _CORE_ATOMIC_WRITE_SOURCES and alias.asname:
                    core_writer_modules.add(alias.asname)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            for alias in node.names:
                local = alias.asname or alias.name
                if module == "json" and alias.name == "dumps":
                    json_dumps_names.add(local)
                elif module == "importlib" and alias.name == "import_module":
                    import_module_names.add(local)
                elif module == "os" and alias.name == "write":
                    os_write_names.add(local)
    return (
        json_modules,
        json_dumps_names,
        importlib_modules,
        import_module_names,
        sys_modules,
        os_modules,
        os_write_names,
        core_writer_modules,
    )


def _dynamic_import_target(
    node: ast.Call,
    importlib_modules: set[str],
    import_module_names: set[str],
) -> tuple[bool, str | None, int]:
    """Return ``(is_dynamic_import, literal_module_or_None, leading_dots)``."""
    is_importlib = False
    is_dunder = False
    if isinstance(node.func, ast.Name):
        if node.func.id == "__import__":
            is_dunder = True
        elif node.func.id in import_module_names:
            is_importlib = True
    elif isinstance(node.func, ast.Attribute):
        if (
            node.func.attr == "__import__"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "builtins"
        ):
            is_dunder = True
        elif (
            node.func.attr == "import_module"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in importlib_modules
        ):
            is_importlib = True
    if not (is_importlib or is_dunder):
        return False, None, 0

    name_arg: ast.expr | None = node.args[0] if node.args else None
    if name_arg is None:
        for kw in node.keywords:
            if kw.arg == "name":
                name_arg = kw.value
                break
    if not isinstance(name_arg, ast.Constant) or not isinstance(name_arg.value, str):
        return True, None, 0
    raw = name_arg.value
    leading_dots = len(raw) - len(raw.lstrip("."))
    return True, raw, leading_dots


def _is_stdout_write_call(
    node: ast.Call,
    sys_modules: set[str],
    os_modules: set[str],
    os_write_names: set[str],
) -> str | None:
    if isinstance(node.func, ast.Attribute):
        attr = node.func.attr
        target = node.func.value
        if attr in {"write", "writelines"}:
            if (
                isinstance(target, ast.Attribute)
                and target.attr in {"stdout", "__stdout__"}
                and isinstance(target.value, ast.Name)
                and target.value.id in sys_modules
            ):
                return f"sys.{target.attr}.{attr}()"
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "buffer"
                and isinstance(target.value, ast.Attribute)
                and target.value.attr in {"stdout", "__stdout__"}
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id in sys_modules
            ):
                return f"sys.{target.value.attr}.buffer.{attr}()"
        if attr == "write" and isinstance(target, ast.Name) and target.id in os_modules:
            if node.args and _is_fd_stdout_expr(node.args[0], sys_modules):
                return "os.write(1, ...)"
    elif isinstance(node.func, ast.Name) and node.func.id in os_write_names:
        if node.args and _is_fd_stdout_expr(node.args[0], sys_modules):
            return "os.write(1, ...)"
    return None


def _is_fd_stdout_expr(expr: ast.expr, sys_modules: set[str]) -> bool:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, int) and not isinstance(expr.value, bool):
        return expr.value == 1
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "fileno"
        and isinstance(expr.func.value, ast.Attribute)
        and expr.func.value.attr in {"stdout", "__stdout__"}
        and isinstance(expr.func.value.value, ast.Name)
        and expr.func.value.value.id in sys_modules
    ):
        return True
    return False


def _is_json_dumps_call(
    node: ast.Call,
    json_modules: set[str],
    json_dumps_names: set[str],
) -> bool:
    if isinstance(node.func, ast.Name) and node.func.id in json_dumps_names:
        return True
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "dumps"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in json_modules
    ):
        return True
    return False


def _has_allow_nan_false(node: ast.Call) -> bool:
    for kw in node.keywords:
        if kw.arg == "allow_nan":
            return isinstance(kw.value, ast.Constant) and kw.value.value is False
    return False


def _audit_top_level_heavy_imports(
    statements: list[ast.stmt],
    rel_py: str,
    importlib_modules: set[str],
    import_module_names: set[str],
) -> list[str]:
    violations: list[str] = []
    for stmt in statements:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(stmt, ast.If):
            if _is_type_checking_guard(stmt.test):
                continue
            violations.extend(
                _audit_top_level_heavy_imports(
                    stmt.body, rel_py, importlib_modules, import_module_names
                )
            )
            violations.extend(
                _audit_top_level_heavy_imports(
                    stmt.orelse, rel_py, importlib_modules, import_module_names
                )
            )
            continue
        if isinstance(stmt, ast.ClassDef):
            violations.extend(
                _audit_top_level_heavy_imports(
                    stmt.body, rel_py, importlib_modules, import_module_names
                )
            )
            continue
        if isinstance(stmt, ast.Try):
            for branch in (stmt.body, stmt.orelse, stmt.finalbody):
                violations.extend(
                    _audit_top_level_heavy_imports(
                        branch, rel_py, importlib_modules, import_module_names
                    )
                )
            for handler in stmt.handlers:
                violations.extend(
                    _audit_top_level_heavy_imports(
                        handler.body, rel_py, importlib_modules, import_module_names
                    )
                )
            continue
        if isinstance(stmt, (ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)):
            violations.extend(
                _audit_top_level_heavy_imports(
                    stmt.body, rel_py, importlib_modules, import_module_names
                )
            )
            if hasattr(stmt, "orelse"):
                violations.extend(
                    _audit_top_level_heavy_imports(
                        stmt.orelse, rel_py, importlib_modules, import_module_names
                    )
                )
            continue
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                heavy = _is_heavy_module_name(alias.name)
                if heavy is not None:
                    violations.append(
                        f"{rel_py}:{stmt.lineno}: top-level heavy import '{alias.name}' is forbidden (must be lazy)"
                    )
        elif isinstance(stmt, ast.ImportFrom) and stmt.level == 0:
            module = stmt.module or ""
            heavy = _is_heavy_module_name(module)
            if heavy is not None:
                violations.append(
                    f"{rel_py}:{stmt.lineno}: top-level heavy import from '{module}' is forbidden (must be lazy)"
                )
        else:
            for child in ast.walk(stmt):
                if isinstance(child, ast.Call):
                    is_dyn, target, _ = _dynamic_import_target(
                        child, importlib_modules, import_module_names
                    )
                    if is_dyn and target is not None:
                        heavy = _is_heavy_module_name(target)
                        if heavy is not None:
                            violations.append(
                                f"{rel_py}:{child.lineno}: top-level heavy dynamic import '{target}' is forbidden (must be lazy)"
                            )
    return violations


def _is_write_mode(mode_arg: ast.expr | None) -> bool:
    if isinstance(mode_arg, ast.Constant) and isinstance(mode_arg.value, str):
        mode = mode_arg.value
        return mode.startswith(("w", "a", "x")) or "+" in mode
    return False


def _audit_engine_common_rules(
    tree: ast.Module,
    rel_py: str,
    *,
    slug: str | None = None,
    subdirs_depth: int = 0,
    forbid_non_literal_dynamic: bool = False,
) -> list[str]:
    violations: list[str] = []
    (
        json_modules,
        json_dumps_names,
        importlib_modules,
        import_module_names,
        sys_modules,
        os_modules,
        os_write_names,
        _,
    ) = _collect_import_aliases(tree)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                forbidden = _is_forbidden_module_name(alias.name)
                if forbidden is not None:
                    violations.append(
                        f"{rel_py}:{node.lineno}: forbidden TCP/HTTP module import '{alias.name}'"
                    )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 0:
                forbidden = _is_forbidden_module_name(module)
                if forbidden is not None:
                    violations.append(
                        f"{rel_py}:{node.lineno}: forbidden TCP/HTTP module import from '{module}'"
                    )
                elif module == "http" and any(alias.name == "server" for alias in node.names):
                    violations.append(
                        f"{rel_py}:{node.lineno}: forbidden TCP/HTTP import 'from http import server'"
                    )
        elif isinstance(node, ast.Call):
            if _is_print_call(node):
                violations.append(
                    f"{rel_py}:{node.lineno}: forbidden print() call in plugin code "
                    "(stdout is reserved for JSON-RPC)"
                )
            stdout_hit = _is_stdout_write_call(node, sys_modules, os_modules, os_write_names)
            if stdout_hit is not None:
                violations.append(
                    f"{rel_py}:{node.lineno}: forbidden direct stdout write '{stdout_hit}' "
                    "(stdout is reserved for JSON-RPC)"
                )
            if _is_json_dumps_call(node, json_modules, json_dumps_names) and not _has_allow_nan_false(node):
                violations.append(
                    f"{rel_py}:{node.lineno}: json.dumps() must explicitly pass allow_nan=False"
                )
            is_dyn, target, leading_dots = _dynamic_import_target(
                node, importlib_modules, import_module_names
            )
            if is_dyn:
                if target is None:
                    if forbid_non_literal_dynamic:
                        violations.append(
                            f"{rel_py}:{node.lineno}: non-literal dynamic import is forbidden"
                        )
                else:
                    forbidden = _is_forbidden_module_name(target)
                    if forbidden is not None:
                        violations.append(
                            f"{rel_py}:{node.lineno}: forbidden TCP/HTTP dynamic import '{target}'"
                        )
                    elif slug is not None:
                        if target == "engine.plugins":
                            violations.append(
                                f"{rel_py}:{node.lineno}: cross-plugin dynamic import '{target}' is forbidden"
                            )
                        elif target.startswith("engine.plugins."):
                            parts = target.split(".")
                            if len(parts) >= 3 and parts[2] != slug:
                                violations.append(
                                    f"{rel_py}:{node.lineno}: cross-plugin dynamic import '{target}' "
                                    f"targets sibling plugin '{parts[2]}'"
                                )
                        elif leading_dots > subdirs_depth + 1:
                            violations.append(
                                f"{rel_py}:{node.lineno}: relative dynamic import '{target}' "
                                f"escapes plugin directory '{slug}'"
                            )
    return violations


def _is_broad_exception_expr(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id in {"Exception", "BaseException"}
    if isinstance(expr, ast.Attribute):
        return expr.attr in {"Exception", "BaseException"}
    if isinstance(expr, ast.Tuple):
        return any(_is_broad_exception_expr(elt) for elt in expr.elts)
    return False


def _is_silent_body(body: list[ast.stmt]) -> bool:
    if not body:
        return False
    for stmt in body:
        if isinstance(stmt, (ast.Pass, ast.Continue)):
            continue
        if (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and stmt.value.value is Ellipsis
        ):
            continue
        return False
    return True


def _is_print_call(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Name) and node.func.id == "print":
        return True
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "print"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "builtins"
    ):
        return True
    return False


def _assigned_names(target: ast.expr) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for item in target.elts:
            names.update(_assigned_names(item))
        return names
    return set()


def _root_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        return _root_name(node.value)
    return None


def _is_mutable_value(node: ast.expr | None) -> bool:
    if isinstance(node, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            return node.func.id in _MUTABLE_CONSTRUCTORS
        if isinstance(node.func, ast.Attribute):
            return node.func.attr in _MUTABLE_CONSTRUCTORS
    return False


def _module_mutable_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and _is_mutable_value(statement.value):
            for target in statement.targets:
                names.update(_assigned_names(target))
        elif isinstance(statement, ast.AnnAssign) and _is_mutable_value(statement.value):
            names.update(_assigned_names(statement.target))
    return names


def _audit_mutable_global_state(tree: ast.Module, rel_py: str) -> list[str]:
    mutable_names = _module_mutable_names(tree)
    if not mutable_names:
        return []

    violations: list[str] = []
    reported: set[tuple[int, str]] = set()
    for function in (
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ):
        local_names = {
            node.id
            for node in ast.walk(function)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        }
        global_names = {
            name
            for node in ast.walk(function)
            if isinstance(node, ast.Global)
            for name in node.names
            if name in mutable_names
        }
        for node in ast.walk(function):
            changed_names: set[str] = set()
            if isinstance(node, ast.Global):
                changed_names.update(name for name in node.names if name in mutable_names)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
                if isinstance(node, (ast.Assign, ast.Delete)):
                    targets = node.targets
                else:
                    targets = [node.target]
                for target in targets:
                    root = _root_name(target)
                    if root in global_names or (
                        isinstance(target, (ast.Subscript, ast.Attribute))
                        and root in mutable_names
                        and root not in local_names
                    ):
                        changed_names.add(root)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                root = _root_name(node.func.value)
                if (
                    node.func.attr in _MUTATING_METHODS
                    and root in mutable_names
                    and (root in global_names or root not in local_names)
                ):
                    changed_names.add(root)
            for name in changed_names:
                if name is None or (node.lineno, name) in reported:
                    continue
                reported.add((node.lineno, name))
                violations.append(
                    f"{rel_py}:{node.lineno}: mutation of module-level mutable state '{name}' is forbidden"
                )
    return violations


def _call_attribute(node: ast.AST, attributes: set[str]) -> bool:
    return any(
        isinstance(child, ast.Call)
        and isinstance(child.func, ast.Attribute)
        and child.func.attr in attributes
        for child in ast.walk(node)
    )


def _audit_plotting_hygiene(tree: ast.Module, rel_py: str) -> list[str]:
    violations: list[str] = []
    imported_core_writers: set[str] = set()
    imported_core_writer_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            if (node.module or "") in _CORE_ATOMIC_WRITE_SOURCES:
                for alias in node.names:
                    if alias.name in _CORE_ATOMIC_WRITE_FUNCS:
                        imported_core_writers.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _CORE_ATOMIC_WRITE_SOURCES and alias.asname:
                    imported_core_writer_modules.add(alias.asname)

    uses_core_atomic_writer = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in imported_core_writers:
            uses_core_atomic_writer = True
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in _CORE_ATOMIC_WRITE_FUNCS
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in imported_core_writer_modules
        ):
            uses_core_atomic_writer = True
        elif isinstance(node.func, ast.Attribute) and node.func.attr in {"write_bytes", "write_text"}:
            violations.append(
                f"{rel_py}:{node.lineno}: direct '{node.func.attr}()' is forbidden in plotting modules; "
                "use engine.core.export_bundle.atomic_write_bytes or engine.core.plotting.save_figure_bytes"
            )
        elif isinstance(node.func, ast.Name) and node.func.id == "open":
            mode_arg: ast.expr | None = node.args[1] if len(node.args) >= 2 else None
            if mode_arg is None:
                for kw in node.keywords:
                    if kw.arg == "mode":
                        mode_arg = kw.value
                        break
            if _is_write_mode(mode_arg):
                violations.append(
                    f"{rel_py}:{node.lineno}: direct open() write mode is forbidden in plotting modules; "
                    "use engine.core.export_bundle.atomic_write_bytes or engine.core.plotting.save_figure_bytes"
                )
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "open"
            and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "os")
        ):
            mode_arg = node.args[0] if node.args else None
            if mode_arg is None:
                for kw in node.keywords:
                    if kw.arg == "mode":
                        mode_arg = kw.value
                        break
            if _is_write_mode(mode_arg):
                violations.append(
                    f"{rel_py}:{node.lineno}: direct .open() write mode is forbidden in plotting modules; "
                    "use engine.core.export_bundle.atomic_write_bytes or engine.core.plotting.save_figure_bytes"
                )

    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for function in functions:
        creates_figure = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"figure", "subplots"}
            for node in ast.walk(function)
        )
        if not creates_figure:
            continue
        closes_in_finally = any(
            isinstance(node, ast.Try)
            and bool(node.finalbody)
            and _call_attribute(ast.Module(body=node.finalbody, type_ignores=[]), {"close"})
            for node in ast.walk(function)
        )
        if not closes_in_finally:
            violations.append(
                f"{rel_py}:{function.lineno}: plot function '{function.name}' must close figures in a try/finally"
            )

    atomic_writer = next(
        (
            node
            for node in functions
            if "atomic_write" in node.name
            and any(
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in {"mkstemp", "NamedTemporaryFile"}
                for child in ast.walk(node)
            )
            and any(
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in {"replace", "rename", "link"}
                for child in ast.walk(node)
            )
            and any(
                isinstance(child, ast.Try)
                and child.finalbody
                and _call_attribute(ast.Module(body=child.finalbody, type_ignores=[]), {"unlink", "remove"})
                for child in ast.walk(node)
            )
        ),
        None,
    )
    if not uses_core_atomic_writer and atomic_writer is None:
        violations.append(
            f"{rel_py}:1: plotting module must provide an atomic writer using a temporary file, atomic publish, and finally cleanup"
        )
    return violations


def _audit_manifest(
    plugin_dir: Path,
    root: Path,
    validator: Draft202012Validator | None,
) -> list[str]:
    slug = plugin_dir.name
    manifest_path = plugin_dir / "manifest.json"
    rel_manifest = _rel_posix(manifest_path, root)

    if not manifest_path.is_file():
        return [f"{rel_manifest}:1: missing manifest.json in active plugin '{slug}'"]

    try:
        manifest: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"{rel_manifest}:{exc.lineno}: invalid JSON in manifest.json: {exc.msg}"]

    violations: list[str] = []
    if validator is not None:
        errors = sorted(
            validator.iter_errors(manifest),
            key=lambda e: [str(part) for part in e.path],
        )
        for err in errors:
            location = ".".join(str(part) for part in err.path) or "<root>"
            violations.append(f"{rel_manifest}:1: schema error at '{location}': {err.message}")

    if isinstance(manifest, dict):
        manifest_id = manifest.get("id")
        if manifest_id != slug:
            violations.append(
                f"{rel_manifest}:1: manifest id '{manifest_id}' "
                f"does not match plugin directory '{slug}'"
            )

    return violations


def _check_python_import(node: ast.Import, slug: str, rel_py: str) -> list[str]:
    violations: list[str] = []
    for alias in node.names:
        name = alias.name
        if name == "engine.plugins":
            violations.append(f"{rel_py}:{node.lineno}: cross-plugin import '{name}' is forbidden")
        elif name.startswith("engine.plugins."):
            parts = name.split(".")
            if len(parts) >= 3 and parts[2] != slug:
                violations.append(
                    f"{rel_py}:{node.lineno}: cross-plugin import '{name}' "
                    f"targets sibling plugin '{parts[2]}'"
                )
        forbidden = _is_forbidden_module_name(name)
        if forbidden is not None:
            violations.append(
                f"{rel_py}:{node.lineno}: forbidden TCP/HTTP module import '{name}'"
            )
    return violations


def _check_python_import_from(
    node: ast.ImportFrom,
    slug: str,
    subdirs_depth: int,
    rel_py: str,
) -> list[str]:
    violations: list[str] = []
    module = node.module or ""

    if node.level > 0:
        if node.level > subdirs_depth + 1:
            target = "." * node.level + module
            violations.append(
                f"{rel_py}:{node.lineno}: relative import '{target}' "
                f"escapes plugin directory '{slug}'"
            )
        return violations

    if module == "engine.plugins":
        for alias in node.names:
            if alias.name != slug:
                violations.append(
                    f"{rel_py}:{node.lineno}: cross-plugin import "
                    f"'from engine.plugins import {alias.name}' is forbidden"
                )
    elif module.startswith("engine.plugins."):
        parts = module.split(".")
        if len(parts) >= 3 and parts[2] != slug:
            violations.append(
                f"{rel_py}:{node.lineno}: cross-plugin import from '{module}' "
                f"targets sibling plugin '{parts[2]}'"
            )

    forbidden = _is_forbidden_module_name(module)
    if forbidden is not None:
        violations.append(
            f"{rel_py}:{node.lineno}: forbidden TCP/HTTP module import from '{module}'"
        )
    elif module == "http" and any(alias.name == "server" for alias in node.names):
        violations.append(
            f"{rel_py}:{node.lineno}: forbidden TCP/HTTP import 'from http import server'"
        )
    return violations


def _audit_engine_file(py_file: Path, root: Path, *, check_lazy_heavy: bool) -> list[str]:
    rel_py = _rel_posix(py_file, root)
    source = py_file.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=rel_py)
    except SyntaxError as exc:
        lineno = exc.lineno or 1
        return [f"{rel_py}:{lineno}: syntax error: {exc.msg}"]

    violations = _audit_engine_common_rules(
        tree,
        rel_py,
        forbid_non_literal_dynamic=check_lazy_heavy,
    )
    if check_lazy_heavy:
        _, _, importlib_modules, import_module_names, _, _, _, _ = _collect_import_aliases(tree)
        violations.extend(
            _audit_top_level_heavy_imports(
                tree.body, rel_py, importlib_modules, import_module_names
            )
        )
    return violations


def _audit_python_file(
    py_file: Path,
    plugin_dir: Path,
    root: Path,
    max_func_lines: int,
) -> list[str]:
    slug = plugin_dir.name
    rel_py = _rel_posix(py_file, root)
    source = py_file.read_text(encoding="utf-8")

    try:
        tree = ast.parse(source, filename=rel_py)
    except SyntaxError as exc:
        lineno = exc.lineno or 1
        return [f"{rel_py}:{lineno}: syntax error: {exc.msg}"]

    subdirs_depth = len(py_file.relative_to(plugin_dir).parts) - 1
    _, _, importlib_modules, import_module_names, _, _, _, _ = _collect_import_aliases(tree)
    violations: list[str] = []
    violations.extend(
        _audit_top_level_heavy_imports(tree.body, rel_py, importlib_modules, import_module_names)
    )
    violations.extend(
        _audit_engine_common_rules(
            tree,
            rel_py,
            slug=slug,
            subdirs_depth=subdirs_depth,
            forbid_non_literal_dynamic=True,
        )
    )
    violations.extend(_audit_mutable_global_state(tree, rel_py))
    if py_file.name == "plotting.py":
        violations.extend(_audit_plotting_hygiene(tree, rel_py))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            violations.extend(_check_python_import(node, slug, rel_py))
        elif isinstance(node, ast.ImportFrom):
            violations.extend(_check_python_import_from(node, slug, subdirs_depth, rel_py))
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                violations.append(f"{rel_py}:{node.lineno}: bare 'except:' is forbidden")
            elif _is_broad_exception_expr(node.type) and _is_silent_body(node.body):
                violations.append(
                    f"{rel_py}:{node.lineno}: silent broad exception handler is forbidden"
                )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_lineno = node.end_lineno or node.lineno
            func_lines = end_lineno - node.lineno + 1
            if func_lines > max_func_lines:
                violations.append(
                    f"{rel_py}:{node.lineno}: function '{node.name}' has {func_lines} lines "
                    f"(max {max_func_lines})"
                )

    return violations


def _strip_ts_comments_preserve_lines(source: str) -> str:
    without_block = _BLOCK_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), source)
    cleaned_lines: list[str] = []
    for line in without_block.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("//"):
            cleaned_lines.append("")
            continue
        cleaned_lines.append(_strip_inline_line_comment(line))
    return "\n".join(cleaned_lines)


def _strip_inline_line_comment(line: str) -> str:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quote is not None:
            if ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in {"'", '"', "`"}:
            in_quote = ch
        elif ch == "/" and idx + 1 < len(line) and line[idx + 1] == "/":
            return line[:idx]
    return line


def _extract_ts_specifiers(source: str) -> list[tuple[int, str]]:
    cleaned = _strip_ts_comments_preserve_lines(source)
    found: dict[tuple[int, str], None] = {}
    for pattern in (_FROM_IMPORT_RE, _SIDE_EFFECT_IMPORT_RE, _DYNAMIC_IMPORT_RE):
        for match in pattern.finditer(cleaned):
            specifier = match.group(1)
            lineno = cleaned.count("\n", 0, match.start()) + 1
            found[(lineno, specifier)] = None
    return sorted(found.keys(), key=lambda item: (item[0], item[1]))


def _audit_ui_file(
    ts_file: Path,
    slug: str,
    ui_plugins_dir: Path,
    root: Path,
) -> list[str]:
    rel_ts = _rel_posix(ts_file, root)
    source = ts_file.read_text(encoding="utf-8")
    violations: list[str] = []
    plugins_root_resolved = Path(os.path.normpath(str(ui_plugins_dir.resolve())))

    for lineno, specifier in _extract_ts_specifiers(source):
        if not specifier.startswith("."):
            continue
        resolved = Path(os.path.normpath(str((ts_file.resolve().parent / specifier))))
        try:
            rel_to_plugins = resolved.relative_to(plugins_root_resolved)
        except ValueError:
            # Target is outside ui/src/plugins/ (e.g. ../../core/types).
            continue
        if not rel_to_plugins.parts:
            continue
        first_part = rel_to_plugins.parts[0]
        if first_part == slug:
            continue
        if len(rel_to_plugins.parts) == 1 and first_part in _ALLOWED_UI_PLUGIN_ROOT_IMPORTS:
            continue
        violations.append(
            f"{rel_ts}:{lineno}: cross-plugin UI import '{specifier}' "
            f"targets sibling plugin '{first_part}'"
        )

    return violations


def audit_repository(
    root: Path,
    max_func_lines: int = DEFAULT_MAX_FUNC_LINES,
) -> tuple[int, list[str]]:
    """Audit all active engine and UI plugins inside ``root``.

    Returns ``(active_plugin_count, violations)``.
    """
    resolved_root = root.resolve()
    engine_root = resolved_root / "engine"
    engine_core_dir = engine_root / "core"
    engine_plugins_dir = engine_root / "plugins"
    ui_plugins_dir = resolved_root / "ui" / "src" / "plugins"
    schema_path = resolved_root / "schemas" / "plugin.schema.json"

    violations: list[str] = []
    if engine_root.is_dir():
        for py_file in sorted(
            (p for p in engine_root.glob("*.py") if p.is_file()),
            key=lambda p: p.as_posix(),
        ):
            violations.extend(_audit_engine_file(py_file, resolved_root, check_lazy_heavy=False))
    if engine_core_dir.is_dir():
        for py_file in sorted(
            (p for p in engine_core_dir.rglob("*.py") if "__pycache__" not in p.parts),
            key=lambda p: p.as_posix(),
        ):
            violations.extend(_audit_engine_file(py_file, resolved_root, check_lazy_heavy=True))

    engine_dirs = _list_active_dirs(engine_plugins_dir)
    ui_dirs = _list_active_dirs(ui_plugins_dir)
    active_slugs = {d.name for d in engine_dirs} | {d.name for d in ui_dirs}
    if not active_slugs:
        return 0, violations
    validator: Draft202012Validator | None = None
    if engine_dirs:
        if schema_path.is_file():
            validator = _load_manifest_validator(schema_path)
        else:
            violations.append(
                f"{_rel_posix(schema_path, resolved_root)}:1: missing plugin.schema.json"
            )

    for plugin_dir in engine_dirs:
        violations.extend(_audit_manifest(plugin_dir, resolved_root, validator))
        py_files = sorted(
            (p for p in plugin_dir.rglob("*.py") if "__pycache__" not in p.parts),
            key=lambda p: p.as_posix(),
        )
        for py_file in py_files:
            violations.extend(
                _audit_python_file(py_file, plugin_dir, resolved_root, max_func_lines)
            )

    for ui_dir in ui_dirs:
        slug = ui_dir.name
        ts_files = sorted(
            (
                p
                for p in ui_dir.rglob("*")
                if p.is_file() and p.suffix in {".ts", ".tsx"} and "node_modules" not in p.parts
            ),
            key=lambda p: p.as_posix(),
        )
        for ts_file in ts_files:
            violations.extend(_audit_ui_file(ts_file, slug, ui_plugins_dir, resolved_root))

    return len(active_slugs), violations


def _build_parser() -> argparse.ArgumentParser:
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Audit active Kenthy plugins for schema, isolation, IPC, and size rules."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=default_root,
        help="Repository root directory (default: Kenthy root).",
    )
    parser.add_argument(
        "--max-func-lines",
        type=int,
        default=DEFAULT_MAX_FUNC_LINES,
        help=f"Maximum allowed lines per Python function/method (default: {DEFAULT_MAX_FUNC_LINES}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.max_func_lines < 1:
        print("Error: --max-func-lines must be a positive integer", file=sys.stderr)
        return 2

    active_count, violations = audit_repository(args.root, max_func_lines=args.max_func_lines)
    if violations:
        for line in violations:
            print(line)
        return 1

    if active_count == 0:
        print("0 active plugins audited")
        return 0

    print(f"OK: {active_count} active plugin(s) audited with 0 violations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
