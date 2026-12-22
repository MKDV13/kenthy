"""Tests for logging isolation, NDJSON protocol safety, and plugin registry."""

from __future__ import annotations

import io
import json
import logging
import math
import sys
import threading
from pathlib import Path

import pytest

import engine.registry as registry
from engine.logging_setup import setup_logging
from engine.protocol import ErrorCode, RpcError, StdoutWriter, parse_request_line, serialize_message
from engine.registry import PluginRegistry


def _write_plugin(
    root: Path,
    slug: str,
    *,
    order: int = 10,
    plugin_code: str,
    manifest_override: dict | None = None,
) -> Path:
    plugin_dir = root / slug
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": slug,
        "name": f"Plugin {slug}",
        "version": "0.1.0",
        "icon": "flask-conical",
        "order": order,
        "description": f"Test plugin {slug}",
        "extensions": [".csv"],
        "actions": [
            {
                "name": "echo",
                "label": "Echo",
                "description": "Echo payload back.",
                "supports_progress": False,
                "supports_cancel": False,
            }
        ],
        "capabilities": {
            "import": True,
            "export": False,
            "fit": False,
            "batch": False,
            "streaming": False,
        },
    }
    if manifest_override:
        manifest.update(manifest_override)
    (plugin_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (plugin_dir / "plugin.py").write_text(plugin_code, encoding="utf-8")
    return plugin_dir


def test_logging_writes_only_to_stderr_and_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stderr_buf = io.StringIO()
    log_file = setup_logging(data_dir=tmp_path, level=logging.INFO, stderr_stream=stderr_buf)
    assert log_file == tmp_path / "logs" / "engine.log"

    # Calling setup_logging again must be idempotent (no duplicate lines).
    setup_logging(data_dir=tmp_path, level=logging.INFO, stderr_stream=stderr_buf)
    logging.getLogger("kenthy.test").info("Olá científico αβγ")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert stderr_buf.getvalue().count("Olá científico αβγ") == 1
    file_text = log_file.read_text(encoding="utf-8")
    assert file_text.count("Olá científico αβγ") == 1


def test_protocol_rejects_nan_and_infinity_on_input_and_output() -> None:
    with pytest.raises(RpcError) as exc_info:
        parse_request_line('{"jsonrpc":"2.0","id":"1","method":"system.health","params":{"x":NaN}}')
    assert exc_info.value.code == ErrorCode.PARSE_ERROR

    with pytest.raises(RpcError) as ser_err:
        serialize_message({"jsonrpc": "2.0", "id": "1", "result": {"val": math.nan}})
    assert ser_err.value.code == ErrorCode.SERIALIZATION_ERROR

    with pytest.raises(RpcError):
        serialize_message({"jsonrpc": "2.0", "id": "1", "result": {"val": math.inf}})

    buf = io.StringIO()
    writer = StdoutWriter(buf)
    writer.write_response("req-nan", {"bad": float("nan")})
    emitted = json.loads(buf.getvalue().strip())
    assert emitted["id"] == "req-nan"
    assert emitted["error"]["code"] == ErrorCode.SERIALIZATION_ERROR


def test_registry_orders_valid_plugins_and_isolates_failures(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()

    # Ignored because it starts with '_'
    _write_plugin(
        plugins_dir,
        "_ignored_plugin",
        order=0,
        plugin_code="def handle_action(a, p, e, c):\n    return {}\n",
    )
    # Valid plugins out of alphabetical order
    _write_plugin(
        plugins_dir,
        "beta_tool",
        order=20,
        plugin_code="def handle_action(a, p, e, c):\n    return {'plugin': 'beta', 'p': p}\n",
    )
    _write_plugin(
        plugins_dir,
        "alpha_tool",
        order=5,
        plugin_code="def handle_action(a, p, e, c):\n    return {'plugin': 'alpha', 'p': p}\n",
    )
    # Broken: syntax error
    _write_plugin(
        plugins_dir,
        "broken_syntax",
        order=1,
        plugin_code="def handle_action(:\n",
    )
    # Broken: missing handle_action
    _write_plugin(
        plugins_dir,
        "broken_missing_fn",
        order=2,
        plugin_code="VALUE = 123\n",
    )
    # Broken: invalid manifest (id mismatch)
    _write_plugin(
        plugins_dir,
        "broken_manifest",
        order=3,
        plugin_code="def handle_action(a, p, e, c):\n    return {}\n",
        manifest_override={"id": "wrong_id"},
    )

    registry = PluginRegistry(plugins_dir=plugins_dir)
    registry.discover()

    manifests = registry.list_manifests()
    assert [m["id"] for m in manifests] == ["alpha_tool", "beta_tool"]

    errors = {e["plugin_dir"] for e in registry.list_errors()}
    assert errors == {"broken_syntax", "broken_missing_fn", "broken_manifest"}

    result = registry.dispatch(
        "alpha_tool",
        "echo",
        {"k": "v"},
        lambda pct, msg, stage=None: None,
        threading.Event(),
    )
    assert result == {"plugin": "alpha", "p": {"k": "v"}}


def test_runtime_resources_prefer_pyinstaller_bundle_then_dev_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle_root = tmp_path / "bundle"
    bundled_schema = bundle_root / "schemas" / "plugin.schema.json"
    bundled_schema.parent.mkdir(parents=True)
    bundled_schema.write_text("{}", encoding="utf-8")
    dev_root = tmp_path / "dev"
    dev_schema = dev_root / "schemas" / "plugin.schema.json"
    dev_schema.parent.mkdir(parents=True)
    dev_schema.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_root), raising=False)
    relative_schema = Path("schemas") / "plugin.schema.json"
    assert registry._resolve_runtime_resource(relative_schema, dev_schema) == bundled_schema

    monkeypatch.delattr(sys, "_MEIPASS")
    executable_root = tmp_path / "executable"
    executable_schema = executable_root / relative_schema
    executable_schema.parent.mkdir(parents=True)
    executable_schema.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable_root / "kenthy-engine.exe"))
    assert registry._resolve_runtime_resource(relative_schema, dev_schema) == executable_schema

    monkeypatch.setattr(sys, "frozen", False)
    monkeypatch.setattr(registry, "_REPO_ROOT", dev_root)
    assert registry._resolve_runtime_resource(relative_schema, dev_schema) == dev_schema


def test_registry_discovers_plugins_from_pyinstaller_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle_root = tmp_path / "bundle"
    plugins_dir = bundle_root / "engine" / "plugins"
    plugins_dir.mkdir(parents=True)
    schema_path = bundle_root / "schemas" / "plugin.schema.json"
    schema_path.parent.mkdir(parents=True)
    schema_path.write_bytes(
        (Path(__file__).resolve().parent.parent / "schemas" / "plugin.schema.json").read_bytes()
    )
    _write_plugin(
        plugins_dir,
        "bundled_plugin",
        plugin_code="def handle_action(a, p, e, c):\n    return {'ok': True}\n",
    )
    _write_plugin(
        plugins_dir,
        "_template",
        plugin_code="def handle_action(a, p, e, c):\n    return {'ignored': True}\n",
    )

    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_root), raising=False)
    plugin_registry = PluginRegistry()
    plugin_registry.discover()

    assert [manifest["id"] for manifest in plugin_registry.list_manifests()] == [
        "bundled_plugin"
    ]
    assert plugin_registry.list_errors() == []
