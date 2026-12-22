"""Isolated unit tests for scripts/audit_plugin.py."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.audit_plugin import audit_repository, main

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_SCHEMA = REPO_ROOT / "schemas" / "plugin.schema.json"
AUDIT_SCRIPT = REPO_ROOT / "scripts" / "audit_plugin.py"


def _make_manifest(slug: str, **overrides: Any) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "id": slug,
        "name": f"Plugin {slug}",
        "version": "0.1.0",
        "icon": "flask-conical",
        "order": 100,
        "description": "Test plugin manifest.",
        "extensions": [".csv"],
        "actions": [
            {
                "name": "run",
                "label": "Run",
                "description": "Execute test action.",
                "supports_progress": True,
                "supports_cancel": True,
            }
        ],
        "capabilities": {
            "import": True,
            "export": False,
            "fit": False,
            "batch": False,
            "streaming": True,
        },
    }
    manifest.update(overrides)
    return manifest


def _init_repo(tmp_path: Path) -> Path:
    schemas_dir = tmp_path / "schemas"
    schemas_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL_SCHEMA, schemas_dir / "plugin.schema.json")
    (tmp_path / "engine" / "plugins").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ui" / "src" / "plugins").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _write_engine_plugin(
    root: Path,
    slug: str,
    code: str,
    *,
    manifest: dict[str, Any] | None = None,
    filename: str = "plugin.py",
) -> Path:
    plugin_dir = root / "engine" / "plugins" / slug
    plugin_dir.mkdir(parents=True, exist_ok=True)
    payload = manifest if manifest is not None else _make_manifest(slug)
    (plugin_dir / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")
    target = plugin_dir / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(code, encoding="utf-8")
    return target


def _write_ui_plugin(root: Path, slug: str, code: str, filename: str = "index.tsx") -> Path:
    plugin_dir = root / "ui" / "src" / "plugins" / slug
    plugin_dir.mkdir(parents=True, exist_ok=True)
    target = plugin_dir / filename
    target.write_text(code, encoding="utf-8")
    return target


_CLEAN_PYTHON = """from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def handle_action(action, params, emit_progress, cancel_event):
    logger.info("Running action %s", action)
    emit_progress(100.0, "done", "done")
    return {"ok": True}
"""

_CLEAN_UI = """import { getBridge } from "../../core/bridge";
import type { PluginManifest } from "../../core/types";
import type { PluginViewProps, UiPluginEntry } from "../registry";
import { helper } from "./local_helper";

export function MainView({ manifest }: PluginViewProps) {
  void getBridge;
  void helper;
  const _m: PluginManifest = manifest;
  return <div>{_m.name}</div>;
}

export const pluginEntry: UiPluginEntry = { id: "uvvis", MainView };
"""


def test_empty_repo_ignores_template_and_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(root, "_template", "print('ignored')\n")

    code = main(["--root", str(root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "0 active plugins audited" in out


def test_valid_python_and_ui_plugin_passes(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(root, "uvvis", _CLEAN_PYTHON)
    _write_ui_plugin(root, "uvvis", _CLEAN_UI)

    count, violations = audit_repository(root)
    assert count == 1
    assert violations == []


def test_invalid_manifest_schema_fails(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    bad_manifest = _make_manifest("uvvis", version="not-semver", order=-5)
    _write_engine_plugin(root, "uvvis", _CLEAN_PYTHON, manifest=bad_manifest)

    count, violations = audit_repository(root)
    assert count == 1
    assert any("schema error" in v for v in violations)


def test_manifest_id_mismatch_fails(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    bad_manifest = _make_manifest("other_slug")
    _write_engine_plugin(root, "uvvis", _CLEAN_PYTHON, manifest=bad_manifest)

    code = main(["--root", str(root)])
    assert code == 1
    _, violations = audit_repository(root)
    assert any("does not match plugin directory 'uvvis'" in v for v in violations)


@pytest.mark.parametrize(
    "import_stmt",
    [
        "import engine.plugins.eis\n",
        "from engine.plugins.eis import compute\n",
        "from engine.plugins import eis\n",
        "from ..eis import compute\n",
    ],
)
def test_cross_plugin_python_import_fails(tmp_path: Path, import_stmt: str) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(root, "uvvis", import_stmt + _CLEAN_PYTHON)

    _, violations = audit_repository(root)
    assert any("cross-plugin" in v or "escapes plugin directory" in v for v in violations)


def test_cross_plugin_ui_import_fails(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    bad_ui = (
        'import { Something } from "../eis/view";\n'
        "// import { Ignored } from \"../raman/view\";\n"
        "export const x = Something;\n"
    )
    _write_ui_plugin(root, "uvvis", bad_ui)

    _, violations = audit_repository(root)
    assert len(violations) == 1
    assert "targets sibling plugin 'eis'" in violations[0]
    assert "ui/src/plugins/uvvis/index.tsx:1:" in violations[0]


def test_print_call_fails(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    bad_py = "def run():\n    print('corrupt stdout')\n"
    _write_engine_plugin(root, "uvvis", bad_py)

    _, violations = audit_repository(root)
    assert any("forbidden print() call" in v for v in violations)


@pytest.mark.parametrize(
    "snippet",
    [
        "def f():\n    try:\n        return 1\n    except:\n        return 0\n",
        "def f():\n    try:\n        return 1\n    except Exception:\n        pass\n",
        (
            "def f():\n"
            "    for _ in range(2):\n"
            "        try:\n"
            "            return 1\n"
            "        except Exception:\n"
            "            continue\n"
        ),
    ],
)
def test_bare_and_silent_except_fail(tmp_path: Path, snippet: str) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(root, "uvvis", snippet)

    _, violations = audit_repository(root)
    assert violations
    assert any("except" in v for v in violations)


@pytest.mark.parametrize(
    "import_stmt",
    [
        "import socket\n",
        "from http import server\n",
        "import http.server\n",
        "import flask\n",
        "from fastapi import FastAPI\n",
        "import uvicorn\n",
        "import aiohttp\n",
    ],
)
def test_forbidden_network_import_fails(tmp_path: Path, import_stmt: str) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(root, "uvvis", import_stmt + _CLEAN_PYTHON)

    _, violations = audit_repository(root)
    assert any("forbidden TCP/HTTP" in v for v in violations)


def test_function_line_limit_fails_default_and_custom(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    body = "\n".join(f"    total += {i}" for i in range(255))
    long_func = f"def huge():\n    total = 0\n{body}\n    return total\n"
    _write_engine_plugin(root, "uvvis", long_func)

    _, default_violations = audit_repository(root)
    assert any("huge" in v and "(max 250)" in v for v in default_violations)

    _, custom_violations = audit_repository(root, max_func_lines=50)
    assert any("huge" in v and "(max 50)" in v for v in custom_violations)


def test_cli_exit_codes(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(root, "uvvis", _CLEAN_PYTHON)

    ok_proc = subprocess.run(
        [sys.executable, str(AUDIT_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0
    assert "OK: 1 active plugin(s) audited with 0 violations" in ok_proc.stdout

    _write_engine_plugin(root, "uvvis", "import socket\n" + _CLEAN_PYTHON)
    fail_proc = subprocess.run(
        [sys.executable, str(AUDIT_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_proc.returncode == 1
    assert "forbidden TCP/HTTP" in fail_proc.stdout


def test_plotting_accepts_core_atomic_writer_and_blocks_direct_writes(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _write_engine_plugin(
        root,
        "uvvis",
        (
            "from engine.core.plotting import matplotlib_render_context, save_figure_bytes\n"
            "def render(path):\n"
            "    with matplotlib_render_context() as plt:\n"
            "        fig = None\n"
            "        try:\n"
            "            fig, ax = plt.subplots()\n"
            "            ax.plot([0, 1], [0, 1])\n"
            "            return save_figure_bytes(fig, output_path=path)\n"
            "        finally:\n"
            "            if fig is not None:\n"
            "                plt.close(fig)\n"
        ),
        filename="plotting.py",
    )
    _, violations = audit_repository(root)
    assert violations == []

    _write_engine_plugin(
        root,
        "uvvis",
        (
            "from pathlib import Path\n"
            "from engine.core.export_bundle import atomic_write_bytes\n"
            "def bad(p: Path):\n"
            "    p.write_bytes(b'x')\n"
            "    p.write_text('x', encoding='utf-8')\n"
            "    with open(p, 'wb') as f:\n"
            "        f.write(b'x')\n"
            "    atomic_write_bytes(p, b'ok')\n"
        ),
        filename="plotting.py",
    )
    _, bad_violations = audit_repository(root)
    assert any("write_bytes" in v for v in bad_violations)
    assert any("write_text" in v for v in bad_violations)
    assert any("open()" in v for v in bad_violations)


def test_top_level_heavy_imports_blocked_in_core_and_plugins_except_type_checking(
    tmp_path: Path,
) -> None:
    root = _init_repo(tmp_path)
    core_dir = root / "engine" / "core"
    core_dir.mkdir(parents=True, exist_ok=True)
    (core_dir / "bad_core.py").write_text("import numpy as np\n", encoding="utf-8")
    _write_engine_plugin(
        root,
        "uvvis",
        (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    import pandas as pd\n"
            "import matplotlib.pyplot as plt\n"
            "def lazy():\n"
            "    import importlib\n"
            "    importlib.import_module('numpy')\n"
        ),
        filename="analysis.py",
    )
    _, violations = audit_repository(root)
    assert any("engine/core/bad_core.py" in v and "numpy" in v for v in violations)
    assert any("analysis.py" in v and "matplotlib.pyplot" in v for v in violations)
    assert not any("pandas" in v for v in violations)


def test_engine_json_dumps_stdout_writes_and_dynamic_imports(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    engine_dir = root / "engine"
    engine_dir.mkdir(parents=True, exist_ok=True)
    (engine_dir / "wire.py").write_text(
        (
            "import json\n"
            "import os\n"
            "import sys\n"
            "def bad(x):\n"
            "    sys.stdout.write('oops')\n"
            "    os.write(1, b'oops')\n"
            "    return json.dumps(x)\n"
            "def ok(x):\n"
            "    return json.dumps(x, allow_nan=False)\n"
        ),
        encoding="utf-8",
    )
    _write_engine_plugin(
        root,
        "uvvis",
        (
            "import importlib\n"
            "def f(name):\n"
            "    importlib.import_module('socket')\n"
            "    __import__('http.server')\n"
            "    importlib.import_module('engine.plugins.eis')\n"
            "    importlib.import_module(name)\n"
            "    importlib.import_module('numpy')\n"
        ),
    )
    _, violations = audit_repository(root)
    assert any("sys.stdout.write" in v for v in violations)
    assert any("os.write(1, ...)" in v for v in violations)
    assert any("allow_nan=False" in v for v in violations)
    assert any("dynamic import 'socket'" in v for v in violations)
    assert any("dynamic import 'http.server'" in v for v in violations)
    assert any("cross-plugin dynamic import 'engine.plugins.eis'" in v for v in violations)
    assert any("non-literal dynamic import" in v for v in violations)
    assert not any("dynamic import 'numpy'" in v for v in violations)
